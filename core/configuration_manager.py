"""Validated configuration models, persistence, and i18n localization."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator

from core.exceptions import ConfigurationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator


class AppSettings(BaseModel):
    """Persistent non-secret application settings."""

    language: Literal["en", "es"] = "en"
    dry_run: bool = False
    confirm_destructive: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    backup_dir: str = "backups"
    log_dir: str = "logs"
    known_hosts_path: str | None = None


class TargetConnectionConfig(BaseModel):
    """Target host definition (local Linux or remote Linux via SSH)."""

    mode: Literal["local", "ssh"] = "local"
    host: str = "127.0.0.1"
    port: int = 22
    username: str = "root"
    auth_method: Literal["agent", "key", "password"] = "key"
    key_path: str | None = None
    password: SecretStr | None = None
    key_passphrase: SecretStr | None = None
    sudo_password: SecretStr | None = None
    use_sudo: bool = True

    @field_validator("host")
    @classmethod
    def _validate_host(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("port")
    @classmethod
    def _validate_port(cls, value: int) -> int:
        return InputValidator.validate_port(value)

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        return InputValidator.validate_username(value)

    def register_secrets(self) -> None:
        """Register any embedded secrets with the global log redactor."""
        for secret in (self.password, self.key_passphrase, self.sudo_password):
            if secret is not None:
                GLOBAL_SECRET_REGISTRY.register(secret.get_secret_value())


class LocalizationManager:
    """Loads YAML language bundles with graceful fallback to English."""

    def __init__(self, languages_dir: Path, language: str = "en") -> None:
        self.languages_dir = languages_dir
        self._fallback = self._load_bundle("en")
        self.language = language
        self._bundle = self._load_bundle(language) if language != "en" else self._fallback

    def set_language(self, language: str) -> None:
        self.language = language
        self._bundle = self._load_bundle(language) if language != "en" else self._fallback

    def _load_bundle(self, language: str) -> dict[str, Any]:
        file_path = self.languages_dir / f"{language}.yaml"
        if not file_path.exists():
            raise ConfigurationError(f"Language file not found: {file_path}")
        loaded = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ConfigurationError(f"Invalid language bundle structure: {file_path}")
        return loaded

    def t(self, key: str, **kwargs: Any) -> str:
        """Lookup dot-separated key with English fallback and format args."""
        value = self._lookup(self._bundle, key) or self._lookup(self._fallback, key)
        if value is None:
            return key
        if kwargs:
            try:
                return value.format(**kwargs)
            except KeyError:
                return value
        return value

    @staticmethod
    def _lookup(bundle: dict[str, Any], key: str) -> str | None:
        cursor: Any = bundle
        for part in key.split("."):
            if not isinstance(cursor, dict) or part not in cursor:
                return None
            cursor = cursor[part]
        return str(cursor) if cursor is not None else None


class ConfigurationManager:
    """Loads and atomically persists YAML application settings."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path

    def load(self) -> AppSettings:
        """Load settings from YAML, returning defaults if file does not exist."""
        if not self.config_path.exists():
            return AppSettings()
        try:
            raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
            return AppSettings.model_validate(raw)
        except Exception as exc:
            raise ConfigurationError(
                f"Failed to parse settings file {self.config_path}: {exc}",
                remediation="Fix or remove the malformed settings.yaml file.",
                cause=exc,
            ) from exc

    def save(self, settings: AppSettings) -> None:
        """Atomically persist settings to YAML."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.config_path.with_suffix(".tmp")
        serialized = yaml.safe_dump(settings.model_dump(mode="json"), sort_keys=False)
        temp_path.write_text(serialized, encoding="utf-8")
        os.replace(temp_path, self.config_path)
