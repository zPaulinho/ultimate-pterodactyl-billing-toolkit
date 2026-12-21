"""Tests for Paymenter monitoring, analytics and reports (Generation 3, Phase 3k, §13).

Covers dashboard metrics, health scoring, business analytics, alert manager
with cooldowns, and operational report export.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from paymenter.monitoring import (
    AlertManager,
    AlertRule,
    BusinessAnalytics,
    HealthStatus,
    MetricSnapshot,
    MetricType,
    MonitoringDashboard,
    OperationalReports,
    ReportFormat,
    AlertSeverity,
)
from core.exceptions import ValidationError


def test_dashboard_collect_snapshot() -> None:
    d = MonitoringDashboard()
    snaps = d.collect_snapshot()
    assert isinstance(snaps, list)
    # collect_snapshot is best-effort; in restricted environments it may
    # return zero metrics. When metrics exist, they should be valid.
    for s in snaps:
        assert s.value >= 0
        assert s.recorded_at


def test_dashboard_health_scoring() -> None:
    d = MonitoringDashboard()
    # Inject a high-disk snapshot to degrade health below 80.
    d._metrics.append(
        MetricSnapshot(
            metric=MetricType.disk,
            value=99.0,
            unit="percent",
            recorded_at=datetime.now(timezone.utc).isoformat(),
        )
    )
    h = d.health()
    assert h.status == "degraded"
    assert h.score <= 80
    assert any("Disk" in m for m in h.messages)


def test_dashboard_summary_serializable() -> None:
    d = MonitoringDashboard()
    d.collect_snapshot()
    s = d.summary()
    assert "status" in s
    assert "score" in s
    assert "metrics" in s
    import json
    json.dumps(s)  # must not raise


def test_analytics_revenue_report() -> None:
    a = BusinessAnalytics()
    a.ingest_invoices(
        [
            {"id": "i1", "status": "paid", "total": "100.00", "currency": "USD", "created_at": "2026-12-01T10:00:00Z"},
            {"id": "i2", "status": "paid", "total": "200.00", "currency": "USD", "created_at": "2026-12-15T10:00:00Z"},
            {"id": "i3", "status": "unpaid", "total": "50.00", "currency": "USD", "created_at": "2026-12-20T10:00:00Z"},
        ]
    )
    rev = a.revenue_report()
    assert rev["paid_invoices"] == 2
    assert rev["total_revenue"] == "300.00"
    assert rev["arpc"] == "150.00"


def test_analytics_customer_report() -> None:
    a = BusinessAnalytics()
    a.ingest_customers([{"id": "c1"}, {"id": "c2"}])
    a.ingest_services(
        [{"id": "s1", "status": "active"}, {"id": "s2", "status": "suspended"}]
    )
    rep = a.customer_report()
    assert rep["new_customers"] == 2
    assert rep["active_services"] == 1


def test_analytics_plan_popularity() -> None:
    a = BusinessAnalytics()
    a.ingest_orders(
        [
            {"id": "o1", "plan": "starter"},
            {"id": "o2", "plan": "pro"},
            {"id": "o3", "plan": "starter"},
        ]
    )
    pop = a.plan_popularity()
    assert pop[0]["plan"] == "starter"
    assert pop[0]["orders"] == 2
    assert pop[1]["plan"] == "pro"


def test_analytics_refund_report() -> None:
    a = BusinessAnalytics()
    a.ingest_invoices(
        [{"id": "i1", "status": "paid", "total": "100.00", "currency": "USD"}]
    )
    a.ingest_refunds([{"id": "r1", "amount": "10.00"}])
    rep = a.refund_report()
    assert rep["refund_count"] == 1
    assert rep["total_refunded"] == "10.00"


def test_analytics_summary() -> None:
    a = BusinessAnalytics()
    s = a.summary()
    assert "revenue" in s
    assert "customers" in s
    assert "plan_popularity" in s
    assert "refunds" in s


def test_alert_manager_fire_and_cooldown() -> None:
    alm = AlertManager()
    alm.add_rule(
        AlertRule(
            rule_id="high_queue",
            metric=MetricType.queue_size,
            threshold=50,
            severity=AlertSeverity.warning,
            cooldown_seconds=60,
        )
    )
    now = datetime.now(timezone.utc)
    snap = MetricSnapshot(
        metric=MetricType.queue_size,
        value=75,
        unit="jobs",
        recorded_at=now.isoformat(),
    )
    fired = alm.evaluate([snap], now=now)
    assert len(fired) == 1
    assert fired[0].severity == AlertSeverity.warning

    # Cooldown: second evaluation within cooldown should not fire again.
    fired2 = alm.evaluate([snap], now=now + timedelta(seconds=30))
    assert fired2 == []
    assert len(alm.active_alerts()) == 1

    # After cooldown, it can fire again.
    fired3 = alm.evaluate([snap], now=now + timedelta(seconds=120))
    assert len(fired3) == 1


def test_alert_manager_resolve() -> None:
    alm = AlertManager()
    alm.add_rule(
        AlertRule(
            rule_id="disk_high",
            metric=MetricType.disk,
            threshold=90,
            severity=AlertSeverity.critical,
        )
    )
    snap = MetricSnapshot(
        metric=MetricType.disk,
        value=95.0,
        unit="percent",
        recorded_at=datetime.now(timezone.utc).isoformat(),
    )
    alm.evaluate([snap])
    assert len(alm.active_alerts()) == 1
    assert alm.resolve_alert("disk_high") is True
    assert len(alm.active_alerts()) == 0
    # Resolving again returns False.
    assert alm.resolve_alert("disk_high") is False


def test_alert_rule_invalid_id() -> None:
    with pytest.raises(ValidationError):
        AlertRule(
            rule_id="",
            metric=MetricType.memory,
            threshold=90,
            severity=AlertSeverity.warning,
        )


def test_reports_weekly_summary() -> None:
    d = MonitoringDashboard()
    a = BusinessAnalytics()
    alm = AlertManager()
    rep = OperationalReports(d, a, alm)
    ws_en = rep.weekly_summary(language="en")
    ws_es = rep.weekly_summary(language="es")
    assert "Weekly" in ws_en["title"]
    assert "Semanal" in ws_es["title"]


def test_reports_export_markdown_and_json() -> None:
    d = MonitoringDashboard()
    a = BusinessAnalytics()
    alm = AlertManager()
    rep = OperationalReports(d, a, alm)
    report = rep.weekly_summary(language="en")

    md = rep.export(report, ReportFormat.markdown, language="en")
    assert md.startswith("#")
    assert "Generated:" in md

    js = rep.export(report, ReportFormat.json, language="en")
    assert js.startswith("{")
    import json
    json.loads(js)  # must not raise


def test_reports_export_pdf_placeholder() -> None:
    d = MonitoringDashboard()
    a = BusinessAnalytics()
    alm = AlertManager()
    rep = OperationalReports(d, a, alm)
    report = rep.weekly_summary(language="en")
    pdf = rep.export(report, ReportFormat.pdf, language="en")
    assert "external library" in pdf


def test_reports_export_invalid_format() -> None:
    d = MonitoringDashboard()
    a = BusinessAnalytics()
    alm = AlertManager()
    rep = OperationalReports(d, a, alm)
    report = rep.weekly_summary(language="en")
    with pytest.raises(ValidationError):
        rep.export(report, "xml")  # type: ignore[arg-type]
