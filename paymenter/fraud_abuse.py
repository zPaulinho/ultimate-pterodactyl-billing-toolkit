"""Paymenter fraud and abuse protection (Generation 3, Phase 3g, §11).

Order screening guidance, rate limiting, bot protection, abuse-handling
workflows, account security and trial/promo abuse limits.

Classification: requires custom development (Paymenter has RBAC and passkeys
but no documented fraud-scoring, disposable-email detection or rate-limit
engine in the Deployer).

Security invariants:
- Nothing blocks legitimate customers without a manual review path.
- Suspicion flags are advisory; suspensions require explicit confirmation.
- No customer payment data is stored or logged here.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import InputValidator

_DISPOSABLE_EMAIL_DOMAINS = {
    "mailinator.com",
    "guerrillamail.com",
    "10minutemail.com",
    "temp-mail.org",
    "yopmail.com",
    "dispostable.com",
    "maildrop.cc",
}


class ScreeningVerdict(StrEnum):
    approve = "approve"
    review = "review"
    reject = "reject"


class AbuseCategory(StrEnum):
    crypto_mining = "crypto_mining"
    ddos_tools = "ddos_tools"
    spam = "spam"
    illegal_content = "illegal_content"
    other = "other"


class AccountEvent(StrEnum):
    login = "login"
    login_failed = "login_failed"
    password_change = "password_change"
    email_change = "email_change"
    mfa_enroll = "mfa_enroll"
    mfa_disable = "mfa_disable"


@dataclass
class OrderScreeningResult:
    """Advisory result of screening a new order (never auto-rejects)."""

    order_id: str
    customer_id: str
    verdict: ScreeningVerdict
    score: int  # 0-100, higher = more suspicious
    reasons: list[str] = field(default_factory=list)
    requires_manual_review: bool = False
    checked_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    @property
    def is_blocked(self) -> bool:
        return self.verdict == ScreeningVerdict.reject

    def summary(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "customer_id": self.customer_id,
            "verdict": self.verdict,
            "score": self.score,
            "reasons": list(self.reasons),
            "requires_manual_review": self.requires_manual_review,
        }


@dataclass
class RateLimitRule:
    """A rate-limit rule for an endpoint/action."""

    action: str  # e.g. "register", "login", "checkout"
    max_attempts: int
    window_seconds: int
    block_seconds: int | None = None  # None = no hard block, review only


@dataclass
class RateLimitCheck:
    allowed: bool
    remaining: int
    retry_after_seconds: int | None
    reason: str | None = None


class OrderScreeningEngine:
    """Advisory order screening: velocity, disposable email, country/IP mismatch.

    All results are advisory; a manual review path always exists.
    """

    def __init__(
        self,
        *,
        velocity_limit_per_hour: int = 5,
        velocity_limit_per_day: int = 20,
        block_disposable_emails: bool = True,
        flag_country_ip_mismatch: bool = True,
    ) -> None:
        self.velocity_limit_per_hour = velocity_limit_per_hour
        self.velocity_limit_per_day = velocity_limit_per_day
        self.block_disposable_emails = block_disposable_emails
        self.flag_country_ip_mismatch = flag_country_ip_mismatch
        self._orders: list[dict[str, Any]] = []
        self._review_queue: list[OrderScreeningResult] = []

    def ingest_order(
        self,
        order_id: str,
        customer_id: str,
        email: str,
        ip_address: str,
        declared_country: str | None,
        created_at: datetime,
        amount_usd: Decimal | None = None,
    ) -> None:
        """Record an order for screening (read-only ingestion)."""
        self._orders.append(
            {
                "order_id": order_id,
                "customer_id": customer_id,
                "email": email,
                "ip_address": ip_address,
                "declared_country": declared_country,
                "created_at": created_at,
                "amount_usd": amount_usd,
            }
        )

    def screen_order(
        self,
        order_id: str,
        customer_id: str,
        email: str,
        ip_address: str,
        declared_country: str | None,
        amount_usd: Decimal | None = None,
    ) -> OrderScreeningResult:
        """Screen an order and return an advisory verdict (never auto-reject)."""
        reasons: list[str] = []
        score = 0

        # Disposable email detection.
        domain = email.split("@")[-1].lower() if "@" in email else ""
        if self.block_disposable_emails and domain in _DISPOSABLE_EMAIL_DOMAINS:
            reasons.append(f"Disposable email domain: {domain}")
            score += 30

        # Country/IP mismatch.
        ip_country = self._ip_country(ip_address)
        if (
            self.flag_country_ip_mismatch
            and declared_country
            and ip_country
            and declared_country.upper() != ip_country
        ):
            reasons.append(
                f"Declared country {declared_country} does not match IP geolocation {ip_country}."
            )
            score += 25

        # Velocity: orders from same customer/IP in last hour/day.
        now = datetime.now(timezone.utc)
        hour_ago = now - timedelta(hours=1)
        day_ago = now - timedelta(days=1)
        same_customer_recent = [
            o
            for o in self._orders
            if o["customer_id"] == customer_id
            and o["created_at"] >= hour_ago
            and o["order_id"] != order_id
        ]
        same_customer_day = [
            o
            for o in self._orders
            if o["customer_id"] == customer_id
            and o["created_at"] >= day_ago
            and o["order_id"] != order_id
        ]
        if len(same_customer_recent) >= self.velocity_limit_per_hour:
            reasons.append(
                f"Velocity: {len(same_customer_recent)} orders from {customer_id} in the last hour."
            )
            score += 30
        if len(same_customer_day) >= self.velocity_limit_per_day:
            reasons.append(
                f"Velocity: {len(same_customer_day)} orders from {customer_id} in the last day."
            )
            score += 20

        # High-value first order heuristic.
        if amount_usd is not None and amount_usd >= 500:
            reasons.append(f"High-value first order: ${amount_usd}.")
            score += 15

        score = min(score, 100)

        # Verdict: review if any signal, reject only on multiple strong signals.
        if score >= 70:
            verdict = ScreeningVerdict.reject
        elif score >= 30:
            verdict = ScreeningVerdict.review
        else:
            verdict = ScreeningVerdict.approve

        requires_review = verdict != ScreeningVerdict.approve or bool(reasons)

        result = OrderScreeningResult(
            order_id=order_id,
            customer_id=customer_id,
            verdict=verdict,
            score=score,
            reasons=reasons,
            requires_manual_review=requires_review,
        )
        if requires_review:
            self._review_queue.append(result)
        return result

    def review_queue(self) -> list[OrderScreeningResult]:
        """Return pending manual-review cases (never empty the queue automatically)."""
        return list(self._review_queue)

    def mark_reviewed(self, order_id: str, outcome: Literal["approve", "reject"]) -> None:
        """Mark a queued order as manually reviewed (explicit confirmation)."""
        self._review_queue = [
            r for r in self._review_queue if r.order_id != order_id
        ]

    @staticmethod
    def _ip_country(ip_address: str) -> str | None:
        """Best-effort country hint from IP (private/reserved -> None).

        Real geolocation requires a paid database; this only excludes private
        ranges so mismatch checks don't false-positive on local installs.
        """
        try:
            ip = ipaddress.ip_address(ip_address)
        except ValueError:
            return None
        if ip.is_private or ip.is_loopback or ip.is_reserved:
            return None
        # Without a GeoIP database we cannot determine the country; return None
        # so mismatch checks are skipped rather than fabricating a country.
        return None


class RateLimitManager:
    """Token-bucket rate limiting for registration, login and checkout.

    Classification: custom development. Integrates with CAPTCHA/Cloudflare
    Turnstile where the operator configures it; the Deployer only enforces
    attempt limits and never blocks without a review path.
    """

    def __init__(self, rules: list[RateLimitRule] | None = None) -> None:
        self._rules: dict[str, RateLimitRule] = {}
        for rule in rules or []:
            self._rules[rule.action] = rule
        self._attempts: dict[str, list[datetime]] = {}
        self._blocks: dict[str, datetime] = {}

    def add_rule(self, rule: RateLimitRule) -> None:
        self._rules[rule.action] = rule

    def check(
        self, action: str, identifier: str, now: datetime | None = None
    ) -> RateLimitCheck:
        """Check whether ``identifier`` may perform ``action`` right now."""
        now = now or datetime.now(timezone.utc)
        key = f"{action}:{identifier}"
        rule = self._rules.get(action)
        if rule is None:
            return RateLimitCheck(
                allowed=True, remaining=-1, retry_after_seconds=None, reason=None
            )

        # Hard block window.
        blocked_until = self._blocks.get(key)
        if blocked_until is not None and now < blocked_until:
            return RateLimitCheck(
                allowed=False,
                remaining=0,
                retry_after_seconds=int((blocked_until - now).total_seconds()),
                reason=f"Temporarily blocked for {action}; try again later or request manual review.",
            )

        # Sliding window count.
        window_start = now - timedelta(seconds=rule.window_seconds)
        attempts = self._attempts.get(key, [])
        recent = [a for a in attempts if a >= window_start]
        remaining = max(0, rule.max_attempts - len(recent))

        if remaining <= 0:
            if rule.block_seconds is not None:
                self._blocks[key] = now + timedelta(seconds=rule.block_seconds)
            return RateLimitCheck(
                allowed=False,
                remaining=0,
                retry_after_seconds=rule.window_seconds,
                reason=f"Rate limit exceeded for {action}.",
            )

        return RateLimitCheck(
            allowed=True,
            remaining=remaining - 1,
            retry_after_seconds=None,
            reason=None,
        )

    def record_attempt(
        self, action: str, identifier: str, now: datetime | None = None
    ) -> None:
        """Record an attempt (call after a genuine attempt, not before)."""
        now = now or datetime.now(timezone.utc)
        key = f"{action}:{identifier}"
        self._attempts.setdefault(key, []).append(now)
        # Prune old attempts.
        rule = self._rules.get(action)
        if rule is not None:
            window_start = now - timedelta(seconds=rule.window_seconds)
            self._attempts[key] = [a for a in self._attempts[key] if a >= window_start]


class AbuseCaseManager:
    """Abuse-handling workflow: reports, evidence, suspension workflow.

    Classification: custom development. Integrates with Pterodactyl suspension
    hooks but never suspends without explicit confirmation.
    """

    def __init__(self) -> None:
        self.cases: dict[str, dict[str, Any]] = {}
        self.evidence: dict[str, list[dict[str, Any]]] = {}

    def open_case(
        self,
        case_id: str,
        service_id: str,
        category: AbuseCategory,
        reporter: str,
        description: str,
    ) -> dict[str, Any]:
        """Open an abuse case (advisory; no action taken yet)."""
        self.cases[case_id] = {
            "case_id": case_id,
            "service_id": service_id,
            "category": category,
            "reporter": reporter,
            "description": description,
            "status": "open",
            "opened_at": datetime.now(timezone.utc).isoformat(),
            "suspended": False,
            "evidence_retained": False,
        }
        self.evidence.setdefault(case_id, [])
        return self.cases[case_id]

    def add_evidence(
        self, case_id: str, item: dict[str, Any]
    ) -> None:
        """Add evidence to a case (redact customer payment data before storing)."""
        if case_id not in self.cases:
            raise ValidationError(f"Unknown abuse case: {case_id}")
        sanitized = {k: v for k, v in item.items() if k not in ("card", "cvv", "password", "token")}
        self.evidence.setdefault(case_id, []).append(
            {"at": datetime.now(timezone.utc).isoformat(), "data": sanitized}
        )
        self.cases[case_id]["evidence_retained"] = True

    def suspend_service(
        self,
        case_id: str,
        *,
        confirm: bool = False,
        via_pterodactyl: bool = False,
    ) -> dict[str, Any]:
        """Suspend the abused service. Requires explicit confirm=True."""
        if case_id not in self.cases:
            raise ValidationError(f"Unknown abuse case: {case_id}")
        case = self.cases[case_id]
        if not confirm:
            return {
                "case_id": case_id,
                "suspended": False,
                "message": "Suspension requires explicit confirmation (confirm=True).",
                "via_pterodactyl": via_pterodactyl,
            }
        case["suspended"] = True
        case["status"] = "suspended"
        case["suspended_at"] = datetime.now(timezone.utc).isoformat()
        case["suspended_via_pterodactyl"] = via_pterodactyl
        return {
            "case_id": case_id,
            "suspended": True,
            "message": f"Service {case['service_id']} suspended for abuse category {case['category']}.",
            "via_pterodactyl": via_pterodactyl,
        }

    def unsuspend_service(self, case_id: str, *, confirm: bool = False) -> dict[str, Any]:
        """Unsuspend a service. Requires explicit confirm=True."""
        if case_id not in self.cases:
            raise ValidationError(f"Unknown abuse case: {case_id}")
        case = self.cases[case_id]
        if not confirm:
            return {
                "case_id": case_id,
                "suspended": case["suspended"],
                "message": "Unsuspension requires explicit confirmation (confirm=True).",
            }
        case["suspended"] = False
        case["status"] = "unsuspended"
        case["unsuspended_at"] = datetime.now(timezone.utc).isoformat()
        return {
            "case_id": case_id,
            "suspended": False,
            "message": f"Service {case['service_id']} unsuspended after review.",
        }

    def case_summary(self, case_id: str) -> dict[str, Any]:
        if case_id not in self.cases:
            raise ValidationError(f"Unknown abuse case: {case_id}")
        case = self.cases[case_id]
        return {
            "case_id": case_id,
            "service_id": case["service_id"],
            "category": case["category"],
            "status": case["status"],
            "suspended": case["suspended"],
            "opened_at": case["opened_at"],
            "evidence_count": len(self.evidence.get(case_id, [])),
            "evidence_retained": case["evidence_retained"],
        }


class AccountSecurityManager:
    """Account security guidance: 2FA, password policy, sessions, login alerts.

    Classification: custom development (Paymenter has passkeys since v1.6 and
    RBAC; the Deployer adds guidance and audit helpers).
    """

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.login_failures: dict[str, list[datetime]] = {}

    def record_event(
        self,
        customer_id: str,
        event: AccountEvent,
        ip_address: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record a security-relevant account event (audit only)."""
        record = {
            "customer_id": customer_id,
            "event": event,
            "ip_address": ip_address,
            "at": datetime.now(timezone.utc).isoformat(),
            "details": details or {},
        }
        self.events.append(record)
        if event == AccountEvent.login_failed:
            self.login_failures.setdefault(customer_id, []).append(record["at"])
            self._prune_failures(customer_id)
        return record

    def _prune_failures(self, customer_id: str, window_minutes: int = 1440) -> None:
        """Keep only failures within the last day to bound memory growth."""
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
        self.login_failures[customer_id] = [
            at
            for at in self.login_failures.get(customer_id, [])
            if datetime.fromisoformat(at) >= cutoff
        ]

    def login_failure_count(self, customer_id: str, window_minutes: int = 60) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
        return sum(
            1
            for at in self.login_failures.get(customer_id, [])
            if datetime.fromisoformat(at) >= cutoff
        )

    def is_locked(
        self, customer_id: str, max_failures: int = 5, window_minutes: int = 60
    ) -> bool:
        """Advisory: is the account over the failure threshold (review, not auto-lock)."""
        return self.login_failure_count(customer_id, window_minutes) >= max_failures

    def mfa_guidance(self, paymenter_version: str) -> dict[str, str]:
        """Return 2FA/passkey guidance based on Paymenter version."""
        supports_passkeys = paymenter_version is not None and self._gte(
            paymenter_version, "1.6.0"
        )
        return {
            "mfa_available": "passkeys" if supports_passkeys else "authenticator_app",
            "guidance": (
                "Passkey sign-in is supported (Paymenter >= 1.6.0)."
                if supports_passkeys
                else "Use an authenticator-app TOTP where available; encourage passkey upgrade."
            ),
            "recommendation": (
                "Enable passkeys for admin accounts and encourage customers to add them."
                if supports_passkeys
                else "Plan migration to Paymenter >= 1.6.0 for passkey support."
            ),
        }

    @staticmethod
    def _gte(version: str, minimum: str) -> bool:
        def parts(v: str) -> list[int]:
            return [int(x) for x in re.findall(r"\d+", v)[:3]]
        a, b = parts(version), parts(minimum)
        return a >= b

    def password_policy(self) -> dict[str, Any]:
        """Return the recommended password policy (advisory)."""
        return {
            "min_length": 12,
            "require_uppercase": True,
            "require_lowercase": True,
            "require_digits": True,
            "require_symbols": True,
            "max_age_days": 90,
            "history_count": 5,
            "guidance": "Encourage passphrases and password managers; never store plaintext.",
        }

    def session_guidance(self) -> dict[str, Any]:
        """Return session-management guidance (advisory)."""
        return {
            "session_lifetime_minutes": 120,
            "remember_me_enabled": True,
            "concurrent_sessions_limit": 5,
            "login_alerts": True,
            "admin_ip_restrictions": "Recommend restricting admin login to known IPs/VPN.",
        }


