"""Feature manifest persistence: load/save the JSON manifest file."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from feature_gate._models import (
    DEFAULT_MANIFEST_PATH,
    FeatureManifest,
    ModuleState,
    _MODULE_IDS,
)
from core.exceptions import ValidationError

DEFAULT_MANIFEST_PATH = Path.home() / ".config" / "hosting-deployer" / "feature-gate.json"


def load_manifest(path: Path | None = None) -> FeatureManifest:
    """Load the feature manifest from disk, or return a fresh disabled one."""
    manifest_path = path or DEFAULT_MANIFEST_PATH
    if not manifest_path.exists():
        return FeatureManifest()
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(
            f"Could not read feature manifest {manifest_path}: {exc}",
            remediation="Delete or fix the manifest file and retry.",
        ) from exc
    return FeatureManifest.from_dict(data)


def save_manifest(manifest: FeatureManifest, path: Path | None = None) -> None:
    """Persist the manifest atomically."""
    manifest_path = path or DEFAULT_MANIFEST_PATH
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    data = manifest.to_dict()
    data["configured_at"] = datetime.now(timezone.utc).isoformat()
    tmp_path = manifest_path.with_name(manifest_path.name + ".tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, manifest_path)


def set_module_enabled(
    manifest: FeatureManifest,
    module_id: str,
    enabled: bool,
    *,
    reason: str | None = None,
    path: Path | None = None,
) -> FeatureManifest:
    """Enable or disable a module and persist the manifest.

    Returns a new FeatureManifest (immutable-style update).
    """
    if module_id not in _MODULE_IDS:
        raise ValidationError(
            f"Unknown Generation 4 module: {module_id!r}",
            remediation=f"Use one of: {', '.join(sorted(_MODULE_IDS))}.",
        )
    modules = dict(manifest.modules)
    st = modules.get(module_id, ModuleState(module_id=module_id))
    modules[module_id] = ModuleState(
        module_id=module_id,
        enabled=enabled,
        reason=reason if not enabled else None,
        configured_at=datetime.now(timezone.utc).isoformat() if enabled else st.configured_at,
    )
    return FeatureManifest(
        version=manifest.version,
        modules=modules,
        ha_level=manifest.ha_level,
        notes=manifest.notes,
    )


__all__ = [
    "load_manifest",
    "save_manifest",
    "set_module_enabled",
    "DEFAULT_MANIFEST_PATH",
]
