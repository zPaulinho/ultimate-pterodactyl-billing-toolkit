"""Feature manifest data models.

Shared data classes used by both the feature manifest module and the manifest
persistence module, without creating circular imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

DEFAULT_MANIFEST_PATH = Path.home() / ".config" / "hosting-deployer" / "feature-gate.json"

_MODULE_IDS = frozenset(
    {
        "fleet",
        "network",
        "observability",
        "minecraft_tools",
        "ai_assistant",
        "listing_platform",
        "mail",
        "resilience",
    }
)


@dataclass
class ModuleState:
    """Runtime state of a single Generation 4 module."""

    module_id: str
    enabled: bool = False
    reason: str | None = None  # why disabled / postponed
    configured_at: str | None = None


@dataclass
class FeatureManifest:
    """Versioned, human-readable manifest of Generation 4 module choices.

    Stored as JSON. Can be changed at any time (enable, disable, postpone).
    Dependency checks are enforced: enabling a module that needs another will
    ask whether to enable the dependency too.
    """

    version: int = 1
    modules: dict[str, ModuleState] = field(default_factory=dict)
    ha_level: Literal["none", "warm_standby", "active_failover"] = "none"
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.modules:
            # All modules start disabled (opt-in by design).
            self.modules = {mid: ModuleState(module_id=mid) for mid in sorted(_MODULE_IDS)}

    def is_enabled(self, module_id: str) -> bool:
        return self.modules.get(module_id, ModuleState(module_id=mid if False else module_id)).enabled

    def enabled_modules(self) -> list[str]:
        return sorted(mid for mid, st in self.modules.items() if st.enabled)

    def disabled_modules(self) -> list[str]:
        return sorted(mid for mid, st in self.modules.items() if not st.enabled)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "modules": {
                mid: {
                    "enabled": st.enabled,
                    "reason": st.reason,
                    "configured_at": st.configured_at,
                }
                for mid, st in self.modules.items()
            },
            "ha_level": self.ha_level,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FeatureManifest":
        version = data.get("version", 1)
        modules: dict[str, ModuleState] = {}
        for mid in _MODULE_IDS:
            raw = data.get("modules", {}).get(mid, {})
            modules[mid] = ModuleState(
                module_id=mid,
                enabled=bool(raw.get("enabled", False)),
                reason=raw.get("reason"),
                configured_at=raw.get("configured_at"),
            )
        ha_level = data.get("ha_level", "none")
        if ha_level not in ("none", "warm_standby", "active_failover"):
            ha_level = "none"
        return cls(version=version, modules=modules, ha_level=ha_level, notes=data.get("notes", ""))

    def description(self, module_id: str) -> str:
        return _DESCRIPTIONS.get(module_id, "")

    def benefits(self, module_id: str) -> str:
        return _BENEFITS.get(module_id, "")

    def costs(self, module_id: str) -> str:
        return _COSTS.get(module_id, "")

    def risks(self, module_id: str) -> str:
        return _RISKS.get(module_id, "")

    def available_modules(self) -> list[dict[str, str]]:
        """Return all modules with enabled/disabled state and metadata (for the UI list)."""
        return [
            {
                "module_id": mid,
                "enabled": self.modules[mid].enabled,
                "description": self.description(mid),
                "benefits": self.benefits(mid),
                "costs": self.costs(mid),
                "risks": self.risks(mid),
            }
            for mid in sorted(self.modules)
        ]


_DESCRIPTIONS: dict[str, str] = {
    "fleet": "Node and Wings fleet manager: install, update, health, capacity, placement.",
    "network": "Network and DDoS protection: firewall, rate limiting, proxy, detection, playbooks.",
    "observability": "Metrics, logs, dashboards, alerting, status page, synthetic checks.",
    "minecraft_tools": "Minecraft client tools: software, plugins, worlds, config, tuning, crash analyzer.",
    "ai_assistant": "AI support and admin assistant: tickets, diagnostics, copilot, guardrails.",
    "listing_platform": "Minecraft server listing platform: votes, Paymenter bridge, moderation, SEO.",
    "mail": "Integrated mail with BillionMail: SMTP, deliverability, templates, newsletters.",
    "resilience": "High availability and disaster recovery: replication, standby, backups, drills.",
}

_BENEFITS: dict[str, str] = {
    "fleet": "Centralized control of game nodes; capacity guard integrated with Paymenter.",
    "network": "Safer network, controlled game-port exposure, attack detection with alerts.",
    "observability": "Real visibility of the stack; early alerts before customers are affected.",
    "minecraft_tools": "Direct value for Minecraft customers; fewer support tickets.",
    "ai_assistant": "Lower support load; consistent replies; diagnosis suggested, never auto-executed.",
    "listing_platform": "Monetization via featured listings; synergy with NexusNodes hosting.",
    "mail": "Billing and support mail with your own brand; delivery monitored.",
    "resilience": "Business continuity; defined RPO/RTO; tested recovery drills.",
}

_COSTS: dict[str, str] = {
    "fleet": "High complexity (remote SSH installs, systemd, Docker, Panel v1/v2 differences).",
    "network": "High (firewall changes on real nodes; risk of cutting SSH access).",
    "observability": "Medium (monitoring stack consumes CPU/RAM/disk; lightweight profile available).",
    "minecraft_tools": "High (large surface; third-party APIs with terms; checksums to verify).",
    "ai_assistant": "High (provider choice is yours; API costs and privacy to manage).",
    "listing_platform": "Medium-high (full web platform, vote system, API, moderation).",
    "mail": "Medium (DNS setup, IP reputation warm-up; possible external relay needed).",
    "resilience": "High (second server, replicated storage, added operational complexity).",
}

_RISKS: dict[str, str] = {
    "network": "High: firewall misconfigurations can make a node unreachable; test in staging first.",
    "observability": "Low-Medium: read-only; exporters misconfigured can expose metrics publicly.",
    "minecraft_tools": "Medium: plugins/mods are untrusted code — inspect before installing.",
    "ai_assistant": "Medium: customer-data privacy when sending to models; accuracy unmeasured until tested.",
    "listing_platform": "Medium: fake votes and abuse require active moderation.",
    "mail": "Medium: self-hosted mail deliverability is not guaranteed; a relay may be wiser.",
    "resilience": "High: HA misconfiguration can cause split-brain; drills in production require consent.",
}

DESCRIPTIONS = _DESCRIPTIONS
BENEFITS = _BENEFITS
COSTS = _COSTS
RISKS = _RISKS

__all__ = [
    "FeatureManifest",
    "ModuleState",
    "DESCRIPTIONS",
    "BENEFITS",
    "COSTS",
    "RISKS",
    "_MODULE_IDS",
]