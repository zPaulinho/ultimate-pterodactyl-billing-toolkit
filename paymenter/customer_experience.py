"""Paymenter customer experience manager (Generation 3, Phase 3e, §8).

Utilities for onboarding, support ticket review, announcements, knowledge-base
templates, legal pages, accessibility and SEO checks. Classified per feature:
native where Paymenter documents it, custom development where it does not.

Nothing here mutates Paymenter data without explicit approval. Suggestions are
never presented as native Paymenter capabilities unless verified.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError

_ONBOARDING_STEPS = (
    ("choose_domain", "Choose your domain"),
    ("select_plan", "Select a hosting plan"),
    ("configure_resources", "Configure resources (RAM, CPU, disk)"),
    ("review_order", "Review order and pricing"),
    ("create_account", "Create your customer account"),
    ("complete_payment", "Complete payment"),
)


class TicketPriority(StrEnum):
    low = "low"
    normal = "normal"
    high = "high"
    urgent = "urgent"


class TicketDepartment(StrEnum):
    billing = "billing"
    technical = "technical"
    abuse = "abuse"
    general = "general"


@dataclass
class CannedReply:
    """A canned ticket reply template (custom tooling; not native Paymenter)."""

    id: str
    title: str
    body: str
    department: TicketDepartment
    language: str = "en"

    def render(self, **placeholders: str) -> str:
        body = self.body
        for key, value in placeholders.items():
            body = body.replace("{" + key + "}", value)
        return body


@dataclass
class Announcement:
    """A scheduled announcement/maintenance notice (custom tooling)."""

    id: str
    title: str
    body: str
    starts_at: str  # ISO 8601
    ends_at: str | None
    scope: Literal["global", "product", "node"] = "global"
    target_ids: list[str] = field(default_factory=list)
    language: str = "en"

    def is_active(self, now: str | None = None) -> bool:
        current = now or datetime.now(timezone.utc).isoformat()
        if current < self.starts_at:
            return False
        if self.ends_at is not None and current > self.ends_at:
            return False
        return True


@dataclass
class FaqArticle:
    """Knowledge-base FAQ article (custom tooling)."""

    id: str
    title: str
    content: str
    category: str
    language: str = "en"


@dataclass
class AccessibilityCheck:
    """Result of a single accessibility check (advisory)."""

    check: str
    status: Literal["pass", "fail", "needs_review"]
    message: str
    wcag_reference: str | None = None


@dataclass
class SeoAudit:
    """SEO/sharing audit result for a Paymenter storefront page (advisory)."""

    page: str
    has_title: bool
    has_meta_description: bool
    has_open_graph: bool
    has_sitemap_entry: bool
    clean_url: bool
    issues: list[str] = field(default_factory=list)


class CustomerExperienceManager:
    """Customer-experience utilities for Paymenter storefronts.

    Provides onboarding flows, ticket canned replies, announcements, FAQ
    templates, legal page placeholders, accessibility checks and SEO audits.
    Classification varies per feature (see module docstring).
    """

    def __init__(self, *, default_language: str = "en") -> None:
        self.default_language = default_language
        self.canned_replies: dict[str, CannedReply] = {}
        self.announcements: dict[str, Announcement] = {}
        self.faq_articles: dict[str, FaqArticle] = {}
        self._seed_defaults()

    def _seed_defaults(self) -> None:
        """Seed a small set of default canned replies and FAQ articles."""
        self.add_canned_reply(
            CannedReply(
                id="welcome",
                title="Welcome message",
                body="Hello {name}, welcome to {store_name}! Your account is ready.",
                department=TicketDepartment.general,
                language="en",
            )
        )
        self.add_canned_reply(
            CannedReply(
                id="bienvenida",
                title="Mensaje de bienvenida",
                body="Hola {name}, bienvenido a {store_name}! Tu cuenta está lista.",
                department=TicketDepartment.general,
                language="es",
            )
        )
        for article in self.default_faq_articles(self.default_language):
            self.add_faq_article(article)

    # ------------------------------------------------------------------
    # Onboarding
    # ------------------------------------------------------------------

    def onboarding_steps(self, language: str | None = None) -> list[dict[str, str]]:
        """Return the guided first-order flow steps.

        Classification: custom development (Paymenter has a checkout flow but
        no documented guided onboarding wizard in the Deployer).
        """
        lang = language or self.default_language
        return [
            {
                "id": step_id,
                "title": title,
                "description": self._onboarding_explain(step_id, lang),
            }
            for step_id, title in _ONBOARDING_STEPS
        ]

    def _onboarding_explain(self, step_id: str, language: str) -> str:
        explanations = {
            "en": {
                "choose_domain": "Pick the domain where your storefront will live.",
                "select_plan": "Choose a hosting plan from the catalog.",
                "configure_resources": "Set RAM, CPU and disk for your service.",
                "review_order": "Review the total price, taxes and billing cycle.",
                "create_account": "Create or log in to your customer account.",
                "complete_payment": "Pay through your chosen gateway.",
            },
            "es": {
                "choose_domain": "Elige el dominio donde vivirá tu tienda.",
                "select_plan": "Elige un plan de hosting del catálogo.",
                "configure_resources": "Configura RAM, CPU y disco para tu servicio.",
                "review_order": "Revisa el precio total, impuestos y ciclo de facturación.",
                "create_account": "Crea o accede a tu cuenta de cliente.",
                "complete_payment": "Paga a través de la pasarela elegida.",
            },
        }
        return explanations.get(language, explanations["en"]).get(
            step_id, "No explanation available."
        )

    # ------------------------------------------------------------------
    # Canned replies
    # ------------------------------------------------------------------

    def add_canned_reply(self, reply: CannedReply) -> None:
        """Register a canned reply (custom tooling; requires approval to use)."""
        self.canned_replies[reply.id] = reply

    def list_canned_replies(
        self, department: TicketDepartment | None = None, language: str = "en"
    ) -> list[CannedReply]:
        """List canned replies, optionally filtered by department and language."""
        result = list(self.canned_replies.values())
        if department is not None:
            result = [r for r in result if r.department == department]
        return [r for r in result if r.language == language]

    def render_canned_reply(
        self, reply_id: str, **placeholders: str
    ) -> str:
        """Render a canned reply with placeholders substituted."""
        reply = self.canned_replies.get(reply_id)
        if reply is None:
            raise ValidationError(f"Unknown canned reply: {reply_id}")
        return reply.render(**placeholders)

    # ------------------------------------------------------------------
    # Announcements
    # ------------------------------------------------------------------

    def add_announcement(self, announcement: Announcement) -> None:
        """Register a scheduled announcement (custom tooling)."""
        self.announcements[announcement.id] = announcement

    def active_announcements(
        self,
        *,
        scope: Literal["global", "product", "node"] | None = None,
        target_id: str | None = None,
        now: str | None = None,
    ) -> list[Announcement]:
        """Return announcements active now, optionally filtered by scope/target."""
        result = [a for a in self.announcements.values() if a.is_active(now)]
        if scope is not None:
            result = [a for a in result if a.scope == scope]
        if target_id is not None:
            result = [
                a for a in result if target_id in a.target_ids or a.scope == "global"
            ]
        return sorted(result, key=lambda a: a.starts_at)

    # ------------------------------------------------------------------
    # FAQ / knowledge base
    # ------------------------------------------------------------------

    def add_faq_article(self, article: FaqArticle) -> None:
        """Register a FAQ article (custom tooling)."""
        self.faq_articles[article.id] = article

    def list_faq_articles(
        self, category: str | None = None, language: str = "en"
    ) -> list[FaqArticle]:
        """List FAQ articles, optionally filtered by category and language."""
        result = list(self.faq_articles.values())
        if category is not None:
            result = [a for a in result if a.category == category]
        return [a for a in result if a.language == language]

    def default_faq_articles(self, language: str = "en") -> list[FaqArticle]:
        """Return starter FAQ articles in the given language (templates only)."""
        if language == "es":
            return [
                FaqArticle(
                    id="faq-minecraft-setup",
                    title="Cómo configurar un servidor Minecraft",
                    content=(
                        "1. Compra un plan de juego en la tienda.\n"
                        "2. Espera la provisión automática del servidor.\n"
                        "3. Accede al panel de Pterodactyl desde tu área de cliente.\n"
                        "4. Configura el egg y las variables de inicio."
                    ),
                    category="setup",
                    language="es",
                ),
                FaqArticle(
                    id="faq-discord-bot",
                    title="Montar un bot de Discord",
                    content=(
                        "1. Elige el plan de bot de Discord.\n"
                        "2. Sube tu archivo del bot o usa el gestor de archivos.\n"
                        "3. Configura el token en las variables de entorno."
                    ),
                    category="setup",
                    language="es",
                ),
            ]
        return [
            FaqArticle(
                id="faq-minecraft-setup",
                title="How to set up a Minecraft server",
                content=(
                    "1. Purchase a game plan from the store.\n"
                    "2. Wait for automatic server provisioning.\n"
                    "3. Access the Pterodactyl panel from your client area.\n"
                    "4. Configure the egg and startup variables."
                ),
                category="setup",
                language="en",
            ),
            FaqArticle(
                id="faq-discord-bot",
                title="Hosting a Discord bot",
                content=(
                    "1. Choose the Discord bot plan.\n"
                    "2. Upload your bot file or use the file manager.\n"
                    "3. Configure the token in environment variables."
                ),
                category="setup",
                language="en",
            ),
        ]

    # ------------------------------------------------------------------
    # Legal pages (informational templates, not legal advice)
    # ------------------------------------------------------------------

    def legal_page_template(self, page: str, language: str = "en") -> str:
        """Return an informational legal page template with placeholders.

        Not legal advice. The owner must complete placeholders and review with
        a qualified professional.
        """
        templates = {
            "en": {
                "terms": (
                    "# Terms of Service\n\n"
                    "Effective date: {effective_date}\n\n"
                    "1. Acceptance of terms\nBy using our services you agree to these terms.\n\n"
                    "2. Services provided\n{services_description}\n\n"
                    "3. Payment\nInvoices are due {payment_terms}.\n\n"
                    "4. Suspension and termination\n{suspension_policy}\n\n"
                    "[COMPLETE: Add your jurisdiction, refund policy, and acceptable use rules.]"
                ),
                "privacy": (
                    "# Privacy Policy\n\n"
                    "Effective date: {effective_date}\n\n"
                    "We collect {data_collected} to provide our services.\n\n"
                    "[COMPLETE: Describe data retention, third-party sharing, and user rights.]"
                ),
                "refund": (
                    "# Refund Policy\n\n"
                    "Effective date: {effective_date}\n\n"
                    "{refund_terms}\n\n"
                    "[COMPLETE: State your refund window and conditions.]"
                ),
                "aup": (
                    "# Acceptable Use Policy\n\n"
                    "Effective date: {effective_date}\n\n"
                    "Prohibited uses: {prohibited_uses}\n\n"
                    "[COMPLETE: List crypto-mining, DDoS tools, spam, illegal content.]"
                ),
                "cookie": (
                    "# Cookie Notice\n\n"
                    "This site uses cookies for {cookie_purposes}.\n\n"
                    "[COMPLETE: Link to your cookie settings and consent mechanism.]"
                ),
            },
            "es": {
                "terms": (
                    "# Términos de Servicio\n\n"
                    "Fecha de entrada en vigor: {effective_date}\n\n"
                    "1. Aceptación de los términos\nAl usar nuestros servicios aceptas estos términos.\n\n"
                    "2. Servicios proporcionados\n{services_description}\n\n"
                    "3. Pago\nLas facturas se vencen {payment_terms}.\n\n"
                    "4. Suspensión y terminación\n{suspension_policy}\n\n"
                    "[COMPLETAR: Agrega tu jurisdicción, política de reembolso y reglas de uso aceptable.]"
                ),
                "privacy": (
                    "# Política de Privacidad\n\n"
                    "Fecha de entrada en vigor: {effective_date}\n\n"
                    "Recopilamos {data_collected} para proporcionar nuestros servicios.\n\n"
                    "[COMPLETAR: Describe retención de datos, compartición con terceros y derechos del usuario.]"
                ),
                "refund": (
                    "# Política de Reembolso\n\n"
                    "Fecha de entrada en vigor: {effective_date}\n\n"
                    "{refund_terms}\n\n"
                    "[COMPLETAR: Indica tu ventana y condiciones de reembolso.]"
                ),
                "aup": (
                    "# Política de Uso Aceptable\n\n"
                    "Fecha de entrada en vigor: {effective_date}\n\n"
                    "Usos prohibidos: {prohibited_uses}\n\n"
                    "[COMPLETAR: Lista minería de cripto, herramientas DDoS, spam, contenido ilegal.]"
                ),
                "cookie": (
                    "# Aviso de Cookies\n\n"
                    "Este sitio usa cookies para {cookie_purposes}.\n\n"
                    "[COMPLETAR: Enlaza a tu configuración de cookies y mecanismo de consentimiento.]"
                ),
            },
        }
        lang_templates = templates.get(language, templates["en"])
        if page not in lang_templates:
            raise ValidationError(
                f"Unknown legal page: {page}",
                remediation="Use one of: terms, privacy, refund, aup, cookie.",
            )
        return lang_templates[page]

    # ------------------------------------------------------------------
    # Accessibility checks (advisory)
    # ------------------------------------------------------------------

    def accessibility_checks(self) -> list[AccessibilityCheck]:
        """Return a fixed set of advisory accessibility checks.

        These are guidelines; the actual storefront theme must be audited
        separately with a browser-based tool.
        """
        return [
            AccessibilityCheck(
                check="color_contrast",
                status="needs_review",
                message="Verify text/background contrast meets WCAG 2.1 AA (4.5:1).",
                wcag_reference="WCAG 2.1 - 1.4.3 Contrast (Minimum)",
            ),
            AccessibilityCheck(
                check="keyboard_navigation",
                status="needs_review",
                message="Ensure all interactive elements are reachable via keyboard.",
                wcag_reference="WCAG 2.1 - 2.1.1 Keyboard",
            ),
            AccessibilityCheck(
                check="screen_reader_labels",
                status="needs_review",
                message="Verify form fields and buttons have accessible labels.",
                wcag_reference="WCAG 2.1 - 4.1.2 Name, Role, Value",
            ),
            AccessibilityCheck(
                check="responsive_layout",
                status="needs_review",
                message="Confirm the layout adapts to mobile and tablet viewports.",
                wcag_reference="WCAG 2.1 - 1.3.4 Orientation",
            ),
        ]

    # ------------------------------------------------------------------
    # SEO / sharing audit (advisory)
    # ------------------------------------------------------------------

    def audit_seo(self, page: str, *, markup: str = "") -> SeoAudit:
        """Audit a storefront page for SEO/sharing basics (advisory).

        ``markup`` is the raw HTML to inspect; when empty the audit reports
        what is missing rather than detecting it from a live page.
        """
        has_title = bool(re.search(r"<title[^>]*>.*?</title>", markup or "", re.IGNORECASE | re.DOTALL))
        has_meta_desc = bool(
            re.search(r'<meta[^>]+name=["\']description["\'][^>]*>', markup or "", re.IGNORECASE)
        )
        has_og = bool(re.search(r'<meta[^>]+property=["\']og:', markup or "", re.IGNORECASE))
        issues: list[str] = []
        if not has_title:
            issues.append("Missing <title> element.")
        if not has_meta_desc:
            issues.append("Missing meta description.")
        if not has_og:
            issues.append("Missing Open Graph meta tags.")
        return SeoAudit(
            page=page,
            has_title=has_title,
            has_meta_description=has_meta_desc,
            has_open_graph=has_og,
            has_sitemap_entry=False,  # cannot verify without a sitemap file
            clean_url=page.startswith("/") and "?" not in page,
            issues=issues,
        )

    # ------------------------------------------------------------------
    # Multilingual completeness
    # ------------------------------------------------------------------

    def translation_completeness(
        self, *, reference: str = "en", target: str = "es"
    ) -> dict[str, Any]:
        """Report translation completeness between two language bundles.

        Compares the onboarding/FAQ/legal strings managed by this module.
        """
        ref = self._bundle_for(reference)
        tgt = self._bundle_for(target)
        ref_keys = set(ref)
        tgt_keys = set(tgt)
        return {
            "reference": reference,
            "target": target,
            "reference_key_count": len(ref_keys),
            "target_key_count": len(tgt_keys),
            "missing_keys": sorted(ref_keys - tgt_keys),
            "extra_keys": sorted(tgt_keys - ref_keys),
            "complete": ref_keys == tgt_keys,
        }

    def _bundle_for(self, language: str) -> dict[str, str]:
        bundle: dict[str, str] = {}
        for step_id, title in _ONBOARDING_STEPS:
            bundle[f"onboarding.{step_id}"] = title
        for article in self.default_faq_articles(language):
            bundle[f"faq.{article.id}.title"] = article.title
        for page in ("terms", "privacy", "refund", "aup", "cookie"):
            bundle[f"legal.{page}"] = self.legal_page_template(page, language)
        return bundle

    def summary(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of managed experience resources."""
        return {
            "default_language": self.default_language,
            "canned_replies": len(self.canned_replies),
            "announcements": len(self.announcements),
            "faq_articles": len(self.faq_articles),
            "onboarding_steps": len(_ONBOARDING_STEPS),
            "announcements_active": len(self.active_announcements()),
        }


__all__ = [
    "TicketPriority",
    "TicketDepartment",
    "CannedReply",
    "Announcement",
    "FaqArticle",
    "AccessibilityCheck",
    "SeoAudit",
    "CustomerExperienceManager",
]
