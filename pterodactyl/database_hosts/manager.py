"""Database Host provisioning, connectivity validation, and Panel API registration."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, SecretStr, field_validator

from core.exceptions import ExecutionError, ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator
from deployment.base import CommandExecutor
from infrastructure.mariadb.manager import MariaDBManager
from pterodactyl.api import BasePterodactylApiClient


class DatabaseHostConfig(BaseModel):
    """Configuration for a Pterodactyl customer Database Host."""

    name: str
    host: str
    port: int = 3306
    username: str = "pterodactyluser"
    password: SecretStr
    max_databases: int = 0  # 0 = unlimited in Pterodactyl
    linked_node_id: int | None = None
    deployment_scope: Literal["local", "remote", "existing"] = "local"
    allowed_client_host: str = "127.0.0.1"
    configure_bind_address: bool = False
    require_ssl: bool = False

    @field_validator("host")
    @classmethod
    def _val_host(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("port")
    @classmethod
    def _val_port(cls, value: int) -> int:
        return InputValidator.validate_port(value)

    @field_validator("username")
    @classmethod
    def _val_user(cls, value: str) -> str:
        return InputValidator.validate_username(value)

    @field_validator("max_databases")
    @classmethod
    def _val_max_db(cls, value: int) -> int:
        if value < 0:
            raise ValidationError("max_databases must be >= 0.")
        return value

    def register_secrets(self) -> None:
        GLOBAL_SECRET_REGISTRY.register(self.password.get_secret_value())


class DatabaseHostManager:
    """Provisions customer DB hosts and registers them with Pterodactyl Panel."""

    def __init__(
        self,
        executor: CommandExecutor,
        api_client: BasePterodactylApiClient,
    ) -> None:
        self.executor = executor
        self.api_client = api_client
        self.mariadb = MariaDBManager(executor)

    def provision_host_user(self, config: DatabaseHostConfig) -> None:
        """Create privileged customer-DB management user and optional bind-address."""
        config.register_secrets()
        if config.deployment_scope != "existing":
            self.mariadb.provision_database_and_user(
                database="mysql",
                username=config.username,
                password=config.password.get_secret_value(),
                host=config.allowed_client_host,
                grant_all_databases=True,
            )

        if config.configure_bind_address:
            conf_content = "[mysqld]\nbind-address = 0.0.0.0\n"
            conf_path = "/etc/mysql/mariadb.conf.d/99-pterodactyl.cnf"
            self.executor.run(["mkdir", "-p", "/etc/mysql/mariadb.conf.d"], sudo=True)
            self.executor.write_file(conf_path, conf_content.encode("utf-8"), mode=0o644)
            self.executor.run(["systemctl", "restart", "mariadb"], sudo=True)

    def validate_connectivity(self, config: DatabaseHostConfig) -> bool:
        """Verify TCP reachability, credentials, and GRANT OPTION privileges."""
        config.register_secrets()
        cmd = [
            "mariadb",
            "-h",
            config.host,
            "-P",
            str(config.port),
            "-u",
            config.username,
            "-e",
            "SELECT 1; SHOW GRANTS FOR CURRENT_USER();",
        ]
        if config.require_ssl:
            cmd.insert(1, "--ssl")

        # Pass password securely via MYSQL_PWD without exposing it in command args
        import shlex

        quoted_cmd = " ".join(shlex.quote(c) for c in cmd)
        script = f"MYSQL_PWD={shlex.quote(config.password.get_secret_value())} {quoted_cmd}"
        res = self.executor.run(["sh", "-c", script], read_only=True, check=False)
        if not res.ok:
            raise ExecutionError(
                f"Database Host connectivity/permission validation failed for {config.host}:{config.port}: {res.stderr}",
                exit_code=res.exit_code,
                remediation="Verify bind-address, firewall port 3306, allowed host IP, and GRANT OPTION.",
            )
        if "WITH GRANT OPTION" not in res.stdout.upper() and "ALL PRIVILEGES" not in res.stdout.upper():
            raise ExecutionError(
                f"User '{config.username}' lacks required GRANT OPTION privileges for customer DB creation.",
                remediation="Run GRANT ALL PRIVILEGES ON *.* ... WITH GRANT OPTION.",
            )
        return True

    def register_in_panel(self, config: DatabaseHostConfig) -> dict[str, object]:
        """Register the validated Database Host in Pterodactyl Panel via Application API."""
        config.register_secrets()
        payload: dict[str, object] = {
            "name": config.name,
            "host": config.host,
            "port": config.port,
            "username": config.username,
            "password": config.password.get_secret_value(),
            "max_databases": config.max_databases,
        }
        if config.linked_node_id is not None:
            payload["node_id"] = config.linked_node_id
        return self.api_client.create_database_host(payload)
