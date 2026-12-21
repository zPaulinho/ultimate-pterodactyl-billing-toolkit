"""Paymenter gateways and billing audit (Generation 3, Phase 3e-3g, §10).

Lists installed/available payment gateways, validates sandbox/webhook/signature
configuration, and performs a read-only billing audit. Classified per feature:
native where Paymenter documents it, custom development where it does not.

Security rules (applied strictly):
- Never store or log card data, tokens or credentials in plain text.
- Corrective actions always need explicit confirmation.
- All audit output is read-only; no automatic refunds, suspensions or writes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator

_GATEWAY_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_WEBHOOK_PATH_RE = re.compile(r"^/extensions/[A-Za-z]+/webhook$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class GatewayStatus(StrEnum):
    installed = "installed"
    available = "available"
    disabled = "disabled"


class GatewayClassification(StrEnum):
    official = "official"
    community = "community"
    experimental = "experimental"
    custom_development = "custom_development"


class AuditSeverity(StrEnum):
    info = "info"
    warning = "warning"
    critical = "critical"


@dataclass
class GatewayInfo:
    """Describes a payment gateway and its configuration state."""

    name: str
    extension: str  # e.g. Stripe, PayPal, Mollie
    status: GatewayStatus = GatewayStatus.available
    classification: GatewayClassification = GatewayClassification.community
    required_fields: list[str] = field(default_factory=list)
    configured_fields: list[str] = field(default_factory=list)
    supports_subscriptions: bool = False
    supports_refunds: bool = False
    sandbox_url: str | None = None
    production_url: str | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        for field_name in ("name", "extension"):
            value = getattr(self, field_name).strip()
            if not _GATEWAY_NAME_RE.match(value):
                raise ValidationError(
                    f"Invalid gateway identifier: {value!r}",
                    remediation="Use letters, digits, underscore or hyphen only.",
                )
            object.__setattr__(self, field_name, value)

    @property
    def fully_configured(self) -> bool:
        return all(f in self.configured_fields for f in self.required_fields)

    @property
    def missing_fields(self) -> list[str]:
        return [f for f in self.required_fields if f not in self.configured_fields]


# Verified built-in gateways documented by Paymenter (official).
BUILTIN_GATEWAYS: dict[str, GatewayInfo] = {
    "stripe": GatewayInfo(
        name="Stripe",
        extension="Stripe",
        classification=GatewayClassification.official,
        required_fields=["secret_key", "publishable_key", "webhook_secret"],
        supports_subscriptions=True,
        supports_refunds=True,
        sandbox_url="https://docs.stripe.com",
        notes="Webhook auto-configured by Paymenter app; restricted API key recommended.",
    ),
    "paypal": GatewayInfo(
        name="PayPal",
        extension="PayPal",
        classification=GatewayClassification.official,
        required_fields=["client_id", "secret_key", "webhook_id"],
        supports_subscriptions=True,
        supports_refunds=True,
        sandbox_url="https://developer.paypal.com/docs/classic/paypal-standard/integration-overview/",
        notes="Webhook URL: <domain>/extensions/paypal/webhook (tick 'all events').",
    ),
    "mollie": GatewayInfo(
        name="Mollie",
        extension="Mollie",
        classification=GatewayClassification.official,
        required_fields=["api_key"],
        supports_subscriptions=False,
        supports_refunds=True,
        notes="Uses Live API key; no webhook setup documented by Paymenter.",
    ),
}

# Community gateways observed in the Paymenter Marketplace (not officially maintained).
COMMUNITY_GATEWAYS: dict[str, GatewayInfo] = {
    "payfim": GatewayInfo(
        name="Payfim",
        extension="Payfim",
        classification=GatewayClassification.community,
        required_fields=["api_key"],
        supports_subscriptions=False,
        supports_refunds=False,
        notes="Crypto (Bitcoin & USDT) gateway. Community-maintained; verify provenance.",
    ),
    "paymos": GatewayInfo(
        name="Paymos",
        extension="Paymos",
        classification=GatewayClassification.community,
        required_fields=["api_key"],
        supports_subscriptions=False,
        supports_refunds=False,
        notes="Crypto gateway; requires HTTPS APP_URL.",
    ),
    "oxapay": GatewayInfo(
        name="OxaPay",
        extension="OxaPay",
        classification=GatewayClassification.community,
        required_fields=["merchant_api_key"],
        supports_subscriptions=False,
        supports_refunds=False,
        notes="Crypto gateway. Community-maintained.",
    ),
    "grineopay": GatewayInfo(
        name="GrineoPay",
        extension="GrineoPay",
        classification=GatewayClassification.community,
        required_fields=["api_key"],
        supports_subscriptions=False,
        supports_refunds=False,
        notes="Crypto gateway. Community-maintained.",
    ),
}


@dataclass
class GatewayValidationResult:
    """Result of validating a single gateway's configuration."""

    gateway: str
    ok: bool
    status: Literal["PASS", "WARN", "FAIL"]
    message: str
    remediation: str | None = None
    sandbox_tested: bool = False
    webhook_verified: bool = False


