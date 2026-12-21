"""Pydantic configuration models for Pterodactyl Panel v2.0."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator

from core.security import GLOBAL_SECRET_REGISTRY, InputValidator


class V2DatabaseConfig(BaseModel):
    """Internal database settings for Pterodactyl Panel v2 (MariaDB 10.11+ / MySQL 8+)."""

    host: str = "127.0.0.1"
    port: int = 3306
    name: str = "panel"
    username: str = "pterodactyl"
    password: SecretStr

    @field_validator("host")
    @classmethod
    def _val_host(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("port")
    @classmethod
    def _val_port(cls, value: int) -> int:
        return InputValidator.validate_port(value)

    @field_validator("name", "username")
    @classmethod
    def _val_ident(cls, value: str) -> str:
        return InputValidator.validate_db_identifier(value)


class V2AdminUserConfig(BaseModel):
    """Initial Pterodactyl v2 administrator account."""

    email: str
    username: str
    first_name: str = "Admin"
    last_name: str = "User"
    password: SecretStr

    @field_validator("email")
    @classmethod
    def _val_email(cls, value: str) -> str:
        return InputValidator.validate_email(value)

    @field_validator("username")
    @classmethod
    def _val_user(cls, value: str) -> str:
        return InputValidator.validate_username(value)


class V2SmtpConfig(BaseModel):
    """Optional SMTP settings for Pterodactyl Panel v2."""

    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 587
    encryption: Literal["tls", "ssl", "none"] = "tls"
    username: str = ""
    password: SecretStr | None = None
    from_address: str = "noreply@example.com"
    from_name: str = "Pterodactyl Panel"


class PterodactylV2InstallConfig(BaseModel):
    """Validated deployment configuration for Pterodactyl Panel v2.0."""

    profile: Literal["standard", "docker", "remote", "advanced"] = "standard"
    version: str = "v2.0.0"
    domain: str
    timezone: str = "UTC"
    php_version: Literal["8.3", "8.4"] = "8.3"
    install_dir: str = "/var/www/pterodactyl"
    migrate_from_v1_dir: str | None = None
    ssl_mode: Literal["letsencrypt", "none"] = "letsencrypt"
    ssl_email: str | None = None
    trusted_proxies: str = ""
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    database: V2DatabaseConfig
    admin: V2AdminUserConfig
    smtp: V2SmtpConfig = Field(default_factory=V2SmtpConfig)
    docker_root_password: SecretStr | None = None

    @field_validator("version")
    @classmethod
    def _val_version(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("v2."):
            raise ValueError(f"Pterodactyl v2 installer requires a v2.x tag, got: {value!r}")
        return cleaned

    @field_validator("domain")
    @classmethod
    def _val_domain(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("install_dir", "migrate_from_v1_dir")
    @classmethod
    def _val_dir(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return InputValidator.validate_posix_path(value)

    @model_validator(mode="after")
    def _validate_parallel_migration_dir(self) -> "PterodactylV2InstallConfig":
        if self.migrate_from_v1_dir and self.migrate_from_v1_dir.rstrip("/") == self.install_dir.rstrip("/"):
            raise ValueError(
                "Upgrading from Pterodactyl v1 to v2 requires a separate parallel directory; "
                "install_dir must differ from migrate_from_v1_dir."
            )
        return self

    @property
    def deployment_mode(self) -> Literal["native", "docker"]:
        return "docker" if self.profile == "docker" else "native"

    @property
    def app_url(self) -> str:
        scheme = "https" if self.ssl_mode == "letsencrypt" else "http"
        return f"{scheme}://{self.domain}"

    def register_secrets(self) -> None:
        """Register embedded secrets with GLOBAL_SECRET_REGISTRY."""
        GLOBAL_SECRET_REGISTRY.register(self.database.password.get_secret_value())
        GLOBAL_SECRET_REGISTRY.register(self.admin.password.get_secret_value())
        if self.smtp.password is not None:
            GLOBAL_SECRET_REGISTRY.register(self.smtp.password.get_secret_value())
        if self.docker_root_password is not None:
            GLOBAL_SECRET_REGISTRY.register(self.docker_root_password.get_secret_value())
