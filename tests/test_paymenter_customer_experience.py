"""Tests for Paymenter customer experience manager (Generation 3, Phase 3e, §8).

Covers onboarding, canned replies, announcements, FAQ, legal templates,
accessibility checks, SEO audit and translation completeness.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from paymenter.customer_experience import (
    Announcement,
    CannedReply,
    CustomerExperienceManager,
    FaqArticle,
    TicketDepartment,
    TicketPriority,
)
from core.exceptions import ValidationError


def test_onboarding_steps_localized() -> None:
    m = CustomerExperienceManager(default_language="en")
    steps = m.onboarding_steps()
    assert len(steps) == 6
    assert steps[0]["id"] == "choose_domain"
    assert steps[0]["title"] == "Choose your domain"
    assert "domain" in steps[0]["description"].lower()

    steps_es = m.onboarding_steps(language="es")
    assert steps_es[0]["description"] == "Elige el dominio donde vivirá tu tienda."


def test_canned_replies_add_list_render() -> None:
    m = CustomerExperienceManager()
    m.add_canned_reply(
        CannedReply(
            id="welcome",
            title="Welcome",
            body="Hello {name}!",
            department=TicketDepartment.general,
            language="en",
        )
    )
    # 2 total: seeded welcome (en) + seeded bienvenida (es); "welcome" key overwritten.
    assert len(m.canned_replies) == 2
    rendered = m.render_canned_reply("welcome", name="Ada")
    assert rendered == "Hello Ada!"

    # Unknown reply raises.
    with pytest.raises(ValidationError):
        m.render_canned_reply("nonexistent", name="Ada")

    # List filtered by department/language.
    m.add_canned_reply(
        CannedReply(
            id="factura",
            title="Factura",
            body="Tu factura {id}.",
            department=TicketDepartment.billing,
            language="es",
        )
    )
    billing_en = m.list_canned_replies(department=TicketDepartment.billing, language="en")
    assert billing_en == []
    billing_es = m.list_canned_replies(department=TicketDepartment.billing, language="es")
    assert len(billing_es) == 1


def test_announcements_active_window() -> None:
    m = CustomerExperienceManager()
    now = datetime.now(timezone.utc).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    m.add_announcement(
        Announcement(id="a1", title="Active", body="b", starts_at=past, ends_at=None)
    )
    m.add_announcement(
        Announcement(id="a2", title="Future", body="b", starts_at=future, ends_at=None)
    )
    m.add_announcement(
        Announcement(id="a3", title="Expired", body="b", starts_at=past, ends_at=past)
    )

    active = m.active_announcements(now=now)
    assert [a.id for a in active] == ["a1"]

    # Scoped filtering: global visible everywhere; product/node only if target matches.
    m.add_announcement(
        Announcement(
            id="a4",
            title="Product scoped",
            body="b",
            starts_at=past,
            ends_at=None,
            scope="product",
            target_ids=["prod-1"],
        )
    )
    active_all = m.active_announcements(now=now)
    assert set(a.id for a in active_all) == {"a1", "a4"}

    active_prod = m.active_announcements(
        now=now, scope="product", target_id="prod-1"
    )
    assert [a.id for a in active_prod] == ["a4"]

    active_global = m.active_announcements(now=now, scope="global")
    assert [a.id for a in active_global] == ["a1"]


def test_faq_articles_localized() -> None:
    m = CustomerExperienceManager()
    en = m.default_faq_articles("en")
    es = m.default_faq_articles("en")  # noqa: F841 (intentional, verify English default)
    es_articles = m.default_faq_articles("es")
    assert len(en) == 2
    assert len(es_articles) == 2
    assert en[0].language == "en"
    assert es_articles[0].language == "es"
    assert "Minecraft" in es_articles[0].title or "minecraft" in es_articles[0].title.lower()

    m.add_faq_article(
        FaqArticle(id="f1", title="T", content="c", category="billing", language="en")
    )
    billing = m.list_faq_articles(category="billing", language="en")
    assert len(billing) == 1


def test_legal_page_templates_localized() -> None:
    m = CustomerExperienceManager()
    terms_en = m.legal_page_template("terms", "en")
    terms_es = m.legal_page_template("terms", "es")
    assert "Terms of Service" in terms_en
    assert "Términos de Servicio" in terms_es
    assert "{effective_date}" in terms_en
    assert "{effective_date}" in terms_es

    for page in ("privacy", "refund", "aup", "cookie"):
        m.legal_page_template(page, "en")
        m.legal_page_template(page, "es")

    with pytest.raises(ValidationError):
        m.legal_page_template("nonexistent", "en")


def test_accessibility_checks_advisory() -> None:
    m = CustomerExperienceManager()
    checks = m.accessibility_checks()
    assert len(checks) == 4
    ids = {c.check for c in checks}
    assert ids == {"color_contrast", "keyboard_navigation", "screen_reader_labels", "responsive_layout"}
    # All are advisory (needs_review) by default.
    assert all(c.status == "needs_review" for c in checks)
    assert all(c.wcag_reference for c in checks)


def test_seo_audit_detects_missing_tags() -> None:
    m = CustomerExperienceManager()
    # Complete markup.
    complete = m.audit_seo(
        "/store",
        markup='<html><head><title>Store</title>'
        '<meta name="description" content="x">'
        '<meta property="og:title" content="y">'
        "</head></html>",
    )
    assert complete.has_title
    assert complete.has_meta_description
    assert complete.has_open_graph
    assert complete.issues == []
    assert complete.clean_url is True

    # Missing tags.
    missing = m.audit_seo("/checkout?x=1", markup="<html><body>no head</body></html>")
    assert missing.has_title is False
    assert missing.has_meta_description is False
    assert missing.has_open_graph is False
    assert missing.clean_url is False
    assert len(missing.issues) == 3


def test_translation_completeness() -> None:
    m = CustomerExperienceManager(default_language="en")
    comp = m.translation_completeness(reference="en", target="es")
    assert comp["reference"] == "en"
    assert comp["target"] == "es"
    assert comp["complete"] is True
    assert comp["missing_keys"] == []
    assert comp["reference_key_count"] > 0


def test_summary_json_serializable() -> None:
    m = CustomerExperienceManager()
    summary = m.summary()
    assert summary["default_language"] == "en"
    assert summary["onboarding_steps"] == 6
    assert summary["canned_replies"] == 2  # seeded welcome + bienvenida
    assert summary["faq_articles"] == 2
    import json
    json.dumps(summary)  # must not raise


def test_ticket_enums() -> None:
    assert TicketPriority.low == "low"
    assert TicketPriority.urgent == "urgent"
    assert TicketDepartment.billing == "billing"
    assert TicketDepartment.abuse == "abuse"
