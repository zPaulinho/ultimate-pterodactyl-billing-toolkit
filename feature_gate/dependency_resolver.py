"""Feature dependency resolver.

Checks whether enabling a Generation 4 module requires other modules to be
enabled first. Returns the list of missing dependencies and a human-readable
explanation. The caller (UI) decides whether to auto-enable dependencies or
ask the user.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from feature_gate import FeatureManifest

# Module dependency graph: module_id -> list of required module_ids.
# These are soft recommendations enforced at enable time: enabling a module
# with missing dependencies will surface them to the user for approval.
DEPENDENCIES: dict[str, list[str]] = {
    "observability": ["fleet"],  # observability needs fleet metrics (node data)
    "minecraft_tools": ["fleet"],  # Minecraft tools need node/Wings data
    "listing_platform": ["mail"],  # paid placements need mail for invoices/renewals
    "resilience": ["fleet", "observability"],  # HA needs node + monitoring data
    "mail": [],  # standalone
    "network": [],  # standalone
    "fleet": [],  # standalone
    "ai_assistant": [],  # standalone (uses Paymenter data via Gen 3)
}

_REASONS: dict[str, str] = {
    "observability": "needs fleet node metrics to display fleet health dashboards.",
    "minecraft_tools": "needs fleet node/Wings data to place servers and show status.",
    "listing_platform": "needs mail to send invoice and renewal notifications for featured placements.",
    "resilience": "needs fleet nodes and observability metrics for failover decisions.",
}


@dataclass
class DependencyCheck:
    """Result of checking dependencies for enabling a module."""

    module_id: str
    satisfied: bool
    missing: list[str]
    explanations: dict[str, str]  # missing module_id -> human-readable reason

    def missing_names(self) -> str:
        return ", ".join(sorted(self.missing))


def check_dependencies(
    manifest: FeatureManifest,
    module_id: str,
) -> DependencyCheck:
    """Return which dependencies of ``module_id`` are not yet enabled."""
    required = DEPENDENCIES.get(module_id, [])
    enabled = set(manifest.enabled_modules())
    missing = [dep for dep in required if dep not in enabled]
    explanations = {dep: _REASONS.get(dep, "") for dep in missing}
    return DependencyCheck(
        module_id=module_id,
        satisfied=len(missing) == 0,
        missing=sorted(missing),
        explanations=explanations,
    )

    return DependencyCheck(
        module_id=module_id,
        satisfied=len(missing) == 0,
        missing=sorted(missing),
        explanations=explanations,
    )


def apply_dependencies(
    manifest: FeatureManifest,
    module_id: str,
    *,
    auto_enable_missing: bool = False,
) -> tuple[FeatureManifest, list[str]]:
    """Enable ``module_id`` and optionally auto-enable its missing dependencies.

    Returns the updated manifest and the list of modules that were auto-enabled.
    Returns the original manifest and an empty list if dependencies are missing
    and auto_enable_missing is False (caller must ask the user).
    """
    check = check_dependencies(manifest, module_id)
    if check.missing and not auto_enable_missing:
        return manifest, []

    updated = manifest
    auto_enabled: list[str] = []
    for dep in check.missing:
        updated = _set_enabled(updated, dep, True)
        auto_enabled.append(dep)
    updated = _set_enabled(updated, module_id, True)
    return updated, auto_enabled


def _set_enabled(
    manifest: FeatureManifest,
    module_id: str,
    enabled: bool,
) -> FeatureManifest:
    from feature_gate.manifest import set_module_enabled

    return set_module_enabled(manifest, module_id, enabled)


__all__ = [
    "DependencyCheck",
    "check_dependencies",
    "apply_dependencies",
    "DEPENDENCIES",
]
