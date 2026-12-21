"""Tests for Paymenter gateways and billing audit (Generation 3, Phase 3e-3g, §10).

Covers gateway listing/classification, installation marking, validation,
sandbox/webhook checks, and the read-only billing auditor.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from paymenter.gateways import (
    AuditSeverity,
    BillingAuditor,
    BillingAuditReport,
    BillingAuditFinding,
    BUILTIN_GATEWAYS,
    COMMUNITY_GATEWAYS,
    GatewayClassification,
    GatewayInfo,
    GatewayManager,
    GatewayStatus,
    GatewayValidationResult,
)
from core.exceptions import ValidationError


def test_builtin_and_community_gateways_classified() -> None:
    assert "stripe" in BUILTIN_GATEWAYS
    assert "paypal" in BUILTIN_GATEWAYS
    assert "mollie" in BUILTIN_GATEWAYS
    assert BUILTIN_GATEWAYS["stripe"].classification == GatewayClassification.official
    assert BUILTIN_GATEWAYS["stripe"].supports_subscriptions is True
    assert BUILTIN_GATEWAYS["stripe"].supports_refunds is True

    assert "payfim" in COMMUNITY_GATEWAYS
    assert COMMUNITY_GATEWAYS["payfim"].classification == GatewayClassification.community
    assert COMMUNITY_GATEWAYS["payfim"].supports_subscriptions is False


def test_gateway_info_validation() -> None:
    g = GatewayInfo(
        name="TestGateway",
        extension="TestGateway",
        required_fields=["api_key"],
    )
    assert g.name == "TestGateway"
    assert g.fully_configured is False
    assert g.missing_fields == ["api_key"]

    g2 = GatewayInfo(
        name="TestGateway",
        extension="TestGateway",
        required_fields=["api_key"],
        configured_fields=["api_key"],
    )
    assert g2.fully_configured is True
    assert g2.missing_fields == []

    with pytest.raises(ValidationError):
        GatewayInfo(name="Bad Name!", extension="Bad Name!")


def test_gateway_manager_list_and_mark_installed() -> None:
    mgr = GatewayManager()
    all_gws = mgr.list_gateways()
    assert len(all_gws) == 7  # 3 builtin + 4 community
    assert all(g.status == GatewayStatus.available for g in all_gws)

    installed = mgr.list_gateways(installed_only=True)
    assert installed == []

    g = mgr.mark_installed("stripe", ["secret_key", "publishable_key"])
    assert g.status == GatewayStatus.installed
    assert g.fully_configured is False
    assert g.missing_fields == ["webhook_secret"]

    installed = mgr.list_gateways(installed_only=True)
    assert len(installed) == 1
    assert installed[0].name == "Stripe"

    with pytest.raises(ValidationError):
        mgr.mark_installed("unknown-gateway", [])


def test_gateway_validation_missing_fields() -> None:
    mgr = GatewayManager()
    # stripe not installed / no fields configured -> FAIL
    res = mgr.validate_gateway("stripe")
    assert res.ok is False
    assert res.status == "FAIL"
    assert "webhook_secret" in res.message

    # Install without webhook_secret -> still FAIL
    mgr.mark_installed("stripe", ["secret_key", "publishable_key"])
    res = mgr.validate_gateway("stripe")
    assert res.ok is False

    # Install fully configured -> PASS
    mgr.mark_installed("stripe", ["secret_key", "publishable_key", "webhook_secret"])
    res = mgr.validate_gateway("stripe", sandbox_mode=True, webhook_url="/extensions/stripe/webhook")
    assert res.ok is True
    assert res.status == "PASS"
    assert res.sandbox_tested is True
    assert res.webhook_verified is True

    # Bad webhook pattern -> WARN
    res = mgr.validate_gateway(
        "stripe", sandbox_mode=False, webhook_url="https://evil.com/hook"
    )
    assert res.ok is False
    assert res.status == "WARN"
    assert res.webhook_verified is False

    # Unknown gateway -> FAIL
    res = mgr.validate_gateway("nonexistent")
    assert res.ok is False
    assert res.status == "FAIL"


def test_gateway_validation_community_gateway() -> None:
    mgr = GatewayManager()
    # Community gateway with no fields -> FAIL
    res = mgr.validate_gateway("payfim")
    assert res.ok is False
    assert res.status == "FAIL"
    # Classification remains community (not falsely promoted to official)
    assert mgr._gateways["payfim"].classification == GatewayClassification.community


def test_billing_auditor_unpaid_and_overdue_invoices() -> None:
    now = datetime.now(timezone.utc)
    past = (now - timedelta(days=2)).isoformat()
    future = (now + timedelta(days=10)).isoformat()

    auditor = BillingAuditor()
    auditor.ingest_invoices(
        [
            {"id": "inv_1", "status": "unpaid", "due_at": future, "total": "10.00", "currency": "USD"},
            {"id": "inv_2", "status": "overdue", "due_at": past, "total": "50.00", "currency": "USD"},
            {"id": "inv_3", "status": "paid", "due_at": past, "total": "5.00", "currency": "USD"},
        ]
    )
    report = auditor.audit()
    assert report.critical_count >= 1  # inv_2 overdue
    assert report.warning_count >= 1  # inv_1 unpaid not yet overdue
    overdue = [f for f in report.findings if f.check == "unpaid_or_overdue_invoice" and f.severity == AuditSeverity.critical]
    assert len(overdue) == 1
    assert overdue[0].resource == "inv_2"


def test_billing_auditor_failed_webhooks() -> None:
    auditor = BillingAuditor()
    auditor.ingest_webhook_events(
        [
            {"id": "wh_1", "gateway": "stripe", "status": "failed", "error": "timeout"},
            {"id": "wh_2", "gateway": "paypal", "status": "delivered", "error": ""},
        ]
    )
    report = auditor.audit()
    failed = [f for f in report.findings if f.check == "failed_webhook"]
    assert len(failed) == 1
    assert failed[0].resource == "wh_1"
    assert failed[0].severity == AuditSeverity.warning


def test_billing_auditor_stuck_orders() -> None:
    old = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    auditor = BillingAuditor()
    auditor.ingest_orders(
        [
            {"id": "ord_1", "status": "pending", "created_at": old},
            {"id": "ord_2", "status": "pending", "created_at": recent},
            {"id": "ord_3", "status": "paid", "created_at": old},
        ]
    )
    report = auditor.audit()
    stuck = [f for f in report.findings if f.check == "stuck_order"]
    assert len(stuck) == 1
    assert stuck[0].resource == "ord_1"


def test_billing_auditor_orphaned_service() -> None:
    auditor = BillingAuditor()
    auditor.ingest_orders(
        [{"id": "ord_1", "status": "paid"}]
    )
    auditor.ingest_services([])  # no service for ord_1
    report = auditor.audit()
    orphaned = [f for f in report.findings if f.check == "orphaned_service"]
    assert len(orphaned) == 1
    assert orphaned[0].resource == "ord_1"


def test_billing_auditor_suspended_without_overdue() -> None:
    now = datetime.now(timezone.utc)
    past_due = (now - timedelta(days=2)).isoformat()
    auditor = BillingAuditor()
    auditor.ingest_services(
        [{"id": "svc_1", "status": "suspended"}]
    )
    # No invoices at all -> suspended without overdue
    report = auditor.audit()
    finding = [f for f in report.findings if f.check == "suspended_without_overdue_invoice"]
    assert len(finding) == 1

    # With an overdue invoice for svc_1 -> should NOT be flagged
    auditor2 = BillingAuditor()
    auditor2.ingest_services([{"id": "svc_1", "status": "suspended"}])
    auditor2.ingest_invoices(
        [{"id": "inv_1", "service_id": "svc_1", "status": "overdue", "due_at": past_due}]
    )
    report2 = auditor2.audit()
    finding2 = [f for f in report2.findings if f.check == "suspended_without_overdue_invoice"]
    assert finding2 == []


def test_billing_auditor_active_without_paid_invoice() -> None:
    auditor = BillingAuditor()
    auditor.ingest_orders(
        [{"id": "ord_1", "status": "pending"}]
    )
    auditor.ingest_services(
        [{"id": "svc_1", "status": "active", "order_id": "ord_1"}]
    )
    report = auditor.audit()
    crit = [f for f in report.findings if f.check == "active_service_without_paid_invoice"]
    assert len(crit) == 1
    assert crit[0].severity == AuditSeverity.critical


def test_billing_auditor_rounding_anomaly() -> None:
    auditor = BillingAuditor()
    auditor.ingest_invoices(
        [
            {"id": "inv_1", "subtotal": "10.00", "tax": "1.00", "total": "11.00", "currency": "USD"},
            {"id": "inv_2", "subtotal": "10.00", "tax": "1.00", "total": "15.00", "currency": "USD"},
        ]
    )
    report = auditor.audit()
    anomaly = [f for f in report.findings if f.check == "rounding_or_tax_anomaly"]
    assert len(anomaly) == 1
    assert anomaly[0].resource == "inv_2"
    assert anomaly[0].severity == AuditSeverity.warning


def test_billing_auditor_refund_volume() -> None:
    auditor = BillingAuditor()
    auditor.ingest_refunds(
        [{"id": f"r{i}", "amount": "5.00"} for i in range(5)]
    )
    report = auditor.audit()
    vol = [f for f in report.findings if f.check == "refund_volume"]
    assert len(vol) == 1
    assert vol[0].severity == AuditSeverity.info


def test_billing_auditor_repeated_failed_payments() -> None:
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(hours=1)).isoformat()
    auditor = BillingAuditor()
    auditor.ingest_failed_payments(
        [
            {"customer_id": "cust_1", "created_at": recent},
            {"customer_id": "cust_1", "created_at": recent},
            {"customer_id": "cust_1", "created_at": recent},
            {"customer_id": "cust_2", "created_at": recent},
        ]
    )
    report = auditor.audit()
    repeats = [f for f in report.findings if f.check == "repeated_failed_payments"]
    assert len(repeats) == 1
    assert repeats[0].resource == "cust_1"


def test_billing_auditor_order_burst() -> None:
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(minutes=30)).isoformat()
    auditor = BillingAuditor()
    auditor.ingest_orders(
        [{"id": f"ord_{i}", "status": "pending", "created_at": recent} for i in range(25)]
    )
    report = auditor.audit()
    bursts = [f for f in report.findings if f.check == "order_burst"]
    assert len(bursts) == 1
    assert bursts[0].severity == AuditSeverity.info


def test_billing_audit_report_properties() -> None:
    auditor = BillingAuditor()
    report = auditor.audit()
    assert isinstance(report.generated_at, str)
    assert report.critical_count == 0
    assert report.warning_count == 0
    assert report.info_count == 0
    assert isinstance(report.findings, list)

    # JSON-serializable-ish (finding dataclasses)
    first = report.findings[0] if report.findings else None
    # Just verify dataclass shape
    assert report is not None


def test_billing_auditor_is_read_only() -> None:
    """The auditor must not mutate the ingested data."""
    auditor = BillingAuditor()
    invoices = [{"id": "inv_1", "status": "unpaid", "total": "10.00", "currency": "USD"}]
    auditor.ingest_invoices(invoices)
    before = len(invoices)
    auditor.audit()
    assert len(invoices) == before  # no mutation
    assert invoices[0]["status"] == "unpaid"  # no modification
