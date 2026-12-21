"""Interface mode switching with persisted preferences and lossless config views."""

from __future__ import annotations

import copy
import json
import logging
import os
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional

from core.configuration_manager import LocalizationManager

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_LANGUAGES_DIR = _PROJECT_ROOT / "resources" / "languages"
DEFAULT_PREFERENCES_PATH = Path.home() / ".config" / "hosting-deployer" / "preferences.json"


class UserMode(str, Enum):
    """Supported interface modes."""

    BEGINNER = "beginner"
    ADVANCED = "advanced"

    @classmethod
    def coerce(cls, value: "UserMode | str") -> "UserMode":
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).strip().lower())
        except ValueError as exc:
            raise ValueError(f"Unknown interface mode: {value!r}") from exc


class PreferenceStore:
    """Persists the chosen interface mode as JSON using atomic writes."""

    def __init__(self, path: Optional[Path] = None, default_mode: UserMode = UserMode.ADVANCED) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PREFERENCES_PATH
        self.default_mode = UserMode.coerce(default_mode)

    def _read(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Ignoring unreadable preferences file %s: %s", self.path, exc)
            return {}
        if not isinstance(data, dict):
            logger.warning("Ignoring malformed preferences file %s", self.path)
            return {}
        return data

    def get_mode(self) -> UserMode:
        """Load the stored mode, falling back to the default on missing/invalid data."""
        raw = self._read().get("mode")
        if raw is None:
            return self.default_mode
        try:
            return UserMode.coerce(raw)
        except ValueError:
            logger.warning("Invalid mode %r in preferences; using %s", raw, self.default_mode.value)
            return self.default_mode

    def set_mode(self, mode: UserMode | str) -> UserMode:
        """Persist the selected mode atomically."""
        coerced = UserMode.coerce(mode)
        data = self._read()
        data["mode"] = coerced.value
        data["version"] = 1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_name(self.path.name + ".tmp")
        tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, self.path)
        return coerced

    # Common aliases for a small, predictable API.
    load = get_mode
    save = set_mode

    def reset(self) -> bool:
        """Remove the stored preference file when present."""
        try:
            self.path.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            logger.warning("Could not remove preferences file %s: %s", self.path, exc)
            return False


