"""Paymenter i18n and Beginner/Advanced modes integration (Generation 3, Phase 3k, §18).

Everything user-facing supports English and Spanish through the centralized
i18n system (Generation 2 localization): stable keys, fallback, missing-key
detection, pluralization, consistent terminology, easy future languages.

Technical identifiers, commands, paths and original error output stay
unchanged; explanations are localized.

Beginner Mode: guided wizards, explanations, safe defaults, simplified choices.
Advanced Mode: full control, detailed logs, manual tuning, diagnostics.

Switching language or mode never loses configuration.

Reuses Generation 2: localization/__init__.py, interface/mode_switcher.py,
interface/beginner.py, interface/advanced.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import json

from core.configuration_manager import LocalizationManager
from core.exceptions import ValidationError
from interface.mode_switcher import ConfigAdapter, ModeManager, PreferenceStore, UserMode

_LANGUAGES_DIR = Path(__file__).resolve().parents[1] / "resources" / "languages"


@dataclass
class PaymenterModeConfig:
    """Paymenter-specific configuration that survives language/mode switches."""

    install_dir: str = "/var/www/paymenter"
    web_user: str = "www-data"
    php_version: str = "8.3"
    deployment_mode: Literal["native", "docker"] = "native"
    ssl_mode: Literal["letsencrypt", "none"] = "letsencrypt"
    enable_queue_worker: bool = True
    enable_scheduler: bool = True
    theme: str = "default"
    language: str = "en"

    def to_dict(self) -> dict[str, Any]:
        return {
            "install_dir": self.install_dir,
            "web_user": self.web_user,
            "php_version": self.php_version,
            "deployment_mode": self.deployment_mode,
            "ssl_mode": self.ssl_mode,
            "enable_queue_worker": self.enable_queue_worker,
            "enable_scheduler": self.enable_scheduler,
            "theme": self.theme,
            "language": self.language,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PaymenterModeConfig":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class PaymenterI18nModes:
    """i18n and mode integration for Paymenter features.

    Wraps Generation 2 LocalizationManager and ModeManager, adding Paymenter
    domain keys and ensuring mode/language switches never lose configuration.
    """

    def __init__(
        self,
        *,
        languages_dir: Path | None = None,
        reference_language: str = "en",
        preferences_path: Path | None = None,
    ) -> None:
        self.languages_dir = languages_dir or _LANGUAGES_DIR
        self.reference_language = reference_language
        self.i18n = LocalizationManager(self.languages_dir, reference_language)
        self.mode_manager = ModeManager(
            store=PreferenceStore(preferences_path),
            i18n=self.i18n,
        )
        self.config = PaymenterModeConfig()
        self._validate_languages()

    # ------------------------------------------------------------------
    # i18n
    # ------------------------------------------------------------------

    def _validate_languages(self) -> None:
        """Validate that EN and ES bundles exist and are in parity."""
        from localization import validate_language_directory

        result = validate_language_directory(
            self.languages_dir, languages=("en", "es"), reference=self.reference_language
        )
        if not result["valid"]:
            missing = result.get("missing", {}).get("es", [])
            extra = result.get("extra", {}).get("es", [])
            empty = result.get("empty", {}).get("es", [])
            raise ValidationError(
                "Language bundles are not in parity.",
                remediation=(
                    f"Missing ES keys: {missing[:5]}; "
                    f"Extra ES keys: {extra[:5]}; "
                    f"Empty ES keys: {empty[:5]}."
                ),
            )

    def set_language(self, language: str) -> str:
        """Switch interface language. Configuration is preserved."""
        if language not in ("en", "es"):
            raise ValidationError(
                f"Unsupported language: {language}",
                remediation="Use 'en' or 'es'.",
            )
        self.i18n.set_language(language)
        self.config.language = language
        return language

    def current_language(self) -> str:
        return self.i18n.language

    def t(self, key: str, **kwargs: Any) -> str:
        """Translate a key with the current language."""
        return self.i18n.t(key, **kwargs)

    def missing_keys_report(self) -> dict[str, Any]:
        """Report missing keys between EN and ES (advisory)."""
        from localization import flatten_keys, _load_bundle

        en_path = self.languages_dir / "en.yaml"
        es_path = self.languages_dir / "es.yaml"
        en = flatten_keys(_load_bundle(en_path))
        es = flatten_keys(_load_bundle(es_path))
        en_keys = set(en)
        es_keys = set(es)
        return {
            "reference": "en",
            "target": "es",
            "missing_in_es": sorted(en_keys - es_keys),
            "extra_in_es": sorted(es_keys - en_keys),
            "complete": en_keys == es_keys,
        }

    # ------------------------------------------------------------------
    # Modes (Beginner / Advanced)
    # ------------------------------------------------------------------

    def set_mode(self, mode: UserMode | str) -> UserMode:
        """Switch interface mode. Configuration is preserved."""
        coerced = self.mode_manager.switch_mode(mode)
        return coerced

    def current_mode(self) -> UserMode:
        return self.mode_manager.mode

    @property
    def mode(self) -> UserMode:
        return self.mode_manager.mode

    def is_beginner(self) -> bool:
        return self.mode_manager.is_beginner

    def is_advanced(self) -> bool:
        return self.mode_manager.is_advanced

    def toggle_mode(self) -> UserMode:
        return self.mode_manager.toggle()

    def describe_mode(self, mode: UserMode | str | None = None) -> dict[str, str]:
        return self.mode_manager.describe_mode(mode)

    def get_menu(self) -> list[dict[str, str]]:
        """Return the active mode's menu (localized)."""
        handler = self.mode_manager.get_handler()
        return handler.get_menu()

    def view_config(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return the active mode's view of a config (hides advanced keys in Beginner)."""
        cfg = config if config is not None else self.config.to_dict()
        return self.mode_manager.view_config(cfg)

    def apply_config_changes(
        self, original: dict[str, Any], changes: dict[str, Any]
    ) -> dict[str, Any]:
        """Merge view changes back into the source config without data loss."""
        return self.mode_manager.apply_config_changes(original, changes)

    # ------------------------------------------------------------------
    # Paymenter-specific guided wizards (Beginner)
    # ------------------------------------------------------------------

    def paymenter_install_wizard_steps(self) -> list[dict[str, Any]]:
        """Return the guided Paymenter installer wizard steps (Beginner)."""
        steps = [
            ("domain", "Domain", "Domain where the Paymenter storefront will live.", "domain", True),
            ("company_name", "Company name", "Your billing company name.", None, True),
            ("timezone", "Timezone", "Server timezone for invoices and schedules.", None, True),
            ("admin_email", "Admin email", "Initial administrator email address.", "email", True),
            ("database", "Database name", "Name of the Paymenter database.", None, True),
            ("ssl", "SSL", "Enable Let's Encrypt SSL.", None, False),
        ]
        lang = self.current_language()
        prefix = "mode.beginner.wizard.steps.paymenter"
        out: list[dict[str, Any]] = []
        for step_id, title_key, desc_key, validator, required in steps:
            out.append(
                {
                    "id": step_id,
                    "title": self.t(f"{prefix}.{step_id}.title", default=title_key.replace("_", " ").title()),
                    "description": self.t(
                        f"{prefix}.{step_id}.description", default=desc_key
                    ),
                    "prompt": self.t(f"{prefix}.{step_id}.prompt", default=f"Enter {desc_key.lower()}"),
                    "validator": validator,
                    "required": required,
                }
            )
        return out

    # ------------------------------------------------------------------
    # Paymenter-specific advanced options (Advanced)
    # ------------------------------------------------------------------

    def advanced_options_catalog(self) -> dict[str, Any]:
        """Return the advanced options catalog (localized)."""
        handler = self.mode_manager.get_handler()
        catalog = handler.options_catalog()
        # Add Paymenter-specific sections.
        catalog["paymenter"] = {
            "label": self.t("mode.advanced.sections.paymenter", default="Paymenter"),
            "options": [
                "install_dir",
                "web_user",
                "php_version",
                "deployment_mode",
                "ssl_mode",
                "enable_queue_worker",
                "enable_scheduler",
                "theme",
            ],
        }
        return catalog

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self) -> None:
        """Persist language, mode and config (switching never loses configuration)."""
        # Mode is persisted by ModeManager.store.set_mode.
        self.mode_manager.store.set_mode(self.mode_manager.mode)
        # Persist language and config alongside.
        self.mode_manager.store.path.parent.mkdir(parents=True, exist_ok=True)
        data = self.mode_manager.store._read()
        data["language"] = self.current_language()
        data["config"] = self.config.to_dict()
        import os

        tmp_path = self.mode_manager.store.path.with_name(
            self.mode_manager.store.path.name + ".tmp"
        )
        tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, self.mode_manager.store.path)

    def load(self) -> None:
        """Load persisted language, mode and config."""
        data = self.mode_manager.store._read()
        if "language" in data:
            self.set_language(data["language"])
        if "mode" in data:
            self.set_mode(data["mode"])
        if "config" in data:
            self.config = PaymenterModeConfig.from_dict(data["config"])

    def summary(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of i18n/mode state."""
        return {
            "language": self.current_language(),
            "mode": self.mode_manager.mode.value,
            "is_beginner": self.mode_manager.is_beginner,
            "is_advanced": self.mode_manager.is_advanced,
            "config": self.config.to_dict(),
            "missing_keys_report": self.missing_keys_report(),
        }


__all__ = [
    "PaymenterModeConfig",
    "PaymenterI18nModes",
]
