"""Tests for Paymenter i18n and Beginner/Advanced modes integration (Generation 3, Phase 3k, §18).

Covers language switching, mode switching, config persistence, localization
parity, and guided/advanced option catalogs.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from paymenter.i18n_modes import PaymenterI18nModes, PaymenterModeConfig
from interface.mode_switcher import UserMode
from core.exceptions import ValidationError


def test_i18n_modes_defaults() -> None:
    m = PaymenterI18nModes()
    assert m.current_language() == "en"
    assert m.mode == UserMode.ADVANCED
    assert m.is_beginner() is False
    assert m.is_advanced() is True


def test_set_language_es() -> None:
    m = PaymenterI18nModes()
    m.set_language("es")
    assert m.current_language() == "es"


def test_set_language_invalid() -> None:
    m = PaymenterI18nModes()
    with pytest.raises(ValidationError):
        m.set_language("fr")


def test_set_mode_advanced_and_beginner() -> None:
    m = PaymenterI18nModes()
    m.set_mode("advanced")
    assert m.mode == UserMode.ADVANCED
    assert m.is_advanced() is True
    assert m.is_beginner() is False
    m.set_mode("beginner")
    assert m.mode == UserMode.BEGINNER
    assert m.is_beginner() is True


def test_toggle_mode() -> None:
    m = PaymenterI18nModes()
    first = m.toggle_mode()
    assert first == UserMode.ADVANCED
    second = m.toggle_mode()
    assert second == UserMode.BEGINNER


def test_translation_works_in_both_languages() -> None:
    m = PaymenterI18nModes()
    en_text = m.t("mode.beginner.menu.guided_setup")
    m.set_language("es")
    es_text = m.t("mode.beginner.menu.guided_setup")
    assert en_text != es_text


def test_menu_is_localized() -> None:
    m = PaymenterI18nModes()
    menu_en = m.get_menu()
    assert len(menu_en) >= 1
    m.set_language("es")
    menu_es = m.get_menu()
    assert len(menu_es) == len(menu_en)


def test_view_config_hides_advanced_in_beginner() -> None:
    m = PaymenterI18nModes()
    m.set_mode("beginner")
    cfg = m.view_config()
    # Basic keys are visible.
    assert "install_dir" in cfg
    # Add an advanced-only key and confirm it's hidden in Beginner.
    full_cfg = dict(cfg)
    full_cfg["concurrency_limit"] = 4
    beginner_view = m.mode_manager.view_config(full_cfg)
    assert "concurrency_limit" not in beginner_view


def test_view_config_shows_all_in_advanced() -> None:
    m = PaymenterI18nModes()
    m.set_mode("advanced")
    full_cfg = {"install_dir": "/var/www/paymenter", "concurrency_limit": 4}
    cfg = m.mode_manager.view_config(full_cfg)
    assert "concurrency_limit" in cfg
    assert "install_dir" in cfg


def test_config_persistence_save_load() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        prefs = Path(tmp) / "prefs.json"
        m = PaymenterI18nModes(preferences_path=prefs)
        m.set_language("es")
        m.set_mode(UserMode.ADVANCED)
        m.config.theme = "nebula-dark"
        m.config.php_version = "8.4"
        m.save()

        m2 = PaymenterI18nModes(preferences_path=prefs)
        m2.load()
        assert m2.current_language() == "es"
        assert m2.mode == UserMode.ADVANCED
        assert m2.config.theme == "nebula-dark"
        assert m2.config.php_version == "8.4"


def test_config_persistence_mode_switch_does_not_lose_config() -> None:
    m = PaymenterI18nModes()
    m.config.theme = "custom-theme"
    m.set_mode("advanced")
    m.set_mode("beginner")
    # Switching back and forth should not lose config.
    assert m.config.theme == "custom-theme"


def test_missing_keys_report() -> None:
    m = PaymenterI18nModes()
    report = m.missing_keys_report()
    assert "reference" in report
    assert "target" in report
    assert "missing_in_es" in report
    assert "extra_in_es" in report
    assert "complete" in report


def test_summary_is_serializable() -> None:
    import json

    m = PaymenterI18nModes()
    s = m.summary()
    assert s["language"] == "en"
    assert s["mode"] == "beginner"
    assert "config" in s
    json.dumps(s)  # must not raise


def test_paymenter_install_wizard_steps() -> None:
    m = PaymenterI18nModes()
    steps = m.paymenter_install_wizard_steps()
    assert len(steps) >= 5
    assert steps[0]["id"] == "domain"
    assert steps[0]["required"] is True


def test_advanced_options_catalog_has_paymenter_section() -> None:
    m = PaymenterI18nModes()
    m.set_mode("advanced")
    catalog = m.advanced_options_catalog()
    assert "paymenter" in catalog
    assert "ssl_mode" in catalog["paymenter"]["options"]