class ConfigAdapter:
    """Lossless view adapter: the stored config is the single source of truth.

    Beginner mode hides advanced-only keys from the view; merging changes back
    never removes or overwrites hidden values. Advanced mode exposes everything.
    """

    ADVANCED_ONLY_KEYS = frozenset(
        {
            "vlan",
            "vlan_id",
            "custom_dns",
            "dns_servers",
            "proxy",
            "proxy_url",
            "proxy_config",
            "advanced_networking",
            "cpu_limit",
            "memory_limit",
            "memory_limit_mb",
            "disk_limit",
            "disk_limit_gb",
            "resource_limits",
            "raw_output",
            "raw_logs",
            "api_debug",
            "performance_metrics",
            "detailed_logs",
            "custom_image",
            "custom_compose",
            "custom_scripts",
            "compatibility_override",
            "concurrency_limit",
            "cache_ttl",
            "cache_ttl_seconds",
            "scheduler_tuning",
            "scheduler_max_retries",
            "custom_css",
            "css",
        }
    )

    def _filter(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: self._filter(item)
                for key, item in value.items()
                if key not in self.ADVANCED_ONLY_KEYS
            }
        if isinstance(value, list):
            return [self._filter(item) for item in value]
        return copy.deepcopy(value)

    def to_beginner(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Return a deep-copied beginner view without advanced-only keys."""
        if not isinstance(config, dict):
            raise TypeError("config must be a dictionary")
        return self._filter(config)

    def to_advanced(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Return a deep-copied full view."""
        if not isinstance(config, dict):
            raise TypeError("config must be a dictionary")
        return copy.deepcopy(config)

    def adapt(self, config: Dict[str, Any], mode: UserMode | str) -> Dict[str, Any]:
        """Return the mode-specific view of a configuration."""
        coerced = UserMode.coerce(mode)
        return self.to_beginner(config) if coerced is UserMode.BEGINNER else self.to_advanced(config)

    def _merge_visible(self, base: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
        for key, value in changes.items():
            if key in self.ADVANCED_ONLY_KEYS:
                continue
            if isinstance(base.get(key), dict):
                if isinstance(value, dict):
                    base[key] = self._merge_visible(base[key], value)
                # Replacing a whole section from a filtered view could erase
                # hidden nested values, so a non-dict replacement is ignored.
            elif isinstance(value, dict):
                base[key] = self._filter(value)
            else:
                base[key] = copy.deepcopy(value)
        return base

    @staticmethod
    def _deep_merge(base: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
        for key, value in changes.items():
            if isinstance(base.get(key), dict) and isinstance(value, dict):
                base[key] = ConfigAdapter._deep_merge(base[key], value)
            else:
                base[key] = copy.deepcopy(value)
        return base

    def merge_changes(
        self,
        mode: UserMode | str,
        original: Dict[str, Any],
        changes: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Merge view changes into the source config without data loss."""
        if not isinstance(original, dict) or not isinstance(changes, dict):
            raise TypeError("original and changes must be dictionaries")
        coerced = UserMode.coerce(mode)
        if coerced is UserMode.ADVANCED:
            return self._deep_merge(copy.deepcopy(original), changes)
        return self._merge_visible(copy.deepcopy(original), changes)

    apply_changes = merge_changes


class ModeManager:
    """Single point of control for mode preference, views and handlers."""

    def __init__(
        self,
        store: Optional[PreferenceStore] = None,
        i18n: Optional[LocalizationManager] = None,
    ) -> None:
        self.store = store or PreferenceStore()
        self.i18n = i18n or LocalizationManager(_LANGUAGES_DIR, "en")
        self.adapter = ConfigAdapter()
        self._mode = self.store.get_mode()
        self._handlers: Dict[UserMode, Any] = {}

    @property
    def mode(self) -> UserMode:
        return self._mode

    @property
    def current_mode(self) -> UserMode:
        return self._mode

    @property
    def is_beginner(self) -> bool:
        return self._mode is UserMode.BEGINNER

    @property
    def is_advanced(self) -> bool:
        return self._mode is UserMode.ADVANCED

    @staticmethod
    def available_modes() -> tuple[UserMode, ...]:
        return (UserMode.BEGINNER, UserMode.ADVANCED)

    def switch_mode(self, mode: UserMode | str) -> UserMode:
        """Switch mode, persist the choice, and return the active mode."""
        new_mode = UserMode.coerce(mode)
        self.store.set_mode(new_mode)
        self._mode = new_mode
        return new_mode

    def toggle(self) -> UserMode:
        """Toggle between Beginner and Advanced modes."""
        target = UserMode.ADVANCED if self._mode is UserMode.BEGINNER else UserMode.BEGINNER
        return self.switch_mode(target)

    def describe_mode(self, mode: Optional[UserMode | str] = None) -> Dict[str, str]:
        """Return localized name and description for a mode."""
        selected = UserMode.coerce(mode) if mode is not None else self._mode
        prefix = f"mode.{selected.value}"
        return {
            "mode": selected.value,
            "name": self.i18n.t(f"{prefix}.name"),
            "description": self.i18n.t(f"{prefix}.description"),
        }

    def view_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Return the active mode's view of a configuration."""
        return self.adapter.adapt(config, self._mode)

    def apply_config_changes(self, original: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
        """Merge view changes back into the single source config."""
        return self.adapter.merge_changes(self._mode, original, changes)

    def get_handler(self) -> Any:
        """Return (and cache) the GuidedMode or AdvancedMode handler."""
        if self._mode in self._handlers:
            return self._handlers[self._mode]
        if self._mode is UserMode.BEGINNER:
            from interface.beginner import GuidedMode

            handler: Any = GuidedMode(i18n=self.i18n)
        else:
            from interface.advanced import AdvancedMode

            handler = AdvancedMode(i18n=self.i18n)
        self._handlers[self._mode] = handler
        return handler

    def reload(self) -> UserMode:
        """Reload the persisted mode from disk."""
        self._mode = self.store.get_mode()
        return self._mode
