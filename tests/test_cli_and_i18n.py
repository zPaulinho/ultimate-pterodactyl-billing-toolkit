"""Tests for i18n, ConfigurationManager, and CLI diagnostics entry point."""

from __future__ import annotations

from pathlib import Path

from core.configuration_manager import AppSettings, ConfigurationManager, LocalizationManager
from main import main

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_localization_en_and_es() -> None:
    lang_dir = ROOT_DIR / "resources" / "languages"
    i18n = LocalizationManager(lang_dir, "en")
    assert i18n.t("menu.install_pterodactyl") == "Install Pterodactyl"
    assert i18n.t("controller.bool_yes") == "Yes"
    assert i18n.t("controller.bool_no") == "No"

    i18n.set_language("es")
    assert i18n.t("menu.install_pterodactyl") == "Instalar Pterodactyl"
    assert i18n.t("controller.bool_yes") == "Sí"
    assert i18n.t("controller.bool_no") == "No"
    assert "Desconocida" in i18n.t(
        "target.host_key_unknown", host="h", port=22, key_type="ed25519", fingerprint="SHA256:x"
    ) or "desconocida" in i18n.t(
        "target.host_key_unknown", host="h", port=22, key_type="ed25519", fingerprint="SHA256:x"
    )


def test_configuration_manager_atomic_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.yaml"
    cm = ConfigurationManager(cfg_path)
    default = cm.load()
    assert default.language == "en"

    updated = AppSettings(language="es", dry_run=True, confirm_destructive=False)
    cm.save(updated)
    reloaded = cm.load()
    assert reloaded.language == "es"
    assert reloaded.dry_run is True
    assert reloaded.confirm_destructive is False


def test_cli_diagnostics_non_interactive() -> None:
    exit_code = main(["--diagnostics", "--non-interactive", "--lang", "es", "--dry-run"])
    assert exit_code == 0
