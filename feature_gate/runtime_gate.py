"""Runtime Feature Gate.

Controls which Generation 4 modules are loaded at runtime. Disabled modules
load nothing and use no resources; they appear only in an "Available modules"
list with a short explanation.

Usage::

    from feature_gate.runtime_gate import RuntimeGate, gate

    gate = RuntimeGate(manifest)
    if gate.is_enabled("fleet"):
        from fleet.installer import WingsInstaller  # loaded only when enabled

    # Or as a decorator/function guard:
    @gate.require("observability")
    def run_metrics_collection(): ...
"""

from __future__ import annotations

import functools
import importlib
from pathlib import Path
from typing import Any, Callable, Literal

from feature_gate import FeatureManifest, ModuleState
from feature_gate.manifest import DEFAULT_MANIFEST_PATH, load_manifest, save_manifest, set_module_enabled
from feature_gate.dependency_resolver import check_dependencies, apply_dependencies
from feature_gate.prompts import get_prompt, validate_answer
from core.exceptions import ValidationError


class ModuleNotEnabledError(ValidationError):
    """Raised when a disabled Generation 4 module is accessed."""


class RuntimeGate:
    """Single point of control for Generation 4 module enablement."""

    def __init__(
        self,
        manifest: FeatureManifest | None = None,
        manifest_path: Path | None = None,
    ) -> None:
        self.manifest_path = manifest_path or DEFAULT_MANIFEST_PATH
        self.manifest = manifest or load_manifest(self.manifest_path)

    def is_enabled(self, module_id: str) -> bool:
        """Return True if the module is enabled and may be loaded."""
        return self.manifest.is_enabled(module_id)

    def enabled_modules(self) -> list[str]:
        return self.manifest.enabled_modules()

    def disabled_modules(self) -> list[str]:
        return self.manifest.disabled_modules()

    def available_modules(self) -> list[dict[str, str]]:
        """All modules with state and metadata, for the UI 'Available modules' list."""
        return self.manifest.available_modules()

    def enable_module(
        self,
        module_id: str,
        *,
        auto_enable_dependencies: bool = False,
        persist: bool = True,
    ) -> list[str]:
        """Enable a module, resolving dependencies.

        Returns the list of modules that were auto-enabled (dependencies).
        If dependencies are missing and auto_enable_dependencies is False,
        raises ValidationError so the caller can ask the user.
        """
        if module_id not in self.manifest.modules:
            raise ValidationError(
                f"Unknown Generation 4 module: {module_id!r}",
                remediation="Use one of: "
                + ", ".join(sorted(self.manifest.modules)),
            )
        if self.manifest.is_enabled(module_id):
            return []

        check = check_dependencies(self.manifest, module_id)
        if check.missing and not auto_enable_dependencies:
            raise ValidationError(
                f"Cannot enable {module_id!r}: missing dependencies "
                f"{check.missing_names()}.",
                remediation=(
                    "Enable dependencies first or set auto_enable_dependencies=True. "
                    + "; ".join(f"{d}: {e}" for d, e in check.explanations.items())
                ),
            )

        updated, auto_enabled = apply_dependencies(
            self.manifest, module_id, auto_enable_missing=auto_enable_dependencies
        )
        self.manifest = updated
        if persist:
            save_manifest(self.manifest, self.manifest_path)
        return auto_enabled

    def disable_module(self, module_id: str, *, persist: bool = True) -> None:
        """Disable a module. It will no longer load or use resources."""
        if module_id not in self.manifest.modules:
            raise ValidationError(f"Unknown Generation 4 module: {module_id!r}")
        if not self.manifest.is_enabled(module_id):
            return
        # Also disable modules that depend on this one.
        dependents = [
            mid
            for mid in _DEPENDENCY_REVERSE.get(module_id, [])
            if self.manifest.is_enabled(mid)
        ]
        for dep in dependents:
            self.manifest = set_module_enabled(self.manifest, dep, False, reason=f"dependency {module_id} disabled")
        self.manifest = set_module_enabled(self.manifest, module_id, False)
        if persist:
            save_manifest(self.manifest, self.manifest_path)

    def require(self, module_id: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator: only run the function if the module is enabled."""

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                if not self.is_enabled(module_id):
                    raise ModuleNotEnabledError(
                        f"Generation 4 module {module_id!r} is not enabled.",
                        remediation=(
                            f"Enable it first with the feature gate, or check "
                            f"dependencies: {check_dependencies(self.manifest, module_id).missing_names()}"
                        ),
                    )
                return func(*args, **kwargs)

            return wrapper

        return decorator

    def import_module(self, module_id: str, module_path: str) -> Any:
        """Import a module lazily, only if enabled. Returns the imported module."""
        if not self.is_enabled(module_id):
            raise ModuleNotEnabledError(
                f"Generation 4 module {module_id!r} is not enabled.",
                remediation="Enable it via the feature gate before importing.",
            )
        return importlib.import_module(module_path)

    def save(self) -> None:
        save_manifest(self.manifest, self.manifest_path)


# Reverse dependency map: module_id -> list of modules that depend on it.
_DEPENDENCY_REVERSE: dict[str, list[str]] = {}
for _mod, _deps in {
    "observability": ["fleet"],
    "minecraft_tools": ["fleet"],
    "listing_platform": ["mail"],
    "resilience": ["fleet", "observability"],
}.items():
    for _dep in _deps:
        _DEPENDENCY_REVERSE.setdefault(_dep, []).append(_mod)


__all__ = [
    "RuntimeGate",
    "ModuleNotEnabledError",
]
