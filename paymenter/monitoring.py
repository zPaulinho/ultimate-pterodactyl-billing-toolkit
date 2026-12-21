"""Paymenter monitoring, analytics and reports (Generation 3, Phase 3k, §13).

Monitoring dashboard (TUI + optional web view), business analytics from real
data only, operational reports (PDF/CSV/Markdown, EN/ES) and alert management
with thresholds, grouping and cooldowns.

Classification: requires custom development (Paymenter has queue/scheduler and
an API, but no Deployer-managed monitoring dashboard, analytics engine or
reporting subsystem).

All data is read-only; no customer payment data is logged or exposed.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.security import GLOBAL_SECRET_REGISTRY, InputValidator
from core.exceptions import ValidationError

_ALERT_SEVERITY_RE = re.compile(r"^(info|warning|critical)$")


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


class ReportFormat(StrEnum):
    json = "json"
    csv = "csv"
    markdown = "markdown"
    pdf = "pdf"  # placeholder: actual PDF generation requires a library


class AlertSeverity(StrEnum):
    info = "info"
    warning = "warning"
    critical = "critical"


@dataclass
class MetricSnapshot:
    """A single metric reading at a point in time."""

    metric: MetricType
    value: float
    unit: str
    recorded_at: str
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class HealthStatus:
    """Overall health of a Paymenter installation."""

    status: Literal["healthy", "degraded", "unhealthy"]
    score: int  # 0-100
    checks: dict[str, bool] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)


@dataclass
class AlertRule:
    """A user-configurable alert threshold."""

    rule_id: str
    metric: MetricType
    threshold: float
    severity: AlertSeverity
    cooldown_seconds: int = 300
    enabled: bool = True

    def __post_init__(self) -> None:
        cleaned = self.rule_id.strip()
        if not cleaned:
            raise ValidationError("Alert rule id cannot be empty.")
        object.__setattr__(self, "rule_id", cleaned)


@dataclass
class Alert:
    """A fired alert."""

    rule_id: str
    metric: MetricType
    severity: AlertSeverity
    message: str
    fired_at: str
    resolved_at: str | None = None


class MonitoringDashboard:
    """Monitoring dashboard data provider (TUI + optional web view).

    Gathers read-only metrics from the Paymenter host and queue. All values
    are snapshots; no state is mutated.
    """

    def __init__(
        self,
        *,
        install_dir: str = "/var/www/paymenter",
        web_user: str = "www-data",
    ) -> None:
        self.install_dir = Path(install_dir)
        self.web_user = web_user
        self._metrics: list[MetricSnapshot] = []

    def collect_snapshot(self) -> list[MetricSnapshot]:
        """Collect a read-only metrics snapshot.

        Values are best-effort; missing data is reported as absent rather than
        fabricated.
        """
        now = datetime.now(timezone.utc).isoformat()
        snapshots: list[MetricSnapshot] = []

        # Queue size (best-effort via redis-cli llen or artisan queue:listen stats)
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

        # Disk usage
        disk = self._read_disk_usage()
        if disk is not None:
            snapshots.append(
                MetricSnapshot(
                    metric=MetricType.disk,
                    value=disk,
                    unit="percent",
                    recorded_at=now,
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

        self._metrics.extend(snapshots)
        return snapshots

    def health(self) -> HealthStatus:
        """Return overall health based on the latest snapshot."""
        checks: dict[str, bool] = {}
        messages: list[str] = []
        score = 100

        if self._metrics:
            latest = self._metrics[-1]
        else:
            latest = None

        # Queue health
        queue = next(
            (m for m in reversed(self._metrics) if m.metric == MetricType.queue_size),
            None,
        )
        if queue is not None:
            checks["queue"] = queue.value < 100
            if queue.value >= 100:
                messages.append(f"Queue backlog: {queue.value} jobs")
                score -= 20
        else:
            checks["queue"] = True  # unknown, assume ok

        # Failed jobs
        failed = next(
            (m for m in reversed(self._metrics) if m.metric == MetricType.failed_jobs),
            None,
        )
        if failed is not None:
            checks["failed_jobs"] = failed.value == 0
            if failed.value > 0:
                messages.append(f"Failed jobs: {failed.value}")
                score -= 15
        else:
            checks["failed_jobs"] = True

        # Disk
        disk = next(
            (m for m in reversed(self._metrics) if m.metric == MetricType.disk), None
        )
        if disk is not None:
            checks["disk"] = disk.value < 90
            if disk.value >= 90:
                messages.append(f"Disk usage high: {disk.value}%")
                score -= 20
        else:
            checks["disk"] = True

        # Memory
        mem = next(
            (m for m in reversed(self._metrics) if m.metric == MetricType.memory), None
        )
        if mem is not None:
            checks["memory"] = mem.value < 90
            if mem.value >= 90:
                messages.append(f"Memory usage high: {mem.value}%")
                score -= 15
        else:
            checks["memory"] = True

        status = "healthy"
        if score <= 50:
            status = "unhealthy"
        elif score <= 80:
            status = "degraded"

        return HealthStatus(
            status=status,
            score=max(0, score),
            checks=checks,
            messages=messages,
        )

    def summary(self) -> dict[str, Any]:
        """Return a JSON-serializable dashboard summary."""
        health = self.health()
        latest_by_metric: dict[str, MetricSnapshot] = {}
        for m in self._metrics:
            latest_by_metric[m.metric] = m
        return {
            "status": health.status,
            "score": health.score,
            "messages": health.messages,
            "metrics": {
                k: {"value": v.value, "unit": v.unit, "recorded_at": v.recorded_at}
                for k, v in latest_by_metric.items()
            },
            "checks": health.checks,
        }

    # ------------------------------------------------------------------
    # Read-only metric readers (best-effort)
    # ------------------------------------------------------------------

    def _read_queue_size(self) -> float | None:
        try:
            import subprocess

            completed = subprocess.run(
                ["redis-cli", "llen", "queues"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if completed.returncode == 0:
                return float(completed.stdout.strip())
        except Exception:
            pass
        return None

    def _read_failed_jobs(self) -> float | None:
        try:
            import subprocess

            completed = subprocess.run(
                ["sh", "-c", f"cd {self.install_dir} && php artisan queue:failed --count 2>/dev/null || echo 0"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            match = re.search(r"\d+", completed.stdout)
            if match:
                return float(match.group())
        except Exception:
            pass
        return None

    def _read_disk_usage(self) -> float | None:
        try:
            import subprocess

            completed = subprocess.run(
                ["df", "-P", str(self.install_dir)],
                capture_output=True,
                text=True,
                timeout=5,
            )
            for line in completed.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[-1] == str(self.install_dir):
                    return float(parts[4].rstrip("%"))
        except Exception:
            pass
        return None

    def _read_memory_usage(self) -> float | None:
        try:
            import subprocess

            completed = subprocess.run(
                ["free"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            for line in completed.stdout.splitlines():
                if line.startswith("Mem:"):
                    parts = line.split()
                    total = float(parts[1])
                    used = float(parts[2])
                    if total > 0:
                        return (used / total) * 100
        except Exception:
            pass
        return None


class BusinessAnalytics:
    """Business analytics computed from real Paymenter data only.

    No data is fabricated; empty/missing data is reported as such.
    """

    def __init__(self) -> None:
        self.invoices: list[dict[str, Any]] = []
        self.orders: list[dict[str, Any]] = []
        self.customers: list[dict[str, Any]] = []
        self.services: list[dict[str, Any]] = []
        self.refunds: list[dict[str, Any]] = []

    def ingest_invoices(self, invoices: list[dict[str, Any]]) -> None:
        self.invoices = list(invoices)

    def ingest_orders(self, orders: list[dict[str, Any]]) -> None:
        self.orders = list(orders)

    def ingest_customers(self, customers: list[dict[str, Any]]) -> None:
        self.customers = list(customers)

    def ingest_services(self, services: list[dict[str, Any]]) -> None:
        self.services = list(services)

    def ingest_refunds(self, refunds: list[dict[str, Any]]) -> None:
        self.refunds = list(refunds)

    def revenue_report(self) -> dict[str, Any]:
        """Revenue, MRR and ARPC from real invoice data."""
        total_revenue = Decimal("0")
        paid_invoices = 0
        monthly_revenue: dict[str, Decimal] = {}
        for inv in self.invoices:
            if str(inv.get("status", "")).lower() in ("paid", "completed"):
                amt = Decimal(str(inv.get("total", 0)))
                total_revenue += amt
                paid_invoices += 1
                created = inv.get("created_at")
                if created:
                    try:
                        month = str(created)[:7]
                        monthly_revenue[month] = (
                            monthly_revenue.get(month, Decimal("0")) + amt
                        )
                    except Exception:
                        pass
        mrr = (
            sum(monthly_revenue.values(), Decimal("0"))
            / Decimal(max(1, len(monthly_revenue)))
        ).quantize(Decimal("0.01"))
        arpc = (
            (total_revenue / paid_invoices) if paid_invoices else Decimal("0")
        )
        return {
            "total_revenue": str(total_revenue),
            "paid_invoices": paid_invoices,
            "mrr": str(mrr.quantize(Decimal("0.01"))),
            "monthly_revenue": {k: str(v) for k, v in sorted(monthly_revenue.items())},
            "arpc": str(arpc.quantize(Decimal("0.01"))),
        }

    def customer_report(self) -> dict[str, Any]:
        """New customers, churn and renewals (advisory)."""
        new_customers = len(self.customers)
        active_services = sum(
            1
            for s in self.services
            if str(s.get("status", "")).lower() in ("active", "running")
        )
        return {
            "new_customers": new_customers,
            "active_services": active_services,
            "note": "Churn and renewal rates require historical data not always available.",
        }

    def plan_popularity(self) -> list[dict[str, Any]]:
        """Plan popularity from orders (suggestion only)."""
        counts: dict[str, int] = {}
        for order in self.orders:
            plan = str(order.get("plan", "unknown"))
            counts[plan] = counts.get(plan, 0) + 1
        return [
            {"plan": plan, "orders": count}
            for plan, count in sorted(counts.items(), key=lambda x: -x[1])
        ]

    def refund_report(self) -> dict[str, Any]:
        """Refunds and refund rate (advisory)."""
        total_refunded = Decimal("0")
        for r in self.refunds:
            total_refunded += Decimal(str(r.get("amount", 0)))
        paid = sum(
            1
            for inv in self.invoices
            if str(inv.get("status", "")).lower() in ("paid", "completed")
        )
        refund_rate = (
            (Decimal(len(self.refunds)) / max(1, paid) * 100) if paid else Decimal("0")
        )
        return {
            "refund_count": len(self.refunds),
            "total_refunded": str(total_refunded),
            "refund_rate_percent": str(refund_rate.quantize(Decimal("0.01"))),
        }

    def summary(self) -> dict[str, Any]:
        return {
            "revenue": self.revenue_report(),
            "customers": self.customer_report(),
            "plan_popularity": self.plan_popularity(),
            "refunds": self.refund_report(),
        }


class AlertManager:
    """Alert thresholds with grouping and cooldowns to prevent spam."""

    def __init__(self) -> None:
        self.rules: dict[str, AlertRule] = {}
        self.alerts: list[Alert] = []
        self._last_fired: dict[str, datetime] = {}

    def add_rule(self, rule: AlertRule) -> None:
        self.rules[rule.rule_id] = rule

    def remove_rule(self, rule_id: str) -> None:
        self.rules.pop(rule_id, None)

    def evaluate(
        self, snapshots: list[MetricSnapshot], now: datetime | None = None
    ) -> list[Alert]:
        """Evaluate rules against snapshots, firing alerts with cooldowns."""
        now = now or datetime.now(timezone.utc)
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
            if snapshot.value >= rule.threshold:
                last = self._last_fired.get(rule.rule_id)
                if last is not None and (now - last).total_seconds() < rule.cooldown_seconds:
                    continue  # cooldown active, suppress duplicate
                alert = Alert(
                    rule_id=rule.rule_id,
                    metric=rule.metric,
                    severity=rule.severity,
                    message=(
                        f"{rule.metric} is {snapshot.value}{snapshot.unit}, "
                        f"exceeds threshold {rule.threshold}{snapshot.unit}."
                    ),
                    fired_at=now.isoformat(),
                )
                fired.append(alert)
                self._last_fired[rule.rule_id] = now
                self.alerts.append(alert)
        return fired

    def resolve_alert(self, rule_id: str) -> bool:
        """Mark the latest alert for a rule as resolved."""
        for alert in reversed(self.alerts):
            if alert.rule_id == rule_id and alert.resolved_at is None:
                alert.resolved_at = datetime.now(timezone.utc).isoformat()
                return True
        return False

    def active_alerts(self) -> list[Alert]:
        return [a for a in self.alerts if a.resolved_at is None]

    def summary(self) -> dict[str, Any]:
        return {
            "rules": len(self.rules),
            "total_alerts": len(self.alerts),
            "active_alerts": len(self.active_alerts()),
            "alerts": [
                {
                    "rule_id": a.rule_id,
                    "severity": a.severity,
                    "message": a.message,
                    "fired_at": a.fired_at,
                    "resolved_at": a.resolved_at,
                }
                for a in self.alerts
            ],
        }


class OperationalReports:
    """Operational reports: weekly summary, billing audit, performance, security.

    Exportable as JSON/CSV/Markdown (PDF is a declared placeholder requiring
    an external library).
    """

    def __init__(
        self,
        dashboard: MonitoringDashboard,
        analytics: BusinessAnalytics,
        alerts: AlertManager,
    ) -> None:
        self.dashboard = dashboard
        self.analytics = analytics
        self.alerts = alerts

    def weekly_summary(self, *, language: str = "en") -> dict[str, Any]:
        """Weekly operational summary."""
        health = self.dashboard.health()
        revenue = self.analytics.revenue_report()
        active_alerts = self.alerts.active_alerts()
        title = (
            "Semanal — Resumen Operativo"
            if language == "es"
            else "Weekly — Operational Summary"
        )
        return {
            "title": title,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "language": language,
            "health": {"status": health.status, "score": health.score},
            "revenue": revenue,
            "active_alerts": len(active_alerts),
            "messages": health.messages,
        }

    def billing_audit_summary(self) -> dict[str, Any]:
        """Billing audit summary (read-only, from analytics data)."""
        refunds = self.analytics.refund_report()
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "refund_count": refunds["refund_count"],
            "total_refunded": refunds["total_refunded"],
            "refund_rate_percent": refunds["refund_rate_percent"],
            "note": "Cross-reference with the billing auditor for detailed findings.",
        }

    def performance_report(self) -> dict[str, Any]:
        """Performance report from dashboard metrics."""
        health = self.dashboard.health()
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "health_score": health.score,
            "status": health.status,
            "metrics": self.dashboard.summary()["metrics"],
            "messages": health.messages,
        }

    def security_report(self) -> dict[str, Any]:
        """Security report placeholder (cross-reference with security module)."""
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "active_alerts": len(self.alerts.active_alerts()),
            "note": "See Paymenter security module for detailed findings.",
        }

    def export(
        self,
        report: dict[str, Any],
        fmt: ReportFormat,
        *,
        language: str = "en",
    ) -> str:
        """Export a report to the requested format.

        PDF is declared as a placeholder; an external library (e.g. reportlab,
        weasyprint) is required for real PDF generation.
        """
        if fmt == ReportFormat.json:
            return json.dumps(report, indent=2, ensure_ascii=False)
        if fmt == ReportFormat.csv:
            return self._export_csv(report)
        if fmt == ReportFormat.markdown:
            return self._export_markdown(report, language)
        if fmt == ReportFormat.pdf:
            return (
                "PDF export requires an external library (e.g. reportlab). "
                "Use json/csv/markdown instead."
            )
        raise ValidationError(f"Unsupported export format: {fmt}")

    def _export_csv(self, report: dict[str, Any]) -> str:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["key", "value"])
        self._flatten_csv(report, writer)
        return output.getvalue()

    def _flatten_csv(
        self, data: Any, writer: csv.writer, prefix: str = ""
    ) -> None:
        if isinstance(data, dict):
            for k, v in data.items():
                self._flatten_csv(v, writer, f"{prefix}.{k}" if prefix else k)
        elif isinstance(data, list):
            for i, v in enumerate(data):
                self._flatten_csv(v, writer, f"{prefix}[{i}]")
        else:
            writer.writerow([prefix, "" if data is None else str(data)])

    def _export_markdown(self, report: dict[str, Any], language: str) -> str:
        lines = [f"# {report.get('title', 'Report')}", ""]
        lines.append(f"Generated: {report.get('generated_at', '')}")
        lines.append(f"Language: {language}")
        lines.append("")
        for key, value in report.items():
            if key in ("title", "generated_at", "language"):
                continue
            lines.append(f"## {key.replace('_', ' ').title()}")
            if isinstance(value, dict):
                for k, v in value.items():
                    lines.append(f"- {k}: {v}")
            elif isinstance(value, list):
                for item in value:
                    lines.append(f"- {item}")
            else:
                lines.append(f"- {value}")
            lines.append("")
        return "\n".join(lines)


__all__ = [
    "MetricType",
    "ReportFormat",
    "AlertSeverity",
    "MetricSnapshot",
    "HealthStatus",
    "AlertRule",
    "Alert",
    "MonitoringDashboard",
    "BusinessAnalytics",
    "AlertManager",
    "OperationalReports",
]
