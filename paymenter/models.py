"""Pydantic configuration models for Paymenter billing & storefront (v1.x)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator

from core.security import GLOBAL_SECRET_REGISTRY, InputValidator
from paymenter.version_manager import (
    normalize_paymenter_version,
    paymenter_supports_pterodactyl_v2,
)

_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+\-/]{1,64}$")
_PANEL_URL_RE = re.compile(r"^https?://[^\s\"'\\]{1,250}$")
_PTERODACTYL_KEY_RE = re.compile(r"^ptla_[A-Za-z0-9_-]{8,}$")


def _validate_single_line_secret(value: SecretStr, label: str) -> SecretStr:
    raw = value.get_secret_value()
    if not raw or any(ch in raw for ch in ("\n", "\r", "\x00")):
        raise ValueError(f"{label} must be a non-empty single-line value.")
    return value


def _strip_display_text(value: str, *, label: str, max_len: int = 120) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_len or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"{label} must be 1-{max_len} printable characters.")
    return cleaned


class PaymenterDatabaseConfig(BaseModel):
    """Internal MariaDB/MySQL database settings for Paymenter."""

    host: str = "127.0.0.1"
    port: int = 3306
    name: str = "paymenter"
    username: str = "paymenter"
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

    @field_validator("password")
    @classmethod
    def _val_password(cls, value: SecretStr) -> SecretStr:
        return _validate_single_line_secret(value, "Database password")


class PaymenterAdminConfig(BaseModel):
    """Initial Paymenter administrator account (created with `app:user:create`)."""

    first_name: str = "Admin"
    last_name: str = "User"
    email: str
    password: SecretStr
    role_id: str = "1"

    @field_validator("role_id")
    @classmethod
    def _val_role(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.isdigit():
            raise ValueError("Administrator role id must be a numeric role identifier.")
        return cleaned

    @field_validator("first_name", "last_name")
    @classmethod
    def _val_name(cls, value: str) -> str:
        return _strip_display_text(value, label="Administrator name", max_len=64)

    @field_validator("email")
    @classmethod
    def _val_email(cls, value: str) -> str:
        return InputValidator.validate_email(value)

    @field_validator("password")
    @classmethod
    def _val_password(cls, value: SecretStr) -> SecretStr:
        return _validate_single_line_secret(value, "Administrator password")


class PaymenterSmtpConfig(BaseModel):
    """Optional SMTP mail settings written to Paymenter's `.env`."""

    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 587
    encryption: Literal["tls", "ssl", "none"] = "tls"
    username: str = ""
    password: SecretStr | None = None
    from_address: str = "noreply@example.com"
    from_name: str = "Paymenter"

    @field_validator("host")
    @classmethod
    def _val_host(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("port")
    @classmethod
    def _val_port(cls, value: int) -> int:
        return InputValidator.validate_port(value)

    @field_validator("from_address")
    @classmethod
    def _val_from(cls, value: str) -> str:
        return InputValidator.validate_email(value)

    @field_validator("from_name")
    @classmethod
    def _val_from_name(cls, value: str) -> str:
        return _strip_display_text(value, label="SMTP sender name", max_len=120)

    @field_validator("password")
    @classmethod
    def _val_password(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        return _validate_single_line_secret(value, "SMTP password")


class PaymenterPterodactylIntegrationConfig(BaseModel):
    """Pterodactyl Panel Application API integration settings."""

    panel_version: Literal["v1", "v2"]
    panel_url: str
    api_key: SecretStr

    @field_validator("panel_url")
    @classmethod
    def _val_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not _PANEL_URL_RE.match(cleaned):
            raise ValueError("Panel URL must start with http:// or https:// and contain no spaces.")
        return cleaned

    @field_validator("api_key")
    @classmethod
    def _val_api_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not _PTERODACTYL_KEY_RE.match(raw):
            raise ValueError(
                "Pterodactyl Application API key must start with 'ptla_' (ptla_...)."
            )
        return SecretStr(raw)

    def register_secret(self) -> None:
        GLOBAL_SECRET_REGISTRY.register(self.api_key.get_secret_value())


class PaymenterInstallConfig(BaseModel):
    """Validated deployment configuration for Paymenter."""

    profile: Literal["standard", "docker", "remote", "advanced"] = "standard"
    version: str = "v1.6.1"
    domain: str
    company_name: str = "Paymenter"
    timezone: str = "UTC"
    php_version: Literal["8.3"] = "8.3"
    install_dir: str = "/var/www/paymenter"
    ssl_mode: Literal["letsencrypt", "none"] = "letsencrypt"
    ssl_email: str | None = None
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    database: PaymenterDatabaseConfig
    admin: PaymenterAdminConfig
    smtp: PaymenterSmtpConfig = Field(default_factory=PaymenterSmtpConfig)
    pterodactyl: PaymenterPterodactylIntegrationConfig | None = None
    docker_root_password: SecretStr | None = None

    @field_validator("version")
    @classmethod
    def _val_version(cls, value: str) -> str:
        cleaned = normalize_paymenter_version(value)
        parsed = cleaned.lstrip("v").split(".")[0]
        if parsed != "1":
            raise ValueError(f"Paymenter installer supports v1.x releases, got: {value!r}")
        return cleaned

    @field_validator("domain")
    @classmethod
    def _val_domain(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("company_name")
    @classmethod
    def _val_company(cls, value: str) -> str:
        return _strip_display_text(value, label="Company name", max_len=120)

    @field_validator("timezone")
    @classmethod
    def _val_timezone(cls, value: str) -> str:
        cleaned = value.strip()
        if not _TIMEZONE_RE.match(cleaned):
            raise ValueError(f"Invalid timezone: {value!r}")
        return cleaned

    @field_validator("install_dir")
    @classmethod
    def _val_install_dir(cls, value: str) -> str:
        return InputValidator.validate_posix_path(value)

    @field_validator("ssl_email")
    @classmethod
    def _val_ssl_email(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return InputValidator.validate_email(value)

    @field_validator("redis_host")
    @classmethod
    def _val_redis_host(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("redis_port")
    @classmethod
    def _val_redis_port(cls, value: int) -> int:
        return InputValidator.validate_port(value)

    @field_validator("docker_root_password")
    @classmethod
    def _val_docker_root_password(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        return _validate_single_line_secret(value, "Docker database root password")

    @model_validator(mode="after")
    def _validate_pterodactyl_integration(self) -> "PaymenterInstallConfig":
        if self.profile == "docker" and self.ssl_mode == "letsencrypt":
            raise ValueError(
                "Paymenter's official Docker Compose stack serves HTTP on port 80 only; "
                "use ssl_mode='none' and terminate TLS in an external reverse proxy."
            )
        if self.pterodactyl is not None:
            if self.pterodactyl.panel_version == "v2" and not paymenter_supports_pterodactyl_v2(
                self.version
            ):
                raise ValueError(
                    f"Paymenter {self.version} only supports Pterodactyl Panel v1; "
                    "Panel v2 integration requires Paymenter v1.6.0 or newer."
                )
        return self

    @property
    def deployment_mode(self) -> Literal["native", "docker"]:
        return "docker" if self.profile == "docker" else "native"

    @property
    def app_url(self) -> str:
        scheme = "https" if self.ssl_mode == "letsencrypt" else "http"
        return f"{scheme}://{self.domain}"

    @property
    def supports_pterodactyl_v2(self) -> bool:
        return paymenter_supports_pterodactyl_v2(self.version)

    def register_secrets(self) -> None:
        """Register all embedded secrets with GLOBAL_SECRET_REGISTRY."""
        GLOBAL_SECRET_REGISTRY.register(self.database.password.get_secret_value())
        GLOBAL_SECRET_REGISTRY.register(self.admin.password.get_secret_value())
        if self.smtp.password is not None:
            GLOBAL_SECRET_REGISTRY.register(self.smtp.password.get_secret_value())
        if self.docker_root_password is not None:
            GLOBAL_SECRET_REGISTRY.register(self.docker_root_password.get_secret_value())
        if self.pterodactyl is not None:
            self.pterodactyl.register_secret()
