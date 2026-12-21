"""Beginner (guided) interface mode.

Provides simplification helpers only: menus, explanations, wizard steps,
friendly error messages, curated egg browsing, and color-only theme setup.
It never bypasses the approval/validation rules enforced by the underlying
Egg Manager, Theme Studio, or Layout Manager.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.configuration_manager import LocalizationManager
from core.exceptions import HostingDeployerError
from eggs.browser import EggBrowser, EggFilter, EggSummary
from eggs.importer import EggImporter, ImportResult
from themes.studio import ThemeStudio
from themes.studio.models import ColorScheme, Theme

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_LANGUAGES_DIR = _PROJECT_ROOT / "resources" / "languages"

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DOMAIN_RE = re.compile(r"^(localhost|[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*)$")

MENU_ITEMS = (
    "guided_setup",
    "quick_install",
    "eggs",
    "themes",
    "diagnostics",
    "exit",
)

EXPLAINABLE_SETTINGS = (
    "host",
    "domain",
    "admin_email",
    "database",
    "smtp",
    "docker",
    "theme",
    "egg",
    "backup",
    "dry_run",
    "ssl",
    "timezone",
)

# Curated category filters mirroring the official egg repositories' categories.
CURATED_FILTERS = (
    ("games", "Games", None),
    ("minecraft", "Games", "Minecraft"),
    ("steam_games", "Games", "Steam Games"),
    ("other_games", "Games", "Other Games"),
    ("applications", "Applications", None),
    ("discord_bots", "Applications", "Discord Bots"),
    ("databases", "Applications", "Databases"),
    ("voice", "Applications", "Voice"),
    ("web_apps", "Applications", "Web Apps"),
    ("programming", "Applications", "Programming"),
)

# Product wizards: (step id, default, required, validator)
_WIZARD_DEFS: Dict[str, List[tuple[str, Any, bool, Optional[str]]]] = {
    "pterodactyl_v1": [
        ("target_host", "local", True, "host"),
        ("domain", "", True, "domain"),
        ("admin_email", "", True, "email"),
        ("database", "pterodactyl", True, None),
        ("smtp", "", False, "email"),
    ],
    "pterodactyl_v2": [
        ("target_host", "local", True, "host"),
        ("domain", "", True, "domain"),
        ("admin_email", "", True, "email"),
        ("database", "pterodactyl", True, None),
        ("smtp", "", False, "email"),
    ],
    "paymenter": [
        ("domain", "", True, "domain"),
        ("company_name", "Paymenter", True, None),
        ("timezone", "UTC", True, None),
        ("admin_email", "", True, "email"),
        ("database", "paymenter", True, None),
    ],
}


@dataclass
class WizardStep:
    """A single guided wizard step with explanation and safe default."""

    id: str
    title: str
    description: str
    prompt: str
    default: Any = ""
    required: bool = True
    validator: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "prompt": self.prompt,
            "default": self.default,
            "required": self.required,
            "validator": self.validator,
        }


class GuidedMode:
    """Beginner-mode view helpers built on the shared Generation 2 modules."""

    def __init__(
        self,
        i18n: Optional[LocalizationManager] = None,
        theme_studio: Optional[ThemeStudio] = None,
    ) -> None:
        self.i18n = i18n or LocalizationManager(_LANGUAGES_DIR, "en")
        self.theme_studio = theme_studio or ThemeStudio()

    # -- i18n helpers ------------------------------------------------------
    def _t(self, key: str, **kwargs: Any) -> str:
        return self.i18n.t(key, **kwargs)

    # -- simplified menu ---------------------------------------------------
    def get_menu(self) -> List[Dict[str, str]]:
        """Return the reduced beginner menu."""
        return [
            {"id": item_id, "label": self._t(f"mode.beginner.menu.{item_id}")}
            for item_id in MENU_ITEMS
        ]

    # -- explanations ------------------------------------------------------
    def explain(self, setting: str) -> str:
        """Return a plain-language 'What this does' explanation."""
        if setting in EXPLAINABLE_SETTINGS:
            return self._t(f"mode.beginner.explain.{setting}")
        return self._t("mode.beginner.explain.unknown")

    def explain_all(self, settings: Optional[List[str]] = None) -> Dict[str, str]:
        """Return explanations for selected (or all known) settings."""
        keys = settings if settings is not None else list(EXPLAINABLE_SETTINGS)
        return {key: self.explain(key) for key in keys}

    # -- wizards -----------------------------------------------------------
    def wizard_steps(self, product: str) -> List[WizardStep]:
        """Return the localized guided wizard for a supported product."""
        key = (product or "").strip().lower()
        definitions = _WIZARD_DEFS.get(key)
        if definitions is None:
            raise ValueError(f"Unsupported product for guided wizard: {product!r}")
        steps: List[WizardStep] = []
        for step_id, default, required, validator in definitions:
            prefix = f"mode.beginner.wizard.steps.{step_id}"
            steps.append(
                WizardStep(
                    id=step_id,
                    title=self._t(f"{prefix}.title"),
                    description=self._t(f"{prefix}.description"),
                    prompt=self._t(f"{prefix}.prompt"),
                    default=default,
                    required=required,
                    validator=validator,
                )
            )
        return steps

    def recommended_defaults(self, product: str) -> Dict[str, Any]:
        """Return recommended defaults for a product wizard."""
        return {step.id: step.default for step in self.wizard_steps(product)}

    def validate_wizard_input(self, product: str, answers: Dict[str, Any]) -> Dict[str, Any]:
        """Validate wizard answers and return errors plus cleaned values."""
        answers = answers if isinstance(answers, dict) else {}
        steps = self.wizard_steps(product)
        errors: List[Dict[str, str]] = []
        values: Dict[str, Any] = {}
        for step in steps:
            raw = answers.get(step.id, step.default)
            value = raw.strip() if isinstance(raw, str) else raw
            values[step.id] = value
            if step.required and (value is None or value == ""):
                errors.append({"field": step.id, "message": self._t("mode.beginner.wizard.errors.required")})
                continue
            if value in (None, ""):
                continue
            if step.validator == "email" and not _EMAIL_RE.match(str(value)):
                errors.append({"field": step.id, "message": self._t("mode.beginner.wizard.errors.invalid_email")})
            elif step.validator == "domain" and not _DOMAIN_RE.match(str(value)):
                errors.append({"field": step.id, "message": self._t("mode.beginner.wizard.errors.invalid_domain")})
            elif step.validator == "host" and not (_DOMAIN_RE.match(str(value)) or _is_ip(str(value))):
                errors.append({"field": step.id, "message": self._t("mode.beginner.wizard.errors.invalid_host")})
        return {"valid": not errors, "errors": errors, "values": values}

    # -- friendly errors ---------------------------------------------------
    def friendly_error(self, error: BaseException | str) -> str:
        """Format an error as 'what happened + how to fix' without tracebacks."""
        if isinstance(error, HostingDeployerError):
            problem = error.message
            fix = error.remediation
        elif isinstance(error, BaseException):
            problem = str(error) or self._t("mode.beginner.error.unknown")
            fix = getattr(error, "remediation", None)
        else:
            problem = str(error) or self._t("mode.beginner.error.unknown")
            fix = None
        problem = " ".join(str(problem).split())[:500]
        fix = fix or self._t("mode.beginner.error.default_fix")
        return (
            f"{self._t('mode.beginner.error.what_happened')}: {problem}\n"
            f"{self._t('mode.beginner.error.how_to_fix')}: {fix}"
        )

    # -- curated eggs ------------------------------------------------------
    def curated_filters(self) -> List[Dict[str, Any]]:
        """Return the curated category/subcategory filters."""
        results: List[Dict[str, Any]] = []
        for filter_id, category, subcategory in CURATED_FILTERS:
            results.append(
                {
                    "id": filter_id,
                    "label": self._t(f"mode.beginner.eggs.categories.{filter_id}"),
                    "category": category,
                    "subcategory": subcategory,
                }
            )
        return results

    def browse_curated(
        self,
        browser: EggBrowser,
        filter_id: Optional[str] = None,
        query: str = "",
        limit: int = 10,
    ) -> List[EggSummary]:
        """Search the official repository using one of the curated filters."""
        selected = None
        if filter_id:
            selected = next((f for f in CURATED_FILTERS if f[0] == filter_id), None)
            if selected is None:
                raise ValueError(f"Unknown curated filter: {filter_id!r}")
        category = selected[1] if selected else None
        subcategory = selected[2] if selected else None
        egg_filter = EggFilter(query=query, category=category, subcategory=subcategory, limit=limit)
        return browser.search(egg_filter)

    def import_egg(
        self,
        importer: EggImporter,
        egg_name: str,
        category: Optional[str] = None,
        nest_id: Optional[int] = None,
        force: bool = False,
    ) -> ImportResult:
        """Import an egg through the secure importer (approval still required)."""
        name = (egg_name or "").strip()
        if not name:
            return ImportResult(success=False, egg_name=egg_name or "", message=self._t("mode.beginner.eggs.name_required"))
        try:
            return importer.import_from_repository(name, category=category, nest_id=nest_id, force=force)
        except Exception as exc:  # keep beginner users away from stack traces
            logger.warning("Guided egg import failed: %s", exc)
            return ImportResult(success=False, egg_name=name, message=self.friendly_error(exc))

    def describe_import_result(self, result: ImportResult) -> str:
        """Return a friendly one-line result message."""
        if result.success:
            return self._t("mode.beginner.eggs.import_success", name=result.egg_name)
        return self._t("mode.beginner.eggs.import_failed", reason=result.message or self._t("mode.beginner.error.unknown"))

    # -- guided themes -----------------------------------------------------
    def preview_theme_color(self, primary_color: str) -> Dict[str, Any]:
        """Preview a single chosen color (accessibility + conversions)."""
        color = _normalize_hex(primary_color)
        return self.theme_studio.color_customizer.preview_color(color)

    def guided_theme_install(
        self,
        name: str,
        primary_color: str,
        base_theme_id: Optional[str] = None,
        install: bool = False,
    ) -> Theme:
        """Create a theme by choosing one color only (no CSS input)."""
        color = _normalize_hex(primary_color)
        theme_name = (name or "").strip()
        if not theme_name:
            raise ValueError(self._t("mode.beginner.themes.name_required"))
        theme = self.theme_studio.create_custom_theme(theme_name, base_theme_id=base_theme_id)
        theme = self.theme_studio.color_customizer.apply(theme, ColorScheme(primary=color, accent=color))
        if install and not self.theme_studio.save_theme(theme, overwrite=False):
            raise RuntimeError(self._t("mode.beginner.themes.install_failed", name=theme.metadata.name))
        return theme


def _normalize_hex(color: str) -> str:
    if not isinstance(color, str):
        raise ValueError("Color must be a hex string such as #3b82f6")
    match = _HEX_RE.match(color.strip())
    if not match:
        raise ValueError(f"Invalid hex color: {color!r}")
    value = match.group(1)
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    return f"#{value.lower()}"


def _is_ip(value: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False
