"""Tests for Phase 5 customization: themes, branding, CSS, and Marketplace extensions."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from core.exceptions import CompatibilityError, SecurityError, ValidationError
from deployment.base import CommandExecutor, CommandResult
from pterodactyl.css.manager import CssCustomizationManager
from pterodactyl.extensions.catalog import MarketplaceCatalogClient
from pterodactyl.extensions.manager import ExtensionManager
from pterodactyl.extensions.models import MarketplaceExtension
from pterodactyl.themes.manager import ThemeManager
from pterodactyl.themes.models import BrandingConfig

ROOT_DIR = Path(__file__).resolve().parent.parent
THEMES_DIR = ROOT_DIR / "resources" / "themes"
CSS_TPL_DIR = ROOT_DIR / "resources" / "templates" / "css"


class _CustomizationExecutor(CommandExecutor):
    is_local = False

    def __init__(self, files: dict[str, bytes] | None = None) -> None:
        self.commands: list[list[str]] = []
        self.files: dict[str, bytes] = files or {}

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        if cmd[0] == "cp" and len(cmd) >= 4:
            if cmd[2] in self.files:
                self.files[cmd[3]] = self.files[cmd[2]]
        elif cmd[0] == "mv" and len(cmd) >= 4:
            if cmd[2] in self.files:
                self.files[cmd[3]] = self.files.pop(cmd[2])
        elif cmd[0] == "rm" and len(cmd) >= 3:
            self.files.pop(cmd[-1], None)
        elif cmd[0] == "php" and "p:extension:list" in cmd:
            return CommandResult(command=cmd, exit_code=0, stdout="announcements (enabled)\n", stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return self.files[remote_path].decode("utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        self.files[remote_path] = content

    def file_exists(self, remote_path: str) -> bool:
        return remote_path in self.files

    def target_label(self) -> str:
        return "mock-panel"


def test_all_four_themes_present_apply_and_restore() -> None:
    ex = _CustomizationExecutor(
        files={
            "/var/www/pterodactyl/resources/views/templates/wrapper.blade.php": b"<html><head></head><body></body></html>"
        }
    )
    tm = ThemeManager(ex, THEMES_DIR, CSS_TPL_DIR)
    themes = tm.list_themes()
    assert {t.id for t in themes} == {"obsidian-green", "midnight-blue", "pure-light", "purple-night"}

    for t in themes:
        summary = tm.preview_summary(t.id)
        assert summary["preview_file"] is not None
        assert Path(str(summary["preview_file"])).exists()

    css_dest = tm.apply_theme("/var/www/pterodactyl", "obsidian-green", panel_version="v1")
    assert css_dest == "/var/www/pterodactyl/public/css/deployer-custom.css"
    assert b"#10B981" in ex.files[css_dest]
    assert b"/css/deployer-custom.css" in ex.files["/var/www/pterodactyl/resources/views/templates/wrapper.blade.php"]

    # Restore cleans up isolated CSS & restores original wrapper
    assert tm.restore_theme("/var/www/pterodactyl") is False
    assert css_dest not in ex.files
    assert (
        ex.files["/var/www/pterodactyl/resources/views/templates/wrapper.blade.php"]
        == b"<html><head></head><body></body></html>"
    )


def test_css_validation_and_presets() -> None:
    ex = _CustomizationExecutor()
    cm = CssCustomizationManager(ex, CSS_TPL_DIR)
    presets = cm.list_presets()
    assert "compact-glass" in presets
    assert "backdrop-filter" in cm.load_preset("compact-glass")

    with pytest.raises(ValidationError):
        cm.validate_css("<script>alert(1)</script>")
    with pytest.raises(ValidationError):
        cm.validate_css("body { color: red;")


def test_branding_updates_env_assets_and_tokens(tmp_path: Path) -> None:
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"PNGDATA")
    ex = _CustomizationExecutor(
        files={
            "/var/www/pterodactyl/.env": b"APP_NAME=Pterodactyl\nAPP_TIMEZONE=UTC\n",
        }
    )
    tm = ThemeManager(ex, THEMES_DIR, CSS_TPL_DIR)
    branding = BrandingConfig(
        company_name="NebulaHost",
        panel_name="Nebula Game Panel",
        panel_description="Managed Hosting",
        domain="panel.nebulahost.example",
        timezone="Europe/Madrid",
        default_language="es",
        logo_local_path=str(logo),
        primary_color="#3B82F6",
        accent_color="#60A5FA",
    )
    tm.apply_branding("/var/www/pterodactyl", branding, panel_version="v2")
    env_out = ex.read_file("/var/www/pterodactyl/.env")
    assert 'APP_NAME="Nebula Game Panel"' in env_out
    assert "APP_TIMEZONE=Europe/Madrid" in env_out
    assert "APP_LOCALE=es" in env_out
    assert ex.files["/var/www/pterodactyl/public/assets/custom/logo.png"] == b"PNGDATA"


def test_marketplace_catalog_live_and_extension_adapters() -> None:
    html = """
    <html><body>
      <article>
        <h3>Awesome Discord Auth</h3>
        <p>OAuth2 login integration.</p>
        <span data-author="DevTeam">DevTeam</span>
        <a href="/marketplace/extensions/awesome-discord-auth">View</a>
      </article>
    </body></html>
    """
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=html)))
    catalog = MarketplaceCatalogClient(http_client=client).list_free_extensions(fetch_remote=True)
    ids = {e.id for e in catalog}
    assert "announcements" in ids
    assert "awesome-discord-auth" in ids

    ex = _CustomizationExecutor(files={"/var/www/pterodactyl/artisan": b"<?php", "/tmp/ext.zip": b"PK"})
    mgr = ExtensionManager(ex)
    ann = next(e for e in catalog if e.id == "announcements")

    # .pteroext blocked on v1
    with pytest.raises(CompatibilityError):
        mgr.install_extension(
            "/var/www/pterodactyl", ann, "/tmp/ann.pteroext", panel_version="v1", approve_callback=lambda *_: True
        )

    # Unapproved install blocked by SecurityError
    with pytest.raises(SecurityError):
        mgr.install_extension(
            "/var/www/pterodactyl", ann, "/tmp/ann.pteroext", panel_version="v2", approve_callback=lambda *_: False
        )

    # Approved v2 .pteroext install succeeds & verifies
    assert (
        mgr.install_extension(
            "/var/www/pterodactyl", ann, "/tmp/ann.pteroext", panel_version="v2", approve_callback=lambda *_: True
        )
        is True
    )
    assert any("p:extension:install" in cmd for cmd in ex.commands)

    # v1 manual archive adapter creates pre-extension backup and extracts without script exec
    v1_ext = MarketplaceExtension(
        id="v1-addon",
        name="V1 Addon",
        description="Manual addon",
        author="Community",
        source_url="https://example.com/addon",
        extension_type="manual_archive",
        supported_panel_versions=["v1"],
    )
    assert (
        mgr.install_extension(
            "/var/www/pterodactyl", v1_ext, "/tmp/ext.zip", panel_version="v1", approve_callback=lambda *_: True
        )
        is True
    )
    assert any(cmd[:2] == ["tar", "-czf"] for cmd in ex.commands)
    assert any(cmd[:2] == ["unzip", "-o"] for cmd in ex.commands)
