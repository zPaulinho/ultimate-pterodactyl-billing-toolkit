"""Tests for Paymenter store, product and pricing manager (Generation 3, Phase 3e).

Covers product validation, catalog CRUD, sanity checks, margin suggestions,
and JSON/CSV import/export with schema validation (dry-run by default).
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from paymenter.store import (
    BillingCycle,
    CatalogImportExport,
    HostingPlanTemplate,
    Product,
    ProductStatus,
    ProductType,
    PricingSanityIssue,
    PricingSanitySeverity,
    StoreCatalog,
    HOSTING_PLAN_TEMPLATES,
)
from core.exceptions import ValidationError


def _product(**overrides) -> Product:
    base = {
        "slug": "web-starter",
        "name": "Web Starter",
        "base_price": Decimal("9.99"),
        "currency": "USD",
    }
    base.update(overrides)
    return Product(**base)


def test_product_creation_and_validation() -> None:
    p = _product()
    assert p.slug == "web-starter"
    assert p.base_price == Decimal("9.99")
    assert p.status == ProductStatus.active
    assert p.type == ProductType.other
    assert p.monthly_equivalent() == Decimal("9.99")


def test_product_slug_validation_rejects_bad_slugs() -> None:
    with pytest.raises(ValidationError):
        _product(slug="Bad Slug!")
    with pytest.raises(ValidationError):
        _product(slug="a" * 65)
    with pytest.raises(ValidationError):
        _product(slug="123-start")  # must start with letter


def test_product_currency_validation() -> None:
    with pytest.raises(ValidationError):
        _product(currency="usd")  # lowercase rejected
    with pytest.raises(ValidationError):
        _product(currency="US")  # too short
    p = _product(currency="EUR")
    assert p.currency == "EUR"


def test_product_negative_price_rejected() -> None:
    with pytest.raises(ValidationError):
        _product(base_price=Decimal("-5.00"))
    with pytest.raises(ValidationError):
        _product(setup_fee=Decimal("-1.00"))


def test_monthly_equivalent_by_cycle() -> None:
    monthly = _product(billing_cycle=BillingCycle.monthly, base_price=Decimal("10.00"))
    assert monthly.monthly_equivalent() == Decimal("10.00")

    annually = _product(
        billing_cycle=BillingCycle.annually, base_price=Decimal("120.00")
    )
    assert annually.monthly_equivalent() == Decimal("10.00")

    quarterly = _product(
        billing_cycle=BillingCycle.quarterly, base_price=Decimal("30.00")
    )
    assert quarterly.monthly_equivalent() == Decimal("10.00")


def test_catalog_add_duplicate_rejected() -> None:
    catalog = StoreCatalog()
    catalog.add(_product(slug="a", name="A"))
    with pytest.raises(ValidationError, match="Duplicate product slug"):
        catalog.add(_product(slug="a", name="A again"))


def test_catalog_crud_and_listing() -> None:
    catalog = StoreCatalog()
    catalog.add(_product(slug="b", name="B Product"))
    catalog.add(_product(slug="a", name="A Product"))
    catalog.add(_product(slug="c", name="C Product", status=ProductStatus.hidden))

    all_products = catalog.list_products()
    assert [p.slug for p in all_products] == ["a", "b", "c"]
    active = catalog.list_products(status=ProductStatus.active)
    assert [p.slug for p in active] == ["a", "b"]

    updated = catalog.update("a", name="A Renamed", base_price=Decimal("19.99"))
    assert updated.name == "A Renamed"
    assert updated.base_price == Decimal("19.99")

    dup = catalog.duplicate("a", "a-copy", "A Copy")
    assert dup.slug == "a-copy"
    assert catalog.get("a-copy") is not None

    removed = catalog.remove("c")
    assert removed.slug == "c"
    assert catalog.get("c") is None


def test_catalog_bulk_update_status() -> None:
    catalog = StoreCatalog()
    catalog.add(_product(slug="a", name="A"))
    catalog.add(_product(slug="b", name="B"))
    catalog.add(_product(slug="c", name="C"))
    updated = catalog.bulk_update_status(["a", "c"], ProductStatus.hidden)
    assert set(updated) == {"a", "c"}
    assert catalog.get("a").status == ProductStatus.hidden
    assert catalog.get("b").status == ProductStatus.active


def test_sanity_check_currency_mismatch() -> None:
    catalog = StoreCatalog()
    catalog.add(_product(slug="web-usd", name="Web USD", base_price=Decimal("10.00"), currency="USD"))
    catalog.add(_product(slug="web-eur", name="Web EUR", base_price=Decimal("10.00"), currency="EUR"))

    issues = catalog.sanity_check()
    currency = [i for i in issues if i.check == "currency_mismatch"]
    assert len(currency) == 2
    assert currency[0].severity == PricingSanitySeverity.warning


def test_sanity_check_no_issues_for_clean_catalog() -> None:
    catalog = StoreCatalog()
    catalog.add(_product(slug="a", name="A", base_price=Decimal("10.00"), currency="USD"))
    catalog.add(_product(slug="b", name="B", base_price=Decimal("20.00"), currency="USD"))
    issues = catalog.sanity_check()
    errors = [i for i in issues if i.severity == PricingSanitySeverity.error]
    assert errors == []


def test_sanity_check_orphaned_product() -> None:
    catalog = StoreCatalog()
    catalog.add(
        _product(slug="orphan", name="Orphan", status=ProductStatus.draft)
    )
    issues = catalog.sanity_check()
    orphaned = [i for i in issues if i.check == "orphaned_product"]
    assert len(orphaned) == 1
    assert orphaned[0].product_slug == "orphan"


def test_margin_suggestions_read_only() -> None:
    catalog = StoreCatalog()
    catalog.add(_product(slug="a", name="A", base_price=Decimal("10.00"), currency="USD"))
    catalog.add(_product(slug="b", name="B", base_price=Decimal("100.00"), currency="USD", billing_cycle=BillingCycle.annually))

    before = list(catalog.list_products())
    suggestions = catalog.margin_suggestions(node_cost_usd_per_month=Decimal("5.00"))
    after = list(catalog.list_products())
    assert before == after  # read-only: no mutation

    assert len(suggestions) == 2
    a = suggestions[0]
    assert a["slug"] == "a"
    assert a["estimated_margin_percent"] == "50.00"
    b = suggestions[1]
    assert b["slug"] == "b"
    # Annual 100 -> monthly 8.33, cost 5 -> margin positive
    assert b["estimated_margin_percent"] is not None


def test_hosting_plan_templates_known() -> None:
    assert "minecraft_java" in HOSTING_PLAN_TEMPLATES
    tmpl = HOSTING_PLAN_TEMPLATES["minecraft_java"]
    assert tmpl.name == "Minecraft Java Server"
    assert tmpl.product_type == ProductType.game_server
    assert "Minecraft" in tmpl.example_eggs
    assert tmpl.recommended_ram_mb == 4096
    assert tmpl.estimated is True
    defaults = tmpl.to_product_defaults()
    assert defaults["configurable_options"]["memory_mb"] == 4096


def test_export_import_json_roundtrip_dry_run() -> None:
    catalog = StoreCatalog()
    catalog.add(_product(slug="a", name="A", base_price=Decimal("5.00")))
    exporter = CatalogImportExport(catalog)

    json_text = exporter.export_json()
    data = json.loads(json_text)
    assert data["products"][0]["slug"] == "a"

    # Dry run: should not mutate a *different* empty catalog.
    empty = StoreCatalog()
    ext = CatalogImportExport(empty)
    preview = ext.import_json(json_text, dry_run=True, replace=False)
    assert preview["created"] == 1
    assert preview["updated"] == 0
    assert empty.get("a") is None  # not applied in dry run

    # Apply for real.
    preview = ext.import_json(json_text, dry_run=False, replace=False)
    assert preview["created"] == 1
    assert empty.get("a") is not None
    assert empty.get("a").name == "A"


def test_export_import_csv_roundtrip() -> None:
    catalog = StoreCatalog()
    catalog.add(
        _product(
            slug="csv-prod",
            name="CSV Product",
            base_price=Decimal("15.00"),
            currency="EUR",
            billing_cycle=BillingCycle.annually,
        )
    )
    exporter = CatalogImportExport(catalog)
    csv_text = exporter.export_csv()
    assert "csv-prod" in csv_text
    assert "CSV Product" in csv_text
    assert "15.00" in csv_text
    assert "EUR" in csv_text

    empty = StoreCatalog()
    ext = CatalogImportExport(empty)
    preview = ext.import_csv(csv_text, dry_run=False, replace=False)
    assert preview["created"] == 1
    assert empty.get("csv-prod") is not None
    assert empty.get("csv-prod").currency == "EUR"


def test_import_json_schema_validation_errors() -> None:
    empty = StoreCatalog()
    ext = CatalogImportExport(empty)

    # Missing products key.
    with pytest.raises(ValidationError):
        ext.import_json('{"not_products": []}', dry_run=True)

    # Invalid product row (bad slug) should be an error, not a crash.
    bad = json.dumps(
        {"products": [{"slug": "BAD SLUG!", "name": "X", "base_price": "1.00"}]}
    )
    preview = ext.import_json(bad, dry_run=True)
    assert len(preview["errors"]) == 1
    assert preview["created"] == 0


def test_import_csv_missing_columns() -> None:
    empty = StoreCatalog()
    ext = CatalogImportExport(empty)
    bad_csv = "slug,name\nx,y\n"
    with pytest.raises(ValidationError, match="missing required columns"):
        ext.import_csv(bad_csv, dry_run=True)


def test_preview_file_unsupported_type(tmp_path) -> None:
    catalog = StoreCatalog()
    ext = CatalogImportExport(catalog)
    f = tmp_path / "catalog.txt"
    f.write_text("not supported", encoding="utf-8")
    with pytest.raises(ValidationError, match="Unsupported catalog file type"):
        ext.preview_file(f)


def test_severity_enum_values() -> None:
    assert PricingSanitySeverity.error == "error"
    assert PricingSanitySeverity.warning == "warning"
    assert PricingSanitySeverity.info == "info"


def test_all_templates_have_required_fields() -> None:
    for tid, tmpl in HOSTING_PLAN_TEMPLATES.items():
        assert tmpl.template_id == tid
        assert tmpl.name
        assert tmpl.description
        assert tmpl.recommended_ram_mb > 0
        assert tmpl.recommended_disk_gb > 0
        defaults = tmpl.to_product_defaults()
        assert "template_id" in defaults["metadata"]