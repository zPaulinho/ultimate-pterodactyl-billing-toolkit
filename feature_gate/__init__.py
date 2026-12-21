"""Feature Selection Gate — Generation 4.

Controls which Generation 4 modules are active. Disabled modules load nothing
and use no resources; they appear only in an "Available modules" list with a
short explanation.

All choices are stored in a versioned, human-readable manifest that can be
changed at any time (enable, disable, postpone), with dependency checks.

Classification: requires custom development (the Deployer core already has a
mode switcher, but the feature-gate manifest and dependency resolver are new).
"""

from __future__ import annotations

from feature_gate._models import (
    FeatureManifest,
    ModuleState,
    DESCRIPTIONS,
    BENEFITS,
    COSTS,
    RISKS,
    _MODULE_IDS,
)
from feature_gate.dependency_resolver import DEPENDENCIES

from feature_gate.manifest import DEFAULT_MANIFEST_PATH, load_manifest, save_manifest, set_module_enabled

__all__ = [
    "FeatureManifest",
    "ModuleState",
    "DEPENDENCIES",
    "DESCRIPTIONS",
    "BENEFITS",
    "COSTS",
    "RISKS",
    "DEFAULT_MANIFEST_PATH",
    "load_manifest",
    "save_manifest",
    "set_module_enabled",
    "RuntimeGate",
    "ModuleNotEnabledError",
]


def __getattr__(name: str) -> Any:
    """Lazy-load submodules on first access to avoid circular imports."""
    if name == "RuntimeGate":
        from feature_gate.runtime_gate import RuntimeGate as _RuntimeGate

        return _RuntimeGate
    if name == "ModuleNotEnabledError":
        from feature_gate.runtime_gate import ModuleNotEnabledError as _ModuleNotEnabledError

        return _ModuleNotEnabledError
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")