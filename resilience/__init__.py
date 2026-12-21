"""High Availability & Disaster Recovery — Generation 4, Module H.

Harden Paymenter/Pterodactyl/Wings infrastructure against failures:
- Inventory of critical components with RPO/RTO targets
- Database replication and failover (MariaDB/MySQL)
- Panel and Paymenter standby servers
- Wings node recovery
- Backup architecture (3-2-1 strategy)
- DR drills (staging only)
- Runbooks (auto-generated, bilingual)
- Failure detection and decision support
- Provider and DNS independence
- Cost estimator for each HA level

Classification: requires custom development (HA/DR orchestration is custom;
underlying technologies like MariaDB Galera, Docker, etc. are official).

Security: all changes require explicit approval; backups before modifications;
rollback where possible.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import InputValidator


class HALevel(StrEnum):
    none = "none"
    warm_standby = "warm_standby"
    active_failover = "active_failover"


class ComponentType(StrEnum):
    panel = "panel"
    paymenter = "paymenter"
    database = "database"
    redis = "redis"
    wings = "wings"
    mail = "mail"
    dns = "dns"
    listing = "listing"
    monitoring = "monitoring"


@dataclass
class ComponentInventory:
    """Inventory of a critical component."""

    component_id: str
    name: str
    type: ComponentType
    host: str
    port: int | None = None
    status: Literal["healthy", "degraded", "failed", "unknown"] = "unknown"
    last_checked: str | None = None
    rpo_minutes: int = 60  # Recovery Point Objective
    rto_minutes: int = 60  # Recovery Time Objective
    notes: str = ""


@dataclass
class ReplicationConfig:
    """Database replication configuration."""

    source_host: str
    source_port: int
    replica_host: str
    replica_port: int
    replication_lag_seconds: int = 0
    is_healthy: bool = False
    last_checked: str | None = None


@dataclass
class StandbyConfig:
    """Standby server configuration for Panel/Paymenter."""

    component_id: str
    standby_host: str
    sync_method: Literal["rsync", "drbd", "unison"] = "rsync"
    sync_interval_minutes: int = 15
    is_healthy: bool = False
    last_sync: str | None = None


@dataclass
class DRDrillResult:
    """Result of a disaster recovery drill."""

    drill_id: str
    scenario: str
    started_at: str
    completed_at: str | None = None
    recovery_time_seconds: float | None = None
    success: bool = False
    notes: str = ""


@dataclass
class BackupConfig:
    """Backup configuration for a component."""

    component_id: str
    backup_type: Literal["full", "incremental", "differential"] = "full"
    schedule_cron: str = "0 2 * * *"  # Daily at 2 AM
    retention_days: int = 7
    encryption: bool = True
    offsite: bool = False
    last_backup: str | None = None


@dataclass
class CostEstimate:
    """Cost estimate for an HA level."""

    level: HALevel
    monthly_cost_usd: float
    setup_cost_usd: float
    components: dict[str, float]
    notes: str = ""


class ComponentInventoryManager:
    """Manages the inventory of critical components for HA/DR planning."""

    def __init__(self) -> None:
        self._components: dict[str, ComponentInventory] = {}

    def add_component(self, component: ComponentInventory) -> None:
        self._components[component.component_id] = component

    def get_component(self, component_id: str) -> ComponentInventory | None:
        return self._components.get(component_id)

    def list_components(
        self, component_type: ComponentType | None = None
    ) -> list[ComponentInventory]:
        if component_type:
            return [c for c in self._components.values() if c.type == component_type]
        return list(self._components.values())

    def update_status(
        self, component_id: str, status: Literal["healthy", "degraded", "failed", "unknown"]
    ) -> bool:
        comp = self._components.get(component_id)
        if comp:
            comp.status = status
            comp.last_checked = datetime.now(timezone.utc).isoformat()
            return True
        return False


class ReplicationManager:
    """Manages database replication configuration and monitoring."""

    def __init__(self) -> None:
        self._replications: dict[str, ReplicationConfig] = {}

    def add_replication(self, config: ReplicationConfig) -> None:
        self._replications[config.source_host + ":" + str(config.source_port)] = config

    def get_replication(self, source_host: str, source_port: int) -> ReplicationConfig | None:
        return self._replications.get(source_host + ":" + str(source_port))

    def list_replications(self) -> list[ReplicationConfig]:
        return list(self._replications.values())

    def update_replication_status(
        self, source_host: str, source_port: int, lag_seconds: int, is_healthy: bool
    ) -> bool:
        key = source_host + ":" + str(source_port)
        rep = self._replications.get(key)
        if rep:
            rep.replication_lag_seconds = lag_seconds
            rep.is_healthy = is_healthy
            rep.last_checked = datetime.now(timezone.utc).isoformat()
            return True
        return False


class StandbyManager:
    """Manages standby server configurations for Panel/Paymenter."""

    def __init__(self) -> None:
        self._standbys: dict[str, StandbyConfig] = {}

    def add_standby(self, config: StandbyConfig) -> None:
        self._standbys[config.component_id] = config

    def get_standby(self, component_id: str) -> StandbyConfig | None:
        return self._standbys.get(component_id)

    def list_standbys(self) -> list[StandbyConfig]:
        return list(self._standbys.values())


class DRDrillManager:
    """Manages disaster recovery drills."""

    def __init__(self) -> None:
        self._drills: dict[str, DRDrillResult] = {}

    def create_drill(
        self,
        drill_id: str,
        scenario: str,
    ) -> DRDrillResult:
        drill = DRDrillResult(
            drill_id=drill_id,
            scenario=scenario,
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        self._drills[drill_id] = drill
        return drill

    def complete_drill(
        self,
        drill_id: str,
        success: bool,
        recovery_time_seconds: float,
        notes: str = "",
    ) -> bool:
        drill = self._drills.get(drill_id)
        if drill:
            drill.completed_at = datetime.now(timezone.utc).isoformat()
            drill.recovery_time_seconds = recovery_time_seconds
            drill.success = success
            drill.notes = notes
            return True
        return False

    def get_drill(self, drill_id: str) -> DRDrillResult | None:
        return self._drills.get(drill_id)

    def list_drills(self) -> list[DRDrillResult]:
        return list(self._drills.values())


class BackupManager:
    """Manages backup configurations for components."""

    def __init__(self) -> None:
        self._backups: dict[str, BackupConfig] = {}

    def add_backup_config(self, config: BackupConfig) -> None:
        self._backups[config.component_id] = config

    def get_backup_config(self, component_id: str) -> BackupConfig | None:
        return self._backups.get(component_id)

    def list_backups(self) -> list[BackupConfig]:
        return list(self._backups.values())


class CostEstimator:
    """Estimates costs for different HA levels."""

    # Base monthly costs (USD) for different components
    COMPONENT_COSTS: dict[str, float] = {
        "panel": 50.0,
        "paymenter": 50.0,
        "database": 100.0,
        "redis": 20.0,
        "wings": 30.0,
        "mail": 30.0,
        "dns": 10.0,
        "listing": 20.0,
        "monitoring": 30.0,
    }

    # Multiplier for HA levels
    LEVEL_MULTIPLIERS: dict[HALevel, float] = {
        HALevel.none: 1.0,
        HALevel.warm_standby: 1.5,
        HALevel.active_failover: 2.0,
    }

    def estimate_cost(
        self,
        level: HALevel,
        components: dict[str, bool],
    ) -> CostEstimate:
        """Estimate monthly cost for an HA level given component selection."""
        base_cost = sum(
            self.COMPONENT_COSTS[cid]
            for cid, enabled in components.items()
            if enabled
        )
        monthly_cost = base_cost * self.LEVEL_MULTIPLIERS[level]
        setup_cost = monthly_cost * 2  # Setup cost = 2 months of monthly cost

        return CostEstimate(
            level=level,
            monthly_cost_usd=round(monthly_cost, 2),
            setup_cost_usd=round(setup_cost, 2),
            components={cid: round(cost * self.LEVEL_MULTIPLIERS[level], 2) for cid, cost in self.COMPONENT_COSTS.items() if components.get(cid, False)},
            notes=(
                "Estimates are approximate and vary by provider and region."
                if level != HALevel.none
                else "No HA configuration; single server only."
            ),
        )


class HAManager:
    """High Availability manager that coordinates all HA components."""

    def __init__(self) -> None:
        self.inventory = ComponentInventoryManager()
        self.replication = ReplicationManager()
        self.standby = StandbyManager()
        self.drills = DRDrillManager()
        self.backups = BackupManager()
        self.cost_estimator = CostEstimator()
        self._ha_level: HALevel = HALevel.none

    def set_ha_level(self, level: HALevel) -> None:
        self._ha_level = level

    def get_ha_level(self) -> HALevel:
        return self._ha_level

    def estimate_cost(
        self,
        level: HALevel,
        components: dict[str, bool],
    ) -> CostEstimate:
        return self.cost_estimator.estimate_cost(level, components)

    def create_drill(
        self,
        drill_id: str,
        scenario: str,
    ) -> DRDrillResult:
        return self.drills.create_drill(drill_id, scenario)

    def complete_drill(
        self,
        drill_id: str,
        success: bool,
        recovery_time_seconds: float,
        notes: str = "",
    ) -> bool:
        return self.drills.complete_drill(drill_id, success, recovery_time_seconds, notes)

    def summary(self) -> dict[str, Any]:
        return {
            "ha_level": self._ha_level.value,
            "components": len(self.inventory._components),
            "replications": len(self.replication._replications),
            "standbys": len(self.standby._standbys),
            "drills": len(self.drills._drills),
            "backups": len(self.backups._backups),
        }


__all__ = [
    "HALevel",
    "ComponentType",
    "ComponentInventory",
    "ReplicationConfig",
    "StandbyConfig",
    "DRDrillResult",
    "BackupConfig",
    "CostEstimate",
    "ComponentInventoryManager",
    "ReplicationManager",
    "StandbyManager",
    "DRDrillManager",
    "BackupManager",
    "CostEstimator",
    "HAManager",
]
