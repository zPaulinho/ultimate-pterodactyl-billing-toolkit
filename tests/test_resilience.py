"""Tests for Generation 4 Module H — High Availability & Disaster Recovery.

Tests inventory management, replication, standby, DR drills, backups,
and cost estimation.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from resilience import (
    BackupConfig,
    BackupManager,
    ComponentInventory,
    ComponentInventoryManager,
    ComponentType,
    CostEstimate,
    CostEstimator,
    DRDrillResult,
    DRDrillManager,
    HALevel,
    HAManager,
    ReplicationConfig,
    ReplicationManager,
    StandbyConfig,
    StandbyManager,
)


def test_component_inventory() -> None:
    mgr = ComponentInventoryManager()
    comp = ComponentInventory(
        component_id="panel1",
        name="Pterodactyl Panel",
        type="panel",
        host="panel.example.com",
        port=8080,
        status="healthy",
    )
    mgr.add_component(comp)
    assert mgr.get_component("panel1") is comp
    assert mgr.get_component("nonexistent") is None


def test_component_inventory_list_by_type() -> None:
    mgr = ComponentInventoryManager()
    mgr.add_component(
        ComponentInventory(
            component_id="panel1",
            name="Panel",
            type="panel",
            host="panel.example.com",
        )
    )
    mgr.add_component(
        ComponentInventory(
            component_id="paymenter1",
            name="Paymenter",
            type="paymenter",
            host="billing.example.com",
        )
    )
    panels = mgr.list_components("panel")
    assert len(panels) == 1
    assert panels[0].name == "Panel"
    all_comps = mgr.list_components()
    assert len(all_comps) == 2


def test_component_status_update() -> None:
    mgr = ComponentInventoryManager()
    mgr.add_component(
        ComponentInventory(
            component_id="panel1",
            name="Panel",
            type="panel",
            host="panel.example.com",
        )
    )
    assert mgr.update_status("panel1", "degraded") is True
    assert mgr.get_component("panel1").status == "degraded"
    assert mgr.update_status("nonexistent", "healthy") is False


def test_replication_manager() -> None:
    mgr = ReplicationManager()
    rep = ReplicationConfig(
        source_host="db1.example.com",
        source_port=3306,
        replica_host="db2.example.com",
        replica_port=3306,
    )
    mgr.add_replication(rep)
    assert mgr.get_replication("db1.example.com", 3306) is rep
    assert mgr.get_replication("nonexistent", 3306) is None


def test_replication_status_update() -> None:
    mgr = ReplicationManager()
    mgr.add_replication(
        ReplicationConfig(
            source_host="db1.example.com",
            source_port=3306,
            replica_host="db2.example.com",
            replica_port=3306,
        )
    )
    assert mgr.update_replication_status("db1.example.com", 3306, 5, True) is True
    rep = mgr.get_replication("db1.example.com", 3306)
    assert rep.replication_lag_seconds == 5
    assert rep.is_healthy is True


def test_standby_manager() -> None:
    mgr = StandbyManager()
    standby = StandbyConfig(
        component_id="panel1",
        standby_host="standby-panel.example.com",
    )
    mgr.add_standby(standby)
    assert mgr.get_standby("panel1") is standby
    assert mgr.get_standby("nonexistent") is None


def test_dr_drill_manager() -> None:
    mgr = DRDrillManager()
    drill = mgr.create_drill("drill1", "database_failure")
    assert drill.drill_id == "drill1"
    assert drill.scenario == "database_failure"
    assert drill.success is False
    assert drill.completed_at is None

    # Complete the drill
    assert mgr.complete_drill("drill1", True, 300.0, "Successful drill") is True
    assert drill.success is True
    assert drill.recovery_time_seconds == 300.0
    assert drill.completed_at is not None

    # Complete non-existent drill
    assert mgr.complete_drill("nonexistent", True, 10.0) is False


def test_backup_manager() -> None:
    mgr = BackupManager()
    backup = BackupConfig(
        component_id="panel1",
        backup_type="full",
        schedule_cron="0 2 * * *",
        retention_days=7,
        encryption=True,
        offsite=True,
    )
    mgr.add_backup_config(backup)
    assert mgr.get_backup_config("panel1") is backup
    assert mgr.get_backup_config("nonexistent") is None


def test_cost_estimator() -> None:
    estimator = CostEstimator()
    components = {
        "panel": True,
        "paymenter": True,
        "database": True,
        "redis": False,
        "wings": True,
        "mail": False,
        "dns": True,
        "listing": False,
        "monitoring": True,
    }

    # No HA
    estimate_none = estimator.estimate_cost(HALevel.none, components)
    assert estimate_none.monthly_cost_usd == 270.0  # 50+50+100+30+10+30 = 270
    assert estimate_none.setup_cost_usd == 540.0

    # Warm standby
    estimate_warm = estimator.estimate_cost(HALevel.warm_standby, components)
    assert estimate_warm.monthly_cost_usd == 405.0  # 270 * 1.5
    assert estimate_warm.setup_cost_usd == 810.0

    # Active failover
    estimate_active = estimator.estimate_cost(HALevel.active_failover, components)
    assert estimate_active.monthly_cost_usd == 540.0  # 270 * 2.0
    assert estimate_active.setup_cost_usd == 1080.0


def test_cost_estimator_empty_components() -> None:
    estimator = CostEstimator()
    estimate = estimator.estimate_cost(HALevel.none, {})
    assert estimate.monthly_cost_usd == 0.0
    assert estimate.setup_cost_usd == 0.0


def test_ha_manager() -> None:
    mgr = HAManager()
    assert mgr.get_ha_level() == HALevel.none

    mgr.set_ha_level(HALevel.warm_standby)
    assert mgr.get_ha_level() == HALevel.warm_standby

    mgr.set_ha_level(HALevel.active_failover)
    assert mgr.get_ha_level() == HALevel.active_failover


def test_ha_manager_drill() -> None:
    mgr = HAManager()
    drill = mgr.create_drill("drill1", "database_failure")
    assert drill.drill_id == "drill1"
    assert drill.scenario == "database_failure"

    assert mgr.complete_drill("drill1", True, 120.0, "Successful") is True
    assert drill.success is True
    assert drill.recovery_time_seconds == 120.0


def test_ha_manager_summary() -> None:
    mgr = HAManager()
    mgr.set_ha_level(HALevel.warm_standby)
    mgr.inventory.add_component(
        ComponentInventory(
            component_id="panel1",
            name="Panel",
            type="panel",
            host="panel.example.com",
        )
    )
    mgr.replication.add_replication(
        ReplicationConfig(
            source_host="db1.example.com",
            source_port=3306,
            replica_host="db2.example.com",
            replica_port=3306,
        )
    )
    mgr.standby.add_standby(
        StandbyConfig(
            component_id="panel1",
            standby_host="standby.example.com",
        )
    )

    summary = mgr.summary()
    assert summary["ha_level"] == "warm_standby"
    assert summary["components"] == 1
    assert summary["replications"] == 1
    assert summary["standbys"] == 1


def test_ha_level_enum() -> None:
    assert HALevel.none == "none"
    assert HALevel.warm_standby == "warm_standby"
    assert HALevel.active_failover == "active_failover"


def test_component_type_enum() -> None:
    assert ComponentType.panel == "panel"
    assert ComponentType.paymenter == "paymenter"
    assert ComponentType.database == "database"
    assert ComponentType.redis == "redis"
    assert ComponentType.wings == "wings"
    assert ComponentType.mail == "mail"
    assert ComponentType.dns == "dns"
    assert ComponentType.listing == "listing"
    assert ComponentType.monitoring == "monitoring"
