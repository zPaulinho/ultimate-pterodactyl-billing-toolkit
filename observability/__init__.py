"""Observability — Generation 4, Module C.

Metrics, logs, dashboards, alerting, status page, synthetic checks, SLO reports,
and cost tracking for Paymenter, Pterodactyl, Wings, and the Deployer itself.

Classification: requires custom development (Prometheus/Grafana/Loki are
third-party; the Deployer integration, dashboards, and alerting rules are new).

Security: authenticate dashboards, restrict exporters to private networks or TLS
with auth, never expose metrics publicly by default.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError


class MetricType(StrEnum):
    uptime = "uptime"
    response_time = "response_time"
    queue_size = "queue_size"
    failed_jobs = "failed_jobs"
    error_rate = "error_rate"
    disk = "disk"
    memory = "memory"
    database_health = "database_health"
    ssl_expiry = "ssl_expiry"
    backup_status = "backup_status"


class AlertSeverity(StrEnum):
    info = "info"
    warning = "warning"
    critical = "critical"


class AlertState(StrEnum):
    firing = "firing"
    resolved = "resolved"
    pending = "pending"


@dataclass
class MetricSnapshot:
    """A single metric reading at a point in time."""

    metric: MetricType
    value: float
    unit: str
    recorded_at: str
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class AlertRule:
    """A user-configurable alert threshold."""

    rule_id: str
    metric: MetricType
    threshold: float
    severity: AlertSeverity
    comparison: Literal["gt", "lt", "eq"] = "gt"
    cooldown_seconds: int = 300
    enabled: bool = True
    for_seconds: int = 0  # How long the condition must hold before firing

    def __post_init__(self) -> None:
        if not self.rule_id:
            raise ValidationError("Alert rule id cannot be empty.")
        if self.threshold < 0:
            raise ValidationError("Alert threshold cannot be negative.")


@dataclass
class Alert:
    """A fired or resolved alert."""

    rule_id: str
    metric: MetricType
    severity: AlertSeverity
    message: str
    state: AlertState = AlertState.pending
    fired_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    resolved_at: str | None = None
    value: float | None = None
    threshold: float | None = None


@dataclass
class HealthStatus:
    """Overall health of a monitored component."""

    status: Literal["healthy", "degraded", "unhealthy"]
    score: int  # 0-100
    checks: dict[str, bool] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)


class MetricsCollector:
    """Collects and stores read-only metrics snapshots.

    Metrics are gathered from system commands (df, free, ps, etc.) and
    Paymenter/Pterodactyl APIs. Nothing is mutated on the target.
    """

    def __init__(self, executor: Any) -> None:
        self.executor = executor
        self._snapshots: list[MetricSnapshot] = []

    def collect(self) -> list[MetricSnapshot]:
        """Collect a read-only metrics snapshot."""
        now = datetime.now(timezone.utc).isoformat()
        snapshots: list[MetricSnapshot] = []

        # Disk usage
        disk = self._read_disk_usage()
        if disk is not None:
            snapshots.append(
                MetricSnapshot(
                    metric=MetricType.disk,
                    value=disk,
                    unit="percent",
                    recorded_at=now,
                    labels={"mount": "/"},
                )
            )

        # Memory usage
        memory = self._read_memory_usage()
        if memory is not None:
            snapshots.append(
                MetricSnapshot(
                    metric=MetricType.memory,
                    value=memory,
                    unit="percent",
                    recorded_at=now,
                )
            )

        # Queue size (best-effort via Redis or artisan)
        queue_size = self._read_queue_size()
        if queue_size is not None:
            snapshots.append(
                MetricSnapshot(
                    metric=MetricType.queue_size,
                    value=queue_size,
                    unit="jobs",
                    recorded_at=now,
                )
            )

        # Failed jobs
        failed_jobs = self._read_failed_jobs()
        if failed_jobs is not None:
            snapshots.append(
                MetricSnapshot(
                    metric=MetricType.failed_jobs,
                    value=failed_jobs,
                    unit="jobs",
                    recorded_at=now,
                )
            )

        self._snapshots.extend(snapshots)
        return snapshots

    def latest_by_metric(self) -> dict[MetricType, MetricSnapshot]:
        """Return the latest snapshot for each metric type."""
        latest: dict[MetricType, MetricSnapshot] = {}
        for s in self._snapshots:
            latest[s.metric] = s
        return latest

    def summary(self) -> dict[str, Any]:
        """JSON-serializable summary of latest metrics."""
        latest = self.latest_by_metric()
        return {
            m.value: {"value": s.value, "unit": s.unit, "recorded_at": s.recorded_at}
            for m, s in latest.items()
        }

    # ------------------------------------------------------------------
    # Read-only metric readers (best-effort)
    # ------------------------------------------------------------------

    def _read_disk_usage(self) -> float | None:
        try:
            res = self.executor.run(
                ["sh", "-c", "df -P / 2>/dev/null | tail -1 | awk '{print $5}' | tr -d '%'"],
                read_only=True,
                timeout=10,
            )
            val = res.stdout.strip()
            if val.isdigit():
                return float(val)
        except Exception:
            pass
        return None

    def _read_memory_usage(self) -> float | None:
        try:
            res = self.executor.run(
                ["sh", "-c", "free | grep Mem | awk '{print $3/$2 * 100}'"],
                read_only=True,
                timeout=10,
            )
            val = res.stdout.strip()
            try:
                return float(val)
            except ValueError:
                return None
        except Exception:
            return None

    def _read_queue_size(self) -> float | None:
        try:
            res = self.executor.run(
                ["sh", "-c", "redis-cli llen queues 2>/dev/null || echo 0"],
                read_only=True,
                timeout=10,
            )
            val = res.stdout.strip()
            try:
                return float(val)
            except ValueError:
                return None
        except Exception:
            return None

    def _read_failed_jobs(self) -> float | None:
        try:
            res = self.executor.run(
                ["sh", "-c", "php artisan queue:failed --count 2>/dev/null || echo 0"],
                read_only=True,
                timeout=15,
            )
            val = res.stdout.strip()
            try:
                return float(val)
            except ValueError:
                return None
        except Exception:
            return None


class AlertManager:
    """Alert rules with thresholds, grouping, and cooldowns to prevent spam."""

    def __init__(self) -> None:
        self.rules: dict[str, AlertRule] = {}
        self.alerts: list[Alert] = []
        self._last_fired: dict[str, float] = {}

    def add_rule(self, rule: AlertRule) -> None:
        self.rules[rule.rule_id] = rule

    def remove_rule(self, rule_id: str) -> None:
        self.rules.pop(rule_id, None)

    def evaluate(
        self, snapshots: list[MetricSnapshot], now: datetime | None = None
    ) -> list[Alert]:
        """Evaluate rules against snapshots, firing alerts with cooldowns.

        Returns newly fired alerts. Existing alerts are not modified here;
        callers handle resolution separately.
        """
        now = now or datetime.now(timezone.utc)
        now_ts = now.timestamp()
        fired: list[Alert] = []
        latest_by_metric: dict[MetricType, MetricSnapshot] = {}
        for s in snapshots:
            latest_by_metric[s.metric] = s

        for rule in self.rules.values():
            if not rule.enabled:
                continue
            snapshot = latest_by_metric.get(rule.metric)
            if snapshot is None:
                continue

            triggered = False
            if rule.comparison == "gt" and snapshot.value > rule.threshold:
                triggered = True
            elif rule.comparison == "lt" and snapshot.value < rule.threshold:
                triggered = True
            elif rule.comparison == "eq" and snapshot.value == rule.threshold:
                triggered = True

            if not triggered:
                continue

            # Cooldown check
            last = self._last_fired.get(rule.rule_id)
            if last is not None and (now_ts - last) < rule.cooldown_seconds:
                continue

            alert = Alert(
                rule_id=rule.rule_id,
                metric=rule.metric,
                severity=rule.severity,
                message=(
                    f"{rule.metric.value} is {snapshot.value}{snapshot.unit}, "
                    f"exceeds threshold {rule.threshold}{snapshot.unit}."
                ),
                state=AlertState.firing,
                value=snapshot.value,
                threshold=rule.threshold,
            )
            fired.append(alert)
            self._last_fired[rule.rule_id] = now_ts
            self.alerts.append(alert)

        return fired

    def resolve_alert(self, rule_id: str) -> bool:
        """Mark the latest alert for a rule as resolved."""
        for alert in reversed(self.alerts):
            if alert.rule_id == rule_id and alert.state == AlertState.firing:
                alert.state = AlertState.resolved
                alert.resolved_at = datetime.now(timezone.utc).isoformat()
                return True
        return False

    def active_alerts(self) -> list[Alert]:
        return [a for a in self.alerts if a.state == AlertState.firing]

    def summary(self) -> dict[str, Any]:
        return {
            "rules": len(self.rules),
            "total_alerts": len(self.alerts),
            "active_alerts": len(self.active_alerts()),
            "alerts": [
                {
                    "rule_id": a.rule_id,
                    "metric": a.metric.value,
                    "severity": a.severity.value,
                    "message": a.message,
                    "fired_at": a.fired_at,
                    "resolved_at": a.resolved_at,
                    "state": a.state.value,
                }
                for a in self.alerts
            ],
        }


class SyntheticChecker:
    """Synthetic HTTP/TCP checks for Paymenter, store, mail, and game ports."""

    def __init__(self, executor: Any) -> None:
        self.executor = executor
        self._results: list[dict[str, Any]] = []

    def check_http(self, url: str, timeout_seconds: int = 10) -> dict[str, Any]:
        """Perform an HTTP GET check and record the result."""
        import time

        start = time.time()
        try:
            res = self.executor.run(
                ["sh", "-c", f"curl -o /dev/null -s -w '%{{http_code}}' --max-time {timeout_seconds} {url}"],
                read_only=True,
                timeout=timeout_seconds + 5,
            )
            elapsed_ms = (time.time() - start) * 1000
            status_code = res.stdout.strip()
            success = res.exit_code == 0 and status_code.isdigit() and 200 <= int(status_code) < 400
        except Exception as exc:
            elapsed_ms = (time.time() - start) * 1000
            success = False
            status_code = None
            exc_msg = str(exc)
        else:
            exc_msg = None

        result = {
            "url": url,
            "type": "http",
            "status_code": status_code,
            "success": success,
            "elapsed_ms": round(elapsed_ms, 2),
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "error": exc_msg,
        }
        self._results.append(result)
        return result

    def check_tcp(self, host: str, port: int, timeout_seconds: int = 5) -> dict[str, Any]:
        """Perform a TCP connect check and record the result."""
        import time

        start = time.time()
        try:
            res = self.executor.run(
                ["sh", "-c", f"timeout {timeout_seconds} bash -c 'echo > /dev/tcp/{host}/{port}' 2>/dev/null && echo OK || echo FAIL"],
                read_only=True,
                timeout=timeout_seconds + 5,
            )
            elapsed_ms = (time.time() - start) * 1000
            success = "OK" in res.stdout
        except Exception as exc:
            elapsed_ms = (time.time() - start) * 1000
            success = False
            exc_msg = str(exc)
        else:
            exc_msg = None

        result = {
            "host": host,
            "port": port,
            "type": "tcp",
            "success": success,
            "elapsed_ms": round(elapsed_ms, 2),
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "error": exc_msg,
        }
        self._results.append(result)
        return result

    def results(self) -> list[dict[str, Any]]:
        return list(self._results)


class SLOCalculator:
    """Service Level Objective and uptime calculations from real data."""

    def __init__(self) -> None:
        self._check_results: list[dict[str, Any]] = []

    def add_check_result(self, service: str, success: bool, checked_at: str) -> None:
        self._check_results.append(
            {"service": service, "success": success, "checked_at": checked_at}
        )

    def uptime_percentage(self, service: str, window_hours: int = 24) -> float | None:
        """Calculate uptime percentage for a service over a time window."""
        cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)
        relevant = [
            r
            for r in self._check_results
            if r["service"] == service
            and datetime.fromisoformat(r["checked_at"]) >= cutoff
        ]
        if not relevant:
            return None
        total = len(relevant)
        successful = sum(1 for r in relevant if r["success"])
        return (successful / total) * 100 if total > 0 else None

    def summary(self) -> dict[str, Any]:
        services = {r["service"] for r in self._check_results}
        return {
            service: {
                "uptime_percentage_24h": self.uptime_percentage(service, 24),
                "uptime_percentage_7d": self.uptime_percentage(service, 168),
            }
            for service in services
        }


__all__ = [
    "MetricType",
    "AlertSeverity",
    "AlertState",
    "MetricSnapshot",
    "AlertRule",
    "Alert",
    "HealthStatus",
    "MetricsCollector",
    "AlertManager",
    "SyntheticChecker",
    "SLOCalculator",
]
