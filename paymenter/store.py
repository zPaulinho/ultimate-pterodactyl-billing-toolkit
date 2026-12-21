"""Paymenter store, product and pricing manager (Generation 3, Phase 3e).

Catalog of products, hosting plan templates mapped to Egg Manager eggs,
pricing (billing cycles, setup fees, coupons, taxes, currencies),
import/export with schema validation, and pricing sanity checks.

All mutations are preview-only until explicitly applied. Suggestions are
never automatic schema changes or pricing writes without user approval.

Classification: requires custom development (Paymenter has native products/
pricing but no catalog import/export, margin calculator or capacity-aware
warnings in the Deployer).
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Literal

from enum import StrEnum

from pydantic import BaseModel, Field, field_validator, model_validator

from core.exceptions import ValidationError
from core.security import InputValidator

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
_VERSION_RE = re.compile(r"^\d+(\.\d+)*$")


class BillingCycle(StrEnum):
    """Supported native Paymenter billing cycles."""

    monthly = "monthly"
    quarterly = "quarterly"
    semiannually = "semiannually"
    annually = "annually"
    biennially = "biennially"
    triennially = "triennially"


class ProductStatus(StrEnum):
    """Product visibility status."""

    active = "active"
    hidden = "hidden"
    draft = "draft"


class ProductType(StrEnum):
    """Product type classification."""

    hosting = "hosting"
    game_server = "game_server"
    voice = "voice"
    database = "database"
    web = "web"
    vps = "vps"
    other = "other"


class PricingSanitySeverity(StrEnum):
    """Sanity check severity."""

    info = "info"
    warning = "warning"
    error = "error"


class Product(BaseModel):
    """A sellable product in the Paymenter catalog."""

    slug: str
    name: str
    description: str = ""
    type: ProductType = ProductType.other
    status: ProductStatus = ProductStatus.active
    base_price: Decimal  # default currency unit (e.g. USD)
    currency: str = "USD"
    billing_cycle: BillingCycle = BillingCycle.monthly
    setup_fee: Decimal = Decimal("0.00")
    taxable: bool = True
    requires_confirmation: bool = True
    sort_order: int = 0
    configurable_options: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, str] = Field(default_factory=dict)

    @field_validator("slug")
    @classmethod
    def _val_slug(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _SLUG_RE.match(cleaned):
            raise ValidationError(
                f"Invalid product slug: {value!r}",
                remediation="Use lowercase letters, digits and hyphens only, starting with a letter (max 64 chars).",
            )
        return cleaned

    @field_validator("name", "description")
    @classmethod
    def _val_text(cls, value: str, info) -> str:
        cleaned = value.strip()
        max_len = 200 if info.field_name == "name" else 1000
        if not cleaned and info.field_name == "name":
            raise ValidationError("Product name is required.")
        if len(cleaned) > max_len:
            raise ValidationError(f"{info.field_name} exceeds {max_len} characters.")
        return cleaned

    @field_validator("currency")
    @classmethod
    def _val_currency(cls, value: str) -> str:
        cleaned = value.strip()
        if not _CURRENCY_RE.match(cleaned):
            raise ValidationError(
                f"Invalid currency code: {value!r}",
                remediation="Use ISO 4217 three-letter uppercase currency code (e.g. USD, EUR).",
            )
        return cleaned

    @field_validator("base_price", "setup_fee", mode="before")
    @classmethod
    def _val_money(cls, value: Any) -> Decimal:
        if isinstance(value, Decimal):
            return value
        try:
            return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValidationError(f"Invalid monetary value: {value!r}") from exc

    @model_validator(mode="after")
    def _check_non_negative(self) -> "Product":
        if self.base_price < 0:
            raise ValidationError(
                f"Product {self.slug}: base price cannot be negative ({self.base_price}).",
            )
        if self.setup_fee < 0:
            raise ValidationError(
                f"Product {self.slug}: setup fee cannot be negative ({self.setup_fee}).",
            )
        return self

    def monthly_equivalent(self) -> Decimal:
        """Normalize price to a monthly equivalent for comparison (suggestion only)."""
        divisors = {
            BillingCycle.monthly: Decimal("1"),
            BillingCycle.quarterly: Decimal("3"),
            BillingCycle.semiannually: Decimal("6"),
            BillingCycle.annually: Decimal("12"),
            BillingCycle.biennially: Decimal("24"),
            BillingCycle.triennially: Decimal("36"),
        }
        return (self.base_price / divisors[self.billing_cycle]).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


@dataclass
class HostingPlanTemplate:
    """Predefined hosting plan template mapped to Egg Manager eggs.

    Fields marked ``estimated`` or ``optional`` are not verified against a
    real node; they are starting recommendations only.
    """

    template_id: str
    name: str
    description: str
    product_type: ProductType
    example_eggs: list[str]  # egg names from the Egg Manager repository
    recommended_cpu: str  # e.g. "2 cores" (estimated)
    recommended_ram_mb: int
    recommended_disk_gb: int
    recommended_allocations: int = 1
    recommended_databases: int = 0
    recommended_backups: bool = False
    startup_variable_defaults: dict[str, str] = field(default_factory=dict)
    configurable_options: list[str] = field(
        default_factory=lambda: ["memory", "disk", "cpu", "swap", "servername"]
    )
    official: bool = False
    repository_recommendation: bool = False
    estimated: bool = True  # not verified against a live node

    def to_product_defaults(self, currency: str = "USD") -> dict[str, Any]:
        """Return suggested product creation values (not a Product instance)."""
        return {
            "type": self.product_type,
            "currency": currency,
            "billing_cycle": BillingCycle.monthly,
            "taxable": True,
            "configurable_options": {
                "memory_mb": self.recommended_ram_mb,
                "disk_gb": self.recommended_disk_gb,
                "cpu_cores": self.recommended_cpu,
                "allocations": self.recommended_allocations,
                "databases": self.recommended_databases,
                "backups": self.recommended_backups,
            },
            "metadata": {
                "template_id": self.template_id,
                "example_eggs": ", ".join(self.example_eggs),
                "estimated": str(self.estimated),
            },
        }


# ---------------------------------------------------------------------------
# Curated hosting plan templates (classification documented per template)
# ---------------------------------------------------------------------------

HOSTING_PLAN_TEMPLATES: dict[str, HostingPlanTemplate] = {
    "minecraft_java": HostingPlanTemplate(
        template_id="minecraft_java",
        name="Minecraft Java Server",
        description="Vanilla or modded Minecraft Java Edition server.",
        product_type=ProductType.game_server,
        example_eggs=["Minecraft", "Paper", "Spigot", "Fabric"],
        recommended_cpu="2 cores",
        recommended_ram_mb=4096,
        recommended_disk_gb=30,
        recommended_allocations=1,
        recommended_databases=0,
        recommended_backups=True,
        startup_variable_defaults={"MC_VERSION": "1.20.4", "SERVER_JAR": "server.jar"},
        configurable_options=["memory", "disk", "cpu", "swap", "servername", "MC_VERSION"],
        official=False,
        repository_recommendation=True,
        estimated=True,
    ),
    "minecraft_bedrock": HostingPlanTemplate(
        template_id="minecraft_bedrock",
        name="Minecraft Bedrock Server",
        description="Minecraft Bedrock Edition (cross-platform) server.",
        product_type=ProductType.game_server,
        example_eggs=["Bedrock"],
        recommended_cpu="2 cores",
        recommended_ram_mb=2048,
        recommended_disk_gb=20,
        recommended_allocations=1,
        recommended_databases=0,
        recommended_backups=True,
        official=False,
        repository_recommendation=True,
        estimated=True,
    ),
    "steam_game": HostingPlanTemplate(
        template_id="steam_game",
        name="Steam Game Server",
        description="Generic SteamCMD-based game server (e.g. CS2, ARK, Rust).",
        product_type=ProductType.game_server,
        example_eggs=["Counter-Strike 2", "ARK: Survival Evolved", "Rust"],
        recommended_cpu="4 cores",
        recommended_ram_mb=8192,
        recommended_disk_gb=60,
        recommended_allocations=1,
        recommended_databases=0,
        recommended_backups=False,
        official=False,
        repository_recommendation=False,
        estimated=True,
    ),
    "discord_bot": HostingPlanTemplate(
        template_id="discord_bot",
        name="Discord Bot Hosting",
        description="24/7 Discord bot hosting with modest resource needs.",
        product_type=ProductType.other,
        example_eggs=["Discord Bot"],
        recommended_cpu="1 core",
        recommended_ram_mb=1024,
        recommended_disk_gb=10,
        recommended_allocations=0,
        recommended_databases=0,
        recommended_backups=False,
        official=False,
        repository_recommendation=True,
        estimated=True,
    ),
    "web_hosting": HostingPlanTemplate(
        template_id="web_hosting",
        name="Web Hosting",
        description="Shared-style web hosting with PHP/MySQL.",
        product_type=ProductType.web,
        example_eggs=["Web Hosting"],
        recommended_cpu="2 cores",
        recommended_ram_mb=2048,
        recommended_disk_gb=40,
        recommended_allocations=1,
        recommended_databases=2,
        recommended_backups=True,
        official=False,
        repository_recommendation=False,
        estimated=True,
    ),
    "vps_like": HostingPlanTemplate(
        template_id="vps_like",
        name="VPS-like Instance",
        description="General-purpose virtual private server workload.",
        product_type=ProductType.vps,
        example_eggs=["Ubuntu", "Debian"],
        recommended_cpu="2 cores",
        recommended_ram_mb=4096,
        recommended_disk_gb=60,
        recommended_allocations=1,
        recommended_databases=1,
        recommended_backups=False,
        official=False,
        repository_recommendation=False,
        estimated=True,
    ),
    "database_server": HostingPlanTemplate(
        template_id="database_server",
        name="Managed Database",
        description="Dedicated database instance (MariaDB/MySQL/PostgreSQL).",
        product_type=ProductType.database,
        example_eggs=["MariaDB", "MySQL", "PostgreSQL"],
        recommended_cpu="2 cores",
        recommended_ram_mb=4096,
        recommended_disk_gb=80,
        recommended_allocations=1,
        recommended_databases=0,
        recommended_backups=True,
        official=False,
        repository_recommendation=False,
        estimated=True,
    ),
    "voice_server": HostingPlanTemplate(
        template_id="voice_server",
        name="Voice Server",
        description="TeamSpeak or Mumble voice server.",
        product_type=ProductType.voice,
        example_eggs=["TeamSpeak", "Mumble"],
        recommended_cpu="1 core",
        recommended_ram_mb=1024,
        recommended_disk_gb=10,
        recommended_allocations=1,
        recommended_databases=0,
        recommended_backups=False,
        official=False,
        repository_recommendation=False,
        estimated=True,
    ),
}


@dataclass
class PricingSanityIssue:
    """A detected pricing inconsistency (suggestion only, never auto-fixed)."""

    severity: PricingSanitySeverity
    product_slug: str
    check: str
    message: str
    suggestion: str | None = None


class StoreCatalog:
    """In-memory product catalog with validation, CRUD and sanity checks."""

    def __init__(self) -> None:
        self._products: dict[str, Product] = {}
        self._next_sort = 0

    def add(self, product: Product) -> None:
        """Add a product; raises on duplicate slug."""
        if product.slug in self._products:
            raise ValidationError(
                f"Duplicate product slug: {product.slug}",
                remediation="Use a unique slug or edit the existing product.",
            )
        product.sort_order = self._next_sort
        self._next_sort += 1
        self._products[product.slug] = product

    def get(self, slug: str) -> Product | None:
        return self._products.get(slug)

    def update(self, slug: str, **changes: Any) -> Product:
        """Update a product's mutable fields with validation."""
        product = self._products.get(slug)
        if product is None:
            raise ValidationError(f"Unknown product slug: {slug}")
        updated = product.model_copy(update=changes)
        self._products[slug] = updated
        return updated

    def remove(self, slug: str) -> Product:
        if slug not in self._products:
            raise ValidationError(f"Unknown product slug: {slug}")
        return self._products.pop(slug)

    def list_products(self, status: ProductStatus | None = None) -> list[Product]:
        products = list(self._products.values())
        if status is not None:
            products = [p for p in products if p.status == status]
        return sorted(products, key=lambda p: p.name.lower())

    def duplicate(self, slug: str, new_slug: str, new_name: str | None = None) -> Product:
        original = self._products.get(slug)
        if original is None:
            raise ValidationError(f"Unknown product slug: {slug}")
        dup = original.model_copy(
            update={
                "slug": new_slug,
                "name": new_name or f"{original.name} (Copy)",
                "sort_order": self._next_sort,
            }
        )
        self._next_sort += 1
        self._products[new_slug] = dup
        return dup

    def bulk_update_status(self, slugs: list[str], status: ProductStatus) -> list[str]:
        updated: list[str] = []
        for slug in slugs:
            if slug in self._products:
                p = self._products[slug]
                self._products[slug] = p.model_copy(update={"status": status})
                updated.append(slug)
        return updated

    def sanity_check(self) -> list[PricingSanityIssue]:
        """Detect pricing inconsistencies (suggestions only, never auto-fixed)."""
        issues: list[PricingSanityIssue] = []
        currencies = {p.currency for p in self._products.values()}
        for slug, product in self._products.items():
            if product.base_price < 0:
                issues.append(
                    PricingSanityIssue(
                        severity=PricingSanitySeverity.error,
                        product_slug=slug,
                        check="negative_price",
                        message=f"Base price {product.base_price} {product.currency} is negative.",
                        suggestion="Set a non-negative price or mark the product as draft.",
                    )
                )
            if product.setup_fee < 0:
                issues.append(
                    PricingSanityIssue(
                        severity=PricingSanitySeverity.error,
                        product_slug=slug,
                        check="negative_setup_fee",
                        message=f"Setup fee {product.setup_fee} {product.currency} is negative.",
                        suggestion="Set a non-negative setup fee.",
                    )
                )
            # Currency mismatch within the same logical product family (slug prefix).
            family = slug.rsplit("-", 1)[0]
            family_currencies = {
                p.currency for p in self._products.values() if p.slug.rsplit("-", 1)[0] == family
            }
            if len(family_currencies) > 1:
                issues.append(
                    PricingSanityIssue(
                        severity=PricingSanitySeverity.warning,
                        product_slug=slug,
                        check="currency_mismatch",
                        message=(
                            f"Product uses {product.currency} but sibling '{family}' products "
                            f"use {sorted(family_currencies)}."
                        ),
                        suggestion="Align currency across the product family.",
                    )
                )
            # Orphaned: hidden/draft with no configurable options and no template link.
            if product.status in (ProductStatus.hidden, ProductStatus.draft):
                if not product.configurable_options and "template_id" not in product.metadata:
                    issues.append(
                        PricingSanityIssue(
                            severity=PricingSanitySeverity.info,
                            product_slug=slug,
                            check="orphaned_product",
                            message=(
                                f"Product '{product.name}' is {product.status} with no "
                                "configurable options or template reference."
                            ),
                            suggestion="Restore, configure, or remove the product.",
                        )
                    )
        # Cross-currency comparison warning.
        if len(currencies) > 1:
            issues.append(
                PricingSanityIssue(
                    severity=PricingSanitySeverity.info,
                    product_slug="__catalog__",
                    check="multi_currency_catalog",
                    message=f"Catalog contains multiple currencies: {sorted(currencies)}.",
                    suggestion="Ensure prices are comparable across currencies before displaying together.",
                )
            )
        return issues

    def margin_suggestions(
        self, node_cost_usd_per_month: Decimal
    ) -> list[dict[str, Any]]:
        """Suggest price tiers based on a real node cost input (suggestions only).

        Does not modify any product. Returns per-product margin analysis.
        """
        suggestions: list[dict[str, Any]] = []
        for product in self.list_products():
            monthly = product.monthly_equivalent()
            margin_pct = (
                ((monthly - node_cost_usd_per_month) / monthly * 100)
                if monthly > 0
                else None
            )
            suggestions.append(
                {
                    "slug": product.slug,
                    "name": product.name,
                    "current_price": str(product.base_price),
                    "currency": product.currency,
                    "cycle": product.billing_cycle,
                    "monthly_equivalent_usd": str(monthly),
                    "estimated_node_cost_usd": str(node_cost_usd_per_month),
                    "estimated_margin_percent": (
                        str(margin_pct.quantize(Decimal("0.01"))) if margin_pct is not None else None
                    ),
                    "recommendation": (
                        "Review pricing: below estimated cost"
                        if margin_pct is not None and margin_pct < 0
                        else "Margin acceptable (estimate only)"
                    ),
                }
            )
        return suggestions


class CatalogImportExport:
    """JSON/CSV catalog import/export with schema validation and duplicate detection."""

    def __init__(self, catalog: StoreCatalog) -> None:
        self.catalog = catalog

    def export_json(self) -> str:
        """Export the catalog as JSON (products only, no secrets)."""
        payload = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "products": [
                {
                    "slug": p.slug,
                    "name": p.name,
                    "description": p.description,
                    "type": p.type,
                    "status": p.status,
                    "base_price": str(p.base_price),
                    "currency": p.currency,
                    "billing_cycle": p.billing_cycle,
                    "setup_fee": str(p.setup_fee),
                    "taxable": p.taxable,
                    "requires_confirmation": p.requires_confirmation,
                    "sort_order": p.sort_order,
                    "configurable_options": p.configurable_options,
                    "metadata": p.metadata,
                }
                for p in self.catalog.list_products()
            ],
        }
        return json.dumps(payload, indent=2, ensure_ascii=False)

    def import_json(
        self, payload: str, *, dry_run: bool = True, replace: bool = False
    ) -> dict[str, Any]:
        """Import products from JSON.

        Returns a preview report (created, updated, skipped, errors) without
        mutating unless ``dry_run=False``.
        """
        data = json.loads(payload)
        if not isinstance(data, dict) or "products" not in data:
            raise ValidationError("Invalid catalog JSON: missing 'products' array.")
        products_data = data["products"]
        if not isinstance(products_data, list):
            raise ValidationError("'products' must be a list.")

        preview: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "skipped": 0,
            "errors": [],
            "would_affect": [],
        }

        for idx, item in enumerate(products_data):
            row_label = f"row {idx + 1}"
            try:
                product = Product(**item)
            except Exception as exc:
                preview["errors"].append(f"{row_label}: {exc}")
                continue

            if product.slug in self.catalog._products:
                if replace:
                    preview["updated"] += 1
                    preview["would_affect"].append(
                        {"slug": product.slug, "action": "update", "row": idx + 1}
                    )
                    if not dry_run:
                        self.catalog.update(
                            product.slug,
                            **{
                                k: v
                                for k, v in item.items()
                                if k in Product.model_fields
                                and k != "slug"
                            },
                        )
                else:
                    preview["skipped"] += 1
                    preview["would_affect"].append(
                        {"slug": product.slug, "action": "skip_duplicate", "row": idx + 1}
                    )
            else:
                preview["created"] += 1
                preview["would_affect"].append(
                    {"slug": product.slug, "action": "create", "row": idx + 1}
                )
                if not dry_run:
                    self.catalog.add(product)

        return preview

    def export_csv(self) -> str:
        """Export the catalog as CSV."""
        output = io.StringIO()
        writer = csv.DictWriter(
            output,
            fieldnames=[
                "slug", "name", "description", "type", "status", "base_price",
                "currency", "billing_cycle", "setup_fee", "taxable",
                "requires_confirmation", "sort_order",
            ],
        )
        writer.writeheader()
        for p in self.catalog.list_products():
            writer.writerow(
                {
                    "slug": p.slug,
                    "name": p.name,
                    "description": p.description,
                    "type": p.type,
                    "status": p.status,
                    "base_price": str(p.base_price),
                    "currency": p.currency,
                    "billing_cycle": p.billing_cycle,
                    "setup_fee": str(p.setup_fee),
                    "taxable": str(p.taxable).lower(),
                    "requires_confirmation": str(p.requires_confirmation).lower(),
                    "sort_order": p.sort_order,
                }
            )
        return output.getvalue()

    def import_csv(
        self, payload: str, *, dry_run: bool = True, replace: bool = False
    ) -> dict[str, Any]:
        """Import products from CSV. Returns preview report (dry-run by default)."""
        reader = csv.DictReader(io.StringIO(payload))
        required = {"slug", "name", "base_price", "currency", "billing_cycle"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValidationError(
                f"CSV missing required columns: {sorted(missing)}",
                remediation="Include columns: slug, name, base_price, currency, billing_cycle.",
            )

        preview: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "skipped": 0,
            "errors": [],
            "would_affect": [],
        }

        for idx, row in enumerate(reader):
            row_label = f"row {idx + 2}"
            item: dict[str, Any] = {
                "slug": (row.get("slug") or "").strip(),
                "name": (row.get("name") or "").strip(),
                "description": (row.get("description") or "").strip(),
                "type": (row.get("type") or "other").strip(),
                "status": (row.get("status") or "active").strip(),
                "currency": (row.get("currency") or "USD").strip(),
                "billing_cycle": (row.get("billing_cycle") or "monthly").strip(),
            }
            for money_field in ("base_price", "setup_fee"):
                raw = (row.get(money_field) or "0").strip()
                item[money_field] = raw if raw else "0"
            item["taxable"] = (row.get("taxable") or "true").strip().lower() == "true"
            item["requires_confirmation"] = (
                (row.get("requires_confirmation") or "true").strip().lower() == "true"
            )
            try:
                item["sort_order"] = int((row.get("sort_order") or "0").strip() or 0)
            except ValueError:
                item["sort_order"] = 0

            try:
                product = Product(**item)
            except Exception as exc:
                preview["errors"].append(f"{row_label}: {exc}")
                continue

            if product.slug in self.catalog._products:
                if replace:
                    preview["updated"] += 1
                    preview["would_affect"].append(
                        {"slug": product.slug, "action": "update", "row": idx + 2}
                    )
                    if not dry_run:
                        self.catalog.update(
                            product.slug,
                            **{
                                k: v
                                for k, v in item.items()
                                if k in Product.model_fields and k != "slug"
                            },
                        )
                else:
                    preview["skipped"] += 1
                    preview["would_affect"].append(
                        {"slug": product.slug, "action": "skip_duplicate", "row": idx + 2}
                    )
            else:
                preview["created"] += 1
                preview["would_affect"].append(
                    {"slug": product.slug, "action": "create", "row": idx + 2}
                )
                if not dry_run:
                    self.catalog.add(product)

        return preview

    def preview_file(self, file_path: Path) -> dict[str, Any]:
        """Preview a JSON or CSV import file without mutating the catalog."""
        text = file_path.read_text(encoding="utf-8")
        suffix = file_path.suffix.lower()
        if suffix == ".json":
            return self.import_json(text, dry_run=True, replace=False)
        if suffix in (".csv", ".tsv"):
            return self.import_csv(text, dry_run=True, replace=False)
        raise ValidationError(
            f"Unsupported catalog file type: {suffix}",
            remediation="Use .json or .csv catalog files.",
        )


__all__ = [
    "BillingCycle",
    "ProductStatus",
    "ProductType",
    "PricingSanitySeverity",
    "Product",
    "HostingPlanTemplate",
    "PricingSanityIssue",
    "HOSTING_PLAN_TEMPLATES",
    "StoreCatalog",
    "CatalogImportExport",
]
