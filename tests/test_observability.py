"""Tests for Generation 4 Module C — Observability.

Tests metrics collection, alerting with cooldowns, synthetic checks,
and SLO calculations using mock executors (no real hosts touched).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from observability import (
    AlertManager,
    AlertRule,
    AlertSeverity,
    AlertState,
    HealthStatus,
    MetricSnapshot,
    MetricType,
    MetricsCollector,
    SLOCalculator,
    SyntheticChecker,
)
from core.exceptions import ValidationError


class _MockExecutor:
    """Mock executor that returns canned probe output (read-only)."""

    def __init__(self, outputs: dict[str, str]) -> None:
        self.outputs = outputs
        self.commands: list[list[str]] = []

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        from deployment.base import CommandResult

        joined = " ".join(cmd)
        if stdin_data:
            joined += "\n" + stdin_data
        for marker, output in self.outputs.items():
            if marker in joined:
                return CommandResult(command=cmd, exit_code=0, stdout=output, stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return ""

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        raise AssertionError("Observability collector must never write files")

    def file_exists(self, remote_path: str) -> bool:
        return False

    def target_label(self) -> str:
        return "node-1"


def test_metrics_collector_disk_and_memory() -> None:
    exec_ = _MockExecutor(
        {
            "df -P / 2>/dev/null | tail -1 | awk '{print $5}' | tr -d '%'": "45\n",
            "free | grep Mem | awk '{print $3/$2 * 100}'": "62.5\n",
        }
    )
    collector = MetricsCollector(exec_)
    snapshots = collector.collect()
    metrics = {s.metric for s in snapshots}
    assert MetricType.disk in metrics
    assert MetricType.memory in metrics
    disk_snap = next(s for s in snapshots if s.metric == MetricType.disk)
    assert disk_snap.value == 45.0
    mem_snap = next(s for s in snapshots if s.metric == MetricType.memory)
    assert mem_snap.value == 62.5


def test_metrics_collector_summary() -> None:
    exec_ = _MockExecutor(
        {
            "df -P / 2>/dev/null | tail -1 | awk '{print $5}' | tr -d '%'": "45\n",
            "free | grep Mem | awk '{print $3/$2 * 100}'": "62.5\n",
        }
    )
    collector = MetricsCollector(exec_)
    collector.collect()
    summary = collector.summary()
    assert MetricType.disk.value in summary
    assert summary[MetricType.disk.value]["value"] == 45.0


def test_alert_manager_fire_and_cooldown() -> None:
    am = AlertManager()
    am.add_rule(
        AlertRule(
            rule_id="high_memory",
            metric=MetricType.memory,
            threshold=80.0,
            severity=AlertSeverity.warning,
            cooldown_seconds=60,
        )
    )
    snap = MetricSnapshot(
        metric=MetricType.memory,
        value=90.0,
        unit="percent",
        recorded_at=datetime.now(timezone.utc).isoformat(),
    )
    fired = am.evaluate([snap])
    assert len(fired) == 1
    assert fired[0].severity == AlertSeverity.warning
    assert len(am.active_alerts()) == 1

    # Cooldown: second evaluation immediately after should not fire
    fired2 = am.evaluate([snap])
    assert fired2 == []
    assert len(am.active_alerts()) == 1

    # Resolve the alert
    assert am.resolve_alert("high_memory") is True
    assert len(am.active_alerts()) == 0
    assert am.resolve_alert("high_memory") is False  # Already resolved


def test_alert_rule_validation() -> None:
    with pytest.raises(ValidationError):
        AlertRule(
            rule_id="",
            metric=MetricType.memory,
            threshold=80.0,
            severity=AlertSeverity.warning,
        )
    with pytest.raises(ValidationError):
        AlertRule(
            rule_id="test",
            metric=MetricType.memory,
            threshold=-1.0,
            severity=AlertSeverity.warning,
        )


def test_slo_calculator() -> None:
    sloc = SLOCalculator()
    now = datetime.now(timezone.utc)
    sloc.add_check_result("web", True, now.isoformat())
    sloc.add_check_result("web", True, (now - timedelta(minutes=1)).isoformat())
    sloc.add_check_result("web", False, (now - timedelta(minutes=2)).isoformat())
    sloc.add_check_result("web", True, (now - timedelta(minutes=3)).isoformat())

    uptime = sloc.uptime_percentage("web", 24)
    assert uptime == 75.0  # 3 out of 4 successful

    summary = sloc.summary()
    assert summary["web"]["uptime_percentage_24h"] == 75.0


def test_synthetic_checker_http() -> None:
    exec_ = _MockExecutor({"curl -o /dev/null": "200\n"})
    checker = SyntheticChecker(exec_)
    result = checker.check_http("https://example.com", timeout_seconds=5)
    assert result["url"] == "https://example.com"
    assert result["type"] == "http"
    assert result["success"] is True
    assert result["status_code"] == "200"


def test_synthetic_checker_tcp() -> None:
    exec_ = _MockExecutor({"timeout 5 bash -c 'echo > /dev/tcp/example.com/80'": "OK\n"})
    checker = SyntheticChecker(exec_)
    result = checker.check_tcp("example.com", 80, timeout_seconds=5)
    assert result["host"] == "example.com"
    assert result["port"] == 80
    assert result["type"] == "tcp"
    assert result["success"] is True


def test_alert_severity_and_state_enums() -> None:
    assert AlertSeverity.info == "info"
    assert AlertSeverity.warning == "warning"
    assert AlertSeverity.critical == "critical"
    assert AlertState.firing == "firing"
    assert AlertState.resolved == "resolved"
    assert AlertState.pending == "pending"


def test_metric_type_enums() -> None:
    assert MetricType.disk == "disk"
    assert MetricType.memory == "memory"
    assert MetricType.queue_size == "queue_size"
    assert MetricType.failed_jobs == "failed_jobs"
    assert MetricType.error_rate == "error_rate"
    assert MetricType.database_health == "database_health"
    assert MetricType.ssl_expiry == "ssl_expiry"
    assert MetricType.backup_status == "backup_status"
    assert MetricType.uptime == "uptime"
    assert MetricType.response_time == "response_time"


def test_health_status() -> None:
    hs = HealthStatus(status="healthy", score=95, checks={"disk": True, "memory": True}, messages=["All systems nominal"])
    assert hs.status == "healthy"
    assert hs.score == 95
    assert hs.checks["disk"] is True
    assert len(hs.messages) == 1


def test_alert_summary_json_serializable() -> None:
    import json

    am = AlertManager()
    am.add_rule(
        AlertRule(
            rule_id="test_rule",
            metric=MetricType.disk,
            threshold=90.0,
            severity=AlertSeverity.critical,
        )
    )
    snap = MetricSnapshot(
        metric=MetricType.disk,
        value=95.0,
        unit="percent",
        recorded_at=datetime.now(timezone.utc).isoformat(),
    )
    am.evaluate([snap])
    summary = am.summary()
    json.dumps(summary)  # must not raise
    assert summary["active_alerts"] == 1


def test_metrics_collector_unreadable_values() -> None:
    exec_ = _MockExecutor(
        {
            "df -P / 2>/dev/null | tail -1 | awk '{print $5}' | tr -d '%'": "not_a_number\n",
            "free | grep Mem | awk '{print $3/$2 * 100}'": "not_a_number\n",
        }
    )
    collector = MetricsCollector(exec_)
    snapshots = collector.collect()
    # Unreadable values should not crash; they're simply skipped
    assert len(snapshots) == 0
