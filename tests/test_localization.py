"""Tests for Generation 2 Phase 9 — EN/ES localization validation and parity."""

from __future__ import annotations

from pathlib import Path

import yaml

from core.configuration_manager import LocalizationManager
from localization import (
    find_missing_keys,
    flatten_keys,
    validate_language_directory,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
LANG_DIR = ROOT_DIR / "resources" / "languages"

REQUIRED_GEN2_KEYS = (
    "mode.beginner.name",
    "mode.beginner.description",
    "mode.beginner.menu.guided_setup",
    "mode.beginner.menu.quick_install",
    "mode.beginner.menu.eggs",
    "mode.beginner.menu.themes",
    "mode.beginner.menu.diagnostics",
    "mode.beginner.menu.exit",
    "mode.beginner.explain.host",
    "mode.beginner.explain.domain",
    "mode.beginner.explain.admin_email",
    "mode.beginner.explain.database",
    "mode.beginner.explain.smtp",
    "mode.beginner.explain.docker",
    "mode.beginner.explain.theme",
    "mode.beginner.explain.egg",
    "mode.beginner.explain.backup",
    "mode.beginner.explain.dry_run",
    "mode.beginner.explain.ssl",
    "mode.beginner.explain.timezone",
    "mode.beginner.explain.unknown",
    "mode.beginner.wizard.steps.target_host.title",
    "mode.beginner.wizard.steps.domain.description",
    "mode.beginner.wizard.steps.admin_email.prompt",
    "mode.beginner.wizard.errors.required",
    "mode.beginner.error.what_happened",
    "mode.beginner.error.how_to_fix",
    "mode.beginner.eggs.categories.minecraft",
    "mode.beginner.themes.install_failed",
    "mode.advanced.name",
    "mode.advanced.description",
    "mode.advanced.menu.full_config",
    "mode.advanced.menu.networking",
    "mode.advanced.menu.performance",
    "mode.advanced.sections.networking",
    "mode.advanced.error.cause",
    "layout.profiles.beginner.title",
    "layout.profiles.advanced.description",
    "layout.profiles.minimal.target_user",
    "layout.profiles.administrator.description",
    "layout.profiles.custom.title",
)


def _load(locale: str) -> dict:
    return yaml.safe_load((LANG_DIR / f"{locale}.yaml").read_text(encoding="utf-8"))


def test_language_bundles_have_full_parity():
    result = validate_language_directory(LANG_DIR)
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["missing"] == {} and result["extra"] == {} and result["empty"] == {}
    assert result["key_count"] >= 319


def test_all_generation2_keys_exist_in_both_languages():
    en = flatten_keys(_load("en"))
    es = flatten_keys(_load("es"))
    for key in REQUIRED_GEN2_KEYS:
        assert key in en, f"missing EN key: {key}"
        assert key in es, f"missing ES key: {key}"
        assert en[key].strip() and es[key].strip()


def test_spanish_translations_for_new_keys():
    i18n = LocalizationManager(LANG_DIR, "es")
    assert i18n.t("mode.beginner.name") == "Modo Principiante"
    assert i18n.t("mode.beginner.menu.themes") == "Elegir un color de tema"
    assert i18n.t("mode.advanced.menu.performance") == "Controles de rendimiento"
    assert i18n.t("layout.profiles.minimal.title") == "Mínimo"
    assert i18n.t("mode.beginner.eggs.categories.games") == "Juegos"


def test_english_keys_still_work():
    i18n = LocalizationManager(LANG_DIR, "en")
    assert i18n.t("mode.advanced.name") == "Advanced Mode"
    assert i18n.t("mode.beginner.wizard.errors.required") == "This field is required."
    assert i18n.t("layout.profiles.administrator.title") == "Administrator"


def test_localization_manager_fallback_and_missing_key(tmp_path: Path):
    (tmp_path / "en.yaml").write_text('greeting: "Hello {name}"\nonly_en: "English only"\n', encoding="utf-8")
    (tmp_path / "es.yaml").write_text('greeting: "Hola {name}"\n', encoding="utf-8")
    i18n = LocalizationManager(tmp_path, "es")
    assert i18n.t("greeting", name="Ana") == "Hola Ana"
    assert i18n.t("only_en") == "English only"
    assert i18n.t("does.not.exist") == "does.not.exist"
    assert i18n.t("greeting") == "Hola {name}"


def test_validate_detects_missing_extra_and_empty(tmp_path: Path):
    (tmp_path / "en.yaml").write_text(
        "app:\n  title: Hello\n  subtitle: World\n  empty: ''\n",
        encoding="utf-8",
    )
    (tmp_path / "es.yaml").write_text(
        "app:\n  title: Hola\n  extra: Extra\n",
        encoding="utf-8",
    )
    result = validate_language_directory(tmp_path)
    assert result["valid"] is False
    assert result["missing"] == {"es": ["app.empty", "app.subtitle"]}
    assert result["extra"] == {"es": ["app.extra"]}
    assert result["empty"] == {"en": ["app.empty"]}


def test_validate_detects_missing_language_file(tmp_path: Path):
    (tmp_path / "en.yaml").write_text("app:\n  title: Hello\n", encoding="utf-8")
    result = validate_language_directory(tmp_path)
    assert result["valid"] is False
    assert any("Missing language file" in error for error in result["errors"])


def test_find_missing_keys_helper():
    assert find_missing_keys({"a": {"b": "1", "c": "2"}}, {"a": {"b": "1"}}) == ["a.c"]
    assert find_missing_keys({"a": "1"}, {"a": "1"}) == []