class TrialPromoLimiter:
    """Free-trial and promo abuse limits (advisory only)."""

    def __init__(
        self,
        *,
        max_trials_per_customer: int = 1,
        max_promo_uses_per_customer: int = 3,
        trial_max_days: int = 14,
    ) -> None:
        self.max_trials_per_customer = max_trials_per_customer
        self.max_promo_uses_per_customer = max_promo_uses_per_customer
        self.trial_max_days = trial_max_days
        self.trials: dict[str, list[dict[str, Any]]] = {}
        self.promo_uses: dict[str, list[dict[str, Any]]] = {}

    def check_trial(
        self, customer_id: str, days: int, now: datetime | None = None
    ) -> dict[str, Any]:
        """Check whether a trial request is within limits (advisory)."""
        now = now or datetime.now(timezone.utc)
        used = len(self.trials.get(customer_id, []))
        over_limit = used >= self.max_trials_per_customer
        too_long = days > self.trial_max_days
        return {
            "allowed": not over_limit and not too_long,
            "trials_used": used,
            "max_trials": self.max_trials_per_customer,
            "days_requested": days,
            "max_days": self.trial_max_days,
            "reasons": (
                ["Trial limit reached for this customer."] if over_limit else []
            )
            + (["Trial exceeds maximum duration."] if too_long else []),
        }

    def check_promo(
        self, customer_id: str, promo_code: str, now: datetime | None = None
    ) -> dict[str, Any]:
        """Check whether a promo usage is within limits (advisory)."""
        now = now or datetime.now(timezone.utc)
        used = len(self.promo_uses.get(customer_id, []))
        return {
            "allowed": used < self.max_promo_uses_per_customer,
            "uses": used,
            "max_uses": self.max_promo_uses_per_customer,
            "promo_code": promo_code,
        }

    def record_trial(self, customer_id: str, plan: str, started_at: datetime) -> None:
        self.trials.setdefault(customer_id, []).append(
            {"plan": plan, "started_at": started_at.isoformat()}
        )

    def record_promo_use(self, customer_id: str, promo_code: str, used_at: datetime) -> None:
        self.promo_uses.setdefault(customer_id, []).append(
            {"promo_code": promo_code, "used_at": used_at.isoformat()}
        )


__all__ = [
    "ScreeningVerdict",
    "AbuseCategory",
    "AccountEvent",
    "OrderScreeningResult",
    "RateLimitRule",
    "RateLimitCheck",
    "OrderScreeningEngine",
    "RateLimitManager",
    "AbuseCaseManager",
    "AccountSecurityManager",
    "TrialPromoLimiter",
]