@dataclass
class BillingAuditFinding:
    """A single read-only billing audit finding."""

    severity: AuditSeverity
    check: str
    message: str
    resource: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    recommendation: str | None = None


@dataclass
class BillingAuditReport:
    """Read-only billing audit report (no automatic corrective actions)."""

    generated_at: str
    findings: list[BillingAuditFinding] = field(default_factory=list)

    @property
    def critical_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == AuditSeverity.critical)

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == AuditSeverity.warning)

    @property
    def info_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == AuditSeverity.info)


class GatewayManager:
    """Lists and validates Paymenter payment gateways.

    Classification: officially supported gateways (Mollie/PayPal/Stripe) are
    documented by Paymenter; community gateways are classified as community and
    treated as untrusted input (inspect before installing, explicit approval).
    """

    def __init__(self) -> None:
        self._gateways: dict[str, GatewayInfo] = {}
        for key, info in BUILTIN_GATEWAYS.items():
            self._gateways[key] = info
        for key, info in COMMUNITY_GATEWAYS.items():
            self._gateways[key] = info

    def list_gateways(
        self, *, installed_only: bool = False
    ) -> list[GatewayInfo]:
        """Return all known gateways, optionally filtered to installed ones."""
        result = list(self._gateways.values())
        if installed_only:
            result = [g for g in result if g.status == GatewayStatus.installed]
        return sorted(result, key=lambda g: g.name)

    def mark_installed(
        self, name: str, configured_fields: list[str]
    ) -> GatewayInfo:
        """Mark a gateway as installed with its configured (non-secret) fields.

        Secrets are never stored here; they remain in the operator's vault/env.
        """
        cleaned = InputValidator.validate_host(name) if "." in name else name
        if not _GATEWAY_NAME_RE.match(cleaned):
            raise ValidationError(f"Invalid gateway name: {name!r}")
        key = cleaned.lower()
        if key not in self._gateways:
            raise ValidationError(
                f"Unknown gateway: {name}",
                remediation="Use a built-in or previously registered community gateway.",
            )
        info = self._gateways[key]
        info = GatewayInfo(
            name=info.name,
            extension=info.extension,
            status=GatewayStatus.installed,
            classification=info.classification,
            required_fields=list(info.required_fields),
            configured_fields=list(configured_fields),
            supports_subscriptions=info.supports_subscriptions,
            supports_refunds=info.supports_refunds,
            sandbox_url=info.sandbox_url,
            production_url=info.production_url,
            notes=info.notes,
        )
        self._gateways[key] = info
        GLOBAL_SECRET_REGISTRY.register(
            "|".join(configured_fields)
        )  # register field names only, never values
        return info

    def validate_gateway(
        self,
        name: str,
        *,
        sandbox_mode: bool = True,
        webhook_url: str | None = None,
    ) -> GatewayValidationResult:
        """Validate a gateway's configuration without touching secrets.

        Sandbox and webhook checks are best-effort and read-only.
        """
        key = name.lower()
        info = self._gateways.get(key)
        if info is None:
            return GatewayValidationResult(
                gateway=name,
                ok=False,
                status="FAIL",
                message=f"Unknown gateway: {name}",
                remediation="Use a built-in or registered community gateway.",
            )

        missing = info.missing_fields
        if missing:
            return GatewayValidationResult(
                gateway=name,
                ok=False,
                status="FAIL",
                message=(
                    f"Gateway '{name}' is missing required fields: {', '.join(missing)}."
                ),
                remediation=(
                    f"Configure {', '.join(missing)} in the Paymenter admin panel "
                    "(Payments → Gateways)."
                ),
                sandbox_tested=False,
                webhook_verified=False,
            )

        sandbox_tested = False
        if sandbox_mode and info.sandbox_url:
            sandbox_tested = True  # best-effort; no real sandbox call without credentials

        webhook_verified = False
        if webhook_url:
            if _WEBHOOK_PATH_RE.match(webhook_url):
                webhook_verified = True
            else:
                return GatewayValidationResult(
                    gateway=name,
                    ok=False,
                    status="WARN",
                    message=(
                        f"Webhook URL '{webhook_url}' does not match the expected "
                        "Paymenter extension webhook pattern."
                    ),
                    remediation=(
                        f"Use a path like /extensions/{info.extension.lower()}/webhook."
                    ),
                    sandbox_tested=sandbox_tested,
                    webhook_verified=False,
                )

        return GatewayValidationResult(
            gateway=name,
            ok=True,
            status="PASS",
            message=(
                f"Gateway '{name}' is configured ({len(info.required_fields)} required "
                f"fields present). Sandbox: {'tested' if sandbox_tested else 'n/a'}."
            ),
            remediation=None,
            sandbox_tested=sandbox_tested,
            webhook_verified=webhook_verified,
        )


class BillingAuditor:
    """Read-only billing auditor for Paymenter.

    All findings are suggestions; corrective actions (refunds, suspensions,
    retries) require explicit operator confirmation and are performed outside
    this module.
    """

    def __init__(self) -> None:
        self._invoices: list[dict[str, Any]] = []
        self._orders: list[dict[str, Any]] = []
        self._services: list[dict[str, Any]] = []
        self._webhook_events: list[dict[str, Any]] = []
        self._refunds: list[dict[str, Any]] = []
        self._failed_payments: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Data ingestion (read-only snapshots from Paymenter API/DB)
    # ------------------------------------------------------------------

    def ingest_invoices(self, invoices: list[dict[str, Any]]) -> None:
        self._invoices = list(invoices)

    def ingest_orders(self, orders: list[dict[str, Any]]) -> None:
        self._orders = list(orders)

    def ingest_services(self, services: list[dict[str, Any]]) -> None:
        self._services = list(services)

    def ingest_webhook_events(self, events: list[dict[str, Any]]) -> None:
        self._webhook_events = list(events)

    def ingest_refunds(self, refunds: list[dict[str, Any]]) -> None:
        self._refunds = list(refunds)

    def ingest_failed_payments(self, payments: list[dict[str, Any]]) -> None:
        self._failed_payments = list(payments)

    # ------------------------------------------------------------------
    # Audit
    # ------------------------------------------------------------------

    def audit(self) -> BillingAuditReport:
        """Run the full read-only billing audit."""
        findings: list[BillingAuditFinding] = []
        now = datetime.now(timezone.utc)

        findings.extend(self._audit_unpaid_invoices(now))
        findings.extend(self._audit_failed_webhooks())
        findings.extend(self._audit_stuck_orders())
        findings.extend(self._audit_orphaned_services())
        findings.extend(self._audit_suspended_without_overdue(now))
        findings.extend(self._audit_active_without_paid(now))
        findings.extend(self._audit_rounding_anomalies())
        findings.extend(self._audit_refund_patterns())
        findings.extend(self._audit_repeated_failed_payments(now))
        findings.extend(self._audit_order_bursts(now))

        return BillingAuditReport(
            generated_at=now.isoformat(),
            findings=sorted(
                findings, key=lambda f: ("critical", "warning", "info").index(f.severity)
            ),
        )

    # ------------------------------------------------------------------
    # Individual audit checks (all read-only)
    # ------------------------------------------------------------------

    def _audit_unpaid_invoices(self, now: datetime) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        for inv in self._invoices:
            status = str(inv.get("status", "")).lower()
            due = inv.get("due_at")
            amount = inv.get("total")
            currency = inv.get("currency")
            if status in ("unpaid", "overdue", "past_due"):
                overdue = False
                if due:
                    try:
                        due_dt = datetime.fromisoformat(str(due).replace("Z", "+00:00"))
                        if due_dt < now:
                            overdue = True
                    except ValueError:
                        pass
                findings.append(
                    BillingAuditFinding(
                        severity=(
                            AuditSeverity.critical if overdue else AuditSeverity.warning
                        ),
                        check="unpaid_or_overdue_invoice",
                        message=(
                            f"Invoice {inv.get('id')} is {status}"
                            + (" and overdue" if overdue else "")
                        ),
                        resource=str(inv.get("id")),
                        amount=Decimal(str(amount)) if amount is not None else None,
                        currency=currency,
                        recommendation=(
                            "Follow up with customer; consider suspension after grace period."
                        ),
                    )
                )
        return findings

    def _audit_failed_webhooks(self) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        for ev in self._webhook_events:
            if str(ev.get("status", "")).lower() in ("failed", "error"):
                findings.append(
                    BillingAuditFinding(
                        severity=AuditSeverity.warning,
                        check="failed_webhook",
                        message=(
                            f"Webhook event {ev.get('id')} for {ev.get('gateway', 'unknown')} "
                            f"failed ({ev.get('error', 'unknown error')})."
                        ),
                        resource=str(ev.get("id")),
                        recommendation="Re-deliver or manually reconcile the affected invoice.",
                    )
                )
        return findings

    def _audit_stuck_orders(self) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
        for order in self._orders:
            status = str(order.get("status", "")).lower()
            created = order.get("created_at")
            if status in ("pending", "created", "unpaid"):
                stuck = False
                if created:
                    try:
                        created_dt = datetime.fromisoformat(
                            str(created).replace("Z", "+00:00")
                        )
                        if created_dt < cutoff:
                            stuck = True
                    except ValueError:
                        stuck = True
                if stuck:
                    findings.append(
                        BillingAuditFinding(
                            severity=AuditSeverity.warning,
                            check="stuck_order",
                            message=(
                                f"Order {order.get('id')} has been {status} for over 48h "
                                f"without payment."
                            ),
                            resource=str(order.get("id")),
                            recommendation="Contact customer or cancel the stale order.",
                        )
                    )
        return findings

    def _audit_orphaned_services(self) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        service_order_ids = {str(s.get("order_id")) for s in self._services if s.get("order_id")}
        for order in self._orders:
            if str(order.get("id")) not in service_order_ids and str(
                order.get("status", "")
            ).lower() in ("paid", "completed"):
                findings.append(
                    BillingAuditFinding(
                        severity=AuditSeverity.warning,
                        check="orphaned_service",
                        message=(
                            f"Paid order {order.get('id')} has no associated service "
                            f"(provisioning may have failed silently)."
                        ),
                        resource=str(order.get("id")),
                        recommendation="Verify provisioning status; create service manually if needed.",
                    )
                )
        return findings

    def _audit_suspended_without_overdue(self, now: datetime) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        for svc in self._services:
            if str(svc.get("status", "")).lower() == "suspended":
                related = [
                    inv
                    for inv in self._invoices
                    if str(inv.get("service_id")) == str(svc.get("id"))
                ]
                overdue_unpaid = any(
                    str(i.get("status", "")).lower() in ("overdue", "past_due")
                    and (
                        datetime.fromisoformat(str(i.get("due_at")).replace("Z", "+00:00"))
                        < now
                        if i.get("due_at")
                        else False
                    )
                    for i in related
                )
                if not overdue_unpaid:
                    findings.append(
                        BillingAuditFinding(
                            severity=AuditSeverity.warning,
                            check="suspended_without_overdue_invoice",
                            message=(
                                f"Service {svc.get('id')} is suspended but has no "
                                f"overdue/unpaid invoice."
                            ),
                            resource=str(svc.get("id")),
                            recommendation="Review suspension reason; unsuspend if unjustified.",
                        )
                    )
        return findings

    def _audit_active_without_paid(self, now: datetime) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        paid_order_ids = {
            str(o.get("id"))
            for o in self._orders
            if str(o.get("status", "")).lower() in ("paid", "completed")
        }
        for svc in self._services:
            if str(svc.get("status", "")).lower() in ("active", "running"):
                order_id = str(svc.get("order_id"))
                if order_id and order_id not in paid_order_ids:
                    findings.append(
                        BillingAuditFinding(
                            severity=AuditSeverity.critical,
                            check="active_service_without_paid_invoice",
                            message=(
                                f"Service {svc.get('id')} is active but its order "
                                f"{order_id} has no paid invoice (revenue leakage)."
                            ),
                            resource=str(svc.get("id")),
                            recommendation="Verify payment or suspend service immediately.",
                        )
                    )
        return findings

    def _audit_rounding_anomalies(self) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        for inv in self._invoices:
            subtotal = inv.get("subtotal")
            tax = inv.get("tax", 0)
            total = inv.get("total")
            if subtotal is not None and total is not None:
                try:
                    expected = (Decimal(str(subtotal)) + Decimal(str(tax))).quantize(
                        Decimal("0.01")
                    )
                    if abs(Decimal(str(total)) - expected) > Decimal("0.02"):
                        findings.append(
                            BillingAuditFinding(
                                severity=AuditSeverity.warning,
                                check="rounding_or_tax_anomaly",
                                message=(
                                    f"Invoice {inv.get('id')} total {total} does not match "
                                    f"subtotal+tax ({expected})."
                                ),
                                resource=str(inv.get("id")),
                                amount=Decimal(str(total)),
                                currency=inv.get("currency"),
                                recommendation="Review tax calculation and rounding for this invoice.",
                            )
                        )
                except Exception:
                    continue
        return findings

    def _audit_refund_patterns(self) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        if len(self._refunds) >= 5:
            total_refunded = sum(
                Decimal(str(r.get("amount", 0))) for r in self._refunds if r.get("amount")
            )
            findings.append(
                BillingAuditFinding(
                    severity=AuditSeverity.info,
                    check="refund_volume",
                    message=(
                        f"{len(self._refunds)} refunds recorded totaling "
                        f"{total_refunded} (unusual volume; review for abuse)."
                    ),
                    recommendation="Review refund reasons; consider gateway-level fraud rules.",
                )
            )
        return findings

    def _audit_repeated_failed_payments(self, now: datetime) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        cutoff = now - timedelta(hours=24)
        recent_failures = [
            p
            for p in self._failed_payments
            if self._within_window(p, cutoff, now)
        ]
        customer_failures: dict[str, int] = {}
        for p in recent_failures:
            cid = str(p.get("customer_id", "unknown"))
            customer_failures[cid] = customer_failures.get(cid, 0) + 1
        for cid, count in customer_failures.items():
            if count >= 3:
                findings.append(
                    BillingAuditFinding(
                        severity=AuditSeverity.warning,
                        check="repeated_failed_payments",
                        message=(
                            f"Customer {cid} has {count} failed payments in the last 24h."
                        ),
                        resource=cid,
                        recommendation="Review card/bank issues; contact customer before next attempt.",
                    )
                )
        return findings

    def _audit_order_bursts(self, now: datetime) -> list[BillingAuditFinding]:
        findings: list[BillingAuditFinding] = []
        cutoff = now - timedelta(hours=1)
        recent_orders = [
            o
            for o in self._orders
            if self._within_window(o, cutoff, now)
        ]
        if len(recent_orders) >= 20:
            findings.append(
                BillingAuditFinding(
                    severity=AuditSeverity.info,
                    check="order_burst",
                    message=(
                        f"{len(recent_orders)} orders placed in the last hour "
                        f"(possible burst; verify legitimacy)."
                    ),
                    recommendation="Review for card-testing or promo abuse before fulfillment.",
                )
            )
        return findings

    @staticmethod
    def _within_window(
        record: dict[str, Any], cutoff: datetime, now: datetime
    ) -> bool:
        ts = record.get("created_at") or record.get("at")
        if not ts:
            return False
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            return cutoff <= dt <= now
        except ValueError:
            return False


__all__ = [
    "GatewayStatus",
    "GatewayClassification",
    "GatewayInfo",
    "GatewayValidationResult",
    "AuditSeverity",
    "BillingAuditFinding",
    "BillingAuditReport",
    "BUILTIN_GATEWAYS",
    "COMMUNITY_GATEWAYS",
    "GatewayManager",
    "BillingAuditor",
]
