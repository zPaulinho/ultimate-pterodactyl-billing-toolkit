"""MariaDB / MySQL installation and secure schema/user provisioning."""

from __future__ import annotations

from core.exceptions import ExecutionError
from core.scanner import SystemScanReport
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator
from deployment.base import CommandExecutor


def _escape_sql_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class MariaDBManager:
    """Manages MariaDB installation and non-destructive schema/user creation."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def ensure_installed(self, report: SystemScanReport) -> None:
        """Install MariaDB server if neither MariaDB nor MySQL is already present."""
        if report.mariadb_version or report.mysql_version:
            return

        os_id = report.os_id.lower()
        if os_id in ("ubuntu", "debian"):
            self.executor.run(["apt-get", "update", "-y"], sudo=True, timeout=180)
            self.executor.run(["apt-get", "install", "-y", "mariadb-server"], sudo=True, timeout=240)
        elif os_id in ("rhel", "rocky", "almalinux", "centos", "fedora"):
            self.executor.run(["dnf", "install", "-y", "mariadb-server"], sudo=True, timeout=240)
        else:
            raise ExecutionError(f"Unsupported OS for MariaDB installation: {report.os_pretty}")

        self.executor.run(["systemctl", "enable", "--now", "mariadb"], sudo=True)

    def provision_database_and_user(
        self,
        *,
        database: str,
        username: str,
        password: str,
        host: str = "127.0.0.1",
        grant_all_databases: bool = False,
    ) -> None:
        """Create database and least-privilege user safely via stdin SQL (never CLI args)."""
        db_name = InputValidator.validate_db_identifier(database)
        user_name = InputValidator.validate_db_identifier(username)
        safe_host = InputValidator.validate_host(host) if host != "%" else "%"
        GLOBAL_SECRET_REGISTRY.register(password)

        escaped_pw = _escape_sql_string(password)
        target_scope = "*.*" if grant_all_databases else f"`{db_name}`.*"
        grant_suffix = " WITH GRANT OPTION" if grant_all_databases else ""

        statements = [
            f"CREATE DATABASE IF NOT EXISTS `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;",
            f"CREATE USER IF NOT EXISTS '{user_name}'@'{safe_host}' IDENTIFIED BY '{escaped_pw}';",
            f"GRANT ALL PRIVILEGES ON {target_scope} TO '{user_name}'@'{safe_host}'{grant_suffix};",
            "FLUSH PRIVILEGES;",
        ]
        sql = "\n".join(statements) + "\n"
        self.executor.run(["mariadb"], sudo=True, stdin_data=sql)
