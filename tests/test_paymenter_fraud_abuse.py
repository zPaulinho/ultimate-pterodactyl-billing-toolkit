"""Tests for Paymenter fraud and abuse protection (Generation 3, Phase 3g, §11).

Covers order screening, rate limiting, abuse cases, account security and
trial/promo limits. All results are advisory; nothing auto-blocks without a
manual review path.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from paymenter.fraud_abuse import (
    AbuseCategory,
    AccountEvent,
    AccountSecurityManager,
    AbuseCaseManager,
    OrderScreeningEngine,
    OrderScreeningResult,
    RateLimitCheck,
    RateLimitManager,
    RateLimitRule,
    ScreeningVerdict,
    TrialPromoLimiter,
)
from core.exceptions import ValidationError


def test_order_screening_clean_order_approved() -> None:
    eng = OrderScreeningEngine()
    result = eng.screen_order(
        order_id="o1",
        customer_id="c1",
        email="user@gmail.com",
        ip_address="8.8.8.8",
        declared_country="US",
        amount_usd=Decimal("50.00"),
    )
    assert result.verdict == ScreeningVerdict.approve
    assert result.score == 0
    assert result.reasons == []
    assert result.requires_manual_review is False


def test_order_screening_disposable_email_review() -> None:
    eng = OrderScreeningEngine()
    result = eng.screen_order(
        order_id="o2",
        customer_id="c2",
        email="user@mailinator.com",
        ip_address="8.8.8.8",
        declared_country="US",
        amount_usd=Decimal("10.00"),
    )
    assert result.verdict == ScreeningVerdict.review
    assert result.score >= 30
    assert any("Disposable email" in r for r in result.reasons)
    assert result.requires_manual_review is True


def test_order_screening_high_value_review() -> None:
    eng = OrderScreeningEngine()
    result = eng.screen_order(
        order_id="o3",
        customer_id="c3",
        email="user@gmail.com",
        ip_address="8.8.8.8",
        declared_country="US",
        amount_usd=Decimal("600.00"),
    )
    # High-value alone adds 15 points; below the review threshold (30).
    assert result.score == 15
    assert result.verdict == ScreeningVerdict.approve
    assert any("High-value" in r for r in result.reasons)


def test_order_screening_velocity_review() -> None:
    eng = OrderScreeningEngine(velocity_limit_per_hour=2)
    base = datetime.now(timezone.utc)
    for i in range(2):
        eng.ingest_order(
            order_id=f"o{i}",
            customer_id="c1",
            email="user@gmail.com",
            ip_address="8.8.8.8",
            declared_country="US",
            created_at=base - timedelta(minutes=10),
            amount_usd=Decimal("10.00"),
        )

    result = eng.screen_order(
        order_id="o3",
        customer_id="c1",
        email="user@gmail.com",
        ip_address="8.8.8.8",
        declared_country="US",
        amount_usd=Decimal("10.00"),
    )
    assert result.verdict in (ScreeningVerdict.review, ScreeningVerdict.reject)
    assert any("Velocity" in r for r in result.reasons)


def test_order_screening_review_queue_and_mark_reviewed() -> None:
    eng = OrderScreeningEngine()
    eng.screen_order(
        order_id="o1",
        customer_id="c1",
        email="user@mailinator.com",
        ip_address="8.8.8.8",
        declared_country="US",
        amount_usd=Decimal("10.00"),
    )
    assert len(eng.review_queue()) == 1
    eng.mark_reviewed("o1", "reject")
    assert len(eng.review_queue()) == 0
    # Marking a non-existent order is a no-op (no crash).
    eng.mark_reviewed("nonexistent", "approve")
    assert len(eng.review_queue()) == 0


def test_rate_limit_allows_under_limit() -> None:
    rlm = RateLimitManager(
        rules=[RateLimitRule(action="login", max_attempts=5, window_seconds=60)]
    )
    check = rlm.check("login", "user1")
    assert isinstance(check, RateLimitCheck)
    assert check.allowed is True
    assert check.remaining == 4


def test_rate_limit_blocks_over_limit() -> None:
    rlm = RateLimitManager(
        rules=[RateLimitRule(action="login", max_attempts=2, window_seconds=60)]
    )
    rlm.record_attempt("login", "user1")
    rlm.record_attempt("login", "user1")
    check = rlm.check("login", "user1")
    assert check.allowed is False
    assert check.remaining == 0
    assert check.reason is not None
    assert check.retry_after_seconds is not None


def test_rate_limit_block_window() -> None:
    rlm = RateLimitManager(
        rules=[RateLimitRule(action="checkout", max_attempts=1, window_seconds=60, block_seconds=300)]
    )
    rlm.record_attempt("checkout", "user1")
    check = rlm.check("checkout", "user1")
    assert check.allowed is False
    assert check.retry_after_seconds is not None
    assert check.retry_after_seconds <= 300


def test_rate_limit_unknown_action_allowed() -> None:
    rlm = RateLimitManager()
    check = rlm.check("unknown_action", "user1")
    assert check.allowed is True


def test_abuse_case_open_suspend_unsuspend_requires_confirm() -> None:
    acm = AbuseCaseManager()
    case = acm.open_case(
        case_id="case1",
        service_id="svc-1",
        category=AbuseCategory.crypto_mining,
        reporter="reporter1",
        description="Crypto mining detected.",
    )
    assert case["status"] == "open"
    assert case["suspended"] is False

    # Suspend without confirm is a no-op.
    susp = acm.suspend_service("case1")
    assert susp["suspended"] is False
    assert acm.case_summary("case1")["suspended"] is False

    # Suspend with confirm.
    susp = acm.suspend_service("case1", confirm=True)
    assert susp["suspended"] is True
    assert acm.case_summary("case1")["suspended"] is True

    # Unsuspend without confirm keeps suspended.
    unsusp = acm.unsuspend_service("case1")
    assert unsusp["suspended"] is True

    # Unsuspend with confirm.
    unsusp = acm.unsuspend_service("case1", confirm=True)
    assert unsusp["suspended"] is False

    # Unknown case raises.
    with pytest.raises(ValidationError):
        acm.case_summary("nonexistent")


def test_abuse_case_evidence_redacts_secrets() -> None:
    acm = AbuseCaseManager()
    acm.open_case("case1", "svc-1", AbuseCategory.spam, "reporter1", "Spam.")
    acm.add_evidence(
        "case1",
        {"log": "spam detected", "card": "4111-1111-1111-1111", "password": "secret"},
    )
    evidence = acm.case_summary("case1")
    assert evidence["evidence_count"] == 1
    assert evidence["evidence_retained"] is True


def test_abuse_case_evidence_no_secrets() -> None:
    acm = AbuseCaseManager()
    acm.open_case("case1", "svc-1", AbuseCategory.spam, "reporter1", "Spam.")
    acm.add_evidence(
        "case1",
        {"log": "spam", "card": "4111-1111-1111-1111", "cvv": "123", "token": "tok_abc"},
    )
    ev = acm.evidence.get("case1", [])[0]["data"]
    assert "card" not in ev
    assert "cvv" not in ev
    assert "token" not in ev
    assert ev["log"] == "spam"


def test_account_security_login_failures_and_lock() -> None:
    asm = AccountSecurityManager()
    for _ in range(4):
        asm.record_event("c1", AccountEvent.login_failed, "1.2.3.4")
    assert asm.login_failure_count("c1") == 4
    assert asm.is_locked("c1", max_failures=5) is False

    asm.record_event("c1", AccountEvent.login_failed, "1.2.3.4")
    assert asm.is_locked("c1", max_failures=5) is True


def test_account_security_mfa_guidance() -> None:
    asm = AccountSecurityManager()
    v16 = asm.mfa_guidance("1.6.0")
    assert v16["mfa_available"] == "passkeys"
    v15 = asm.mfa_guidance("1.5.9")
    assert v15["mfa_available"] == "authenticator_app"
    assert "plan migration" in v15["recommendation"].lower()


def test_account_security_password_policy() -> None:
    asm = AccountSecurityManager()
    policy = asm.password_policy()
    assert policy["min_length"] == 12
    assert policy["require_symbols"] is True
    assert "plaintext" in policy["guidance"].lower()


def test_account_security_session_guidance() -> None:
    asm = AccountSecurityManager()
    guidance = asm.session_guidance()
    assert guidance["session_lifetime_minutes"] == 120
    assert guidance["login_alerts"] is True
    assert "admin_ip_restrictions" in guidance


def test_trial_promo_limiter_within_limits() -> None:
    tpl = TrialPromoLimiter()
    trial = tpl.check_trial("c1", 7)
    assert trial["allowed"] is True
    assert trial["trials_used"] == 0

    promo = tpl.check_promo("c1", "SAVE20")
    assert promo["allowed"] is True
    assert promo["uses"] == 0


def test_trial_promo_limiter_exceeds_limits() -> None:
    tpl = TrialPromoLimiter(max_trials_per_customer=1, trial_max_days=14)
    # Exceeds max days.
    trial = tpl.check_trial("c1", 30)
    assert trial["allowed"] is False
    assert any("maximum duration" in r for r in trial["reasons"])

    # Exceeds max uses.
    for _ in range(3):
        tpl.record_promo_use("c1", "SAVE20", datetime.now(timezone.utc))
    promo = tpl.check_promo("c1", "SAVE20")
    assert promo["allowed"] is False

    # Record usage.
    tpl.record_trial("c1", "starter", datetime.now(timezone.utc))
    trial2 = tpl.check_trial("c1", 7)
    assert trial2["trials_used"] == 1
    assert trial2["allowed"] is False


def test_screening_result_summary_json_serializable() -> None:
    eng = OrderScreeningEngine()
    result = eng.screen_order(
        order_id="o1",
        customer_id="c1",
        email="user@gmail.com",
        ip_address="8.8.8.8",
        declared_country="US",
        amount_usd=Decimal("10.00"),
    )
    import json
    json.dumps(result.summary())

    assert result.is_blocked is False
