"""Theme discovery, compatibility checking, installation, restoration, and branding."""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Literal

import yaml

from core.exceptions import CompatibilityError, ConfigurationError, ValidationError
from core.security import InputValidator
from deployment.base import CommandExecutor
from pterodactyl.css.manager import CssCustomizationManager
from pterodactyl.themes.models import BrandingConfig, ThemeMetadata

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class ThemeManager:
    """Manages Pterodactyl themes and general branding configuration."""

    def __init__(
        self,
        executor: CommandExecutor,
        themes_dir: Path,
        css_templates_dir: Path,
    ) -> None:
        self.executor = executor
        self.themes_dir = themes_dir
        self.css_manager = CssCustomizationManager(executor, css_templates_dir)

    def list_themes(self) -> list[ThemeMetadata]:
        """Discover all theme packs under resources/themes/."""
        if not self.themes_dir.exists():
            return []
        themes: list[ThemeMetadata] = []
        for meta_file in sorted(self.themes_dir.glob("*/theme.yaml")):
            raw = yaml.safe_load(meta_file.read_text(encoding="utf-8")) or {}
            raw["theme_dir"] = str(meta_file.parent)
            themes.append(ThemeMetadata.model_validate(raw))
        return themes

    def get_theme(self, theme_id: str) -> ThemeMetadata:
        for theme in self.list_themes():
            if theme.id == theme_id:
                return theme
        raise ConfigurationError(f"Theme '{theme_id}' not found in {self.themes_dir}.")

    @staticmethod
    def assert_compatible(theme: ThemeMetadata, panel_version: Literal["v1", "v2"]) -> None:
        if panel_version not in theme.supported_panel_versions:
            raise CompatibilityError(
                f"Theme '{theme.name}' supports {theme.supported_panel_versions}, not {panel_version}."
            )

    def preview_summary(self, theme_id: str) -> dict[str, object]:
        """Return theme preview details including palette and local preview file path."""
        theme = self.get_theme(theme_id)
        preview_path = Path(theme.theme_dir) / theme.preview_image
        return {
            "id": theme.id,
            "name": theme.name,
            "description": theme.description,
            "supported_panel_versions": theme.supported_panel_versions,
            "colors": theme.colors,
            "preview_file": str(preview_path) if preview_path.exists() else None,
            "notes": theme.compatibility_notes,
        }

    def apply_theme(
        self,
        panel_dir: str,
        theme_id: str,
        *,
        panel_version: Literal["v1", "v2"],
        web_user: str = "www-data",
    ) -> str:
        """Verify compatibility, back up existing styles, and apply the selected theme."""
        theme = self.get_theme(theme_id)
        self.assert_compatible(theme, panel_version)

        css_path = Path(theme.theme_dir) / theme.css_file
        if not css_path.exists():
            raise ConfigurationError(f"Theme stylesheet missing: {css_path}")
        css_text = css_path.read_text(encoding="utf-8")

        target_css = self.css_manager.apply_css(
            panel_dir,
            css_text,
            panel_version=panel_version,
            web_user=web_user,
        )
        state_path = f"{panel_dir.rstrip('/')}/.deployer-backups/active-theme.yaml"
        self.executor.run(["mkdir", "-p", f"{panel_dir.rstrip('/')}/.deployer-backups"], sudo=True)
        self.executor.write_file(
            state_path,
            yaml.safe_dump({"id": theme.id, "version": theme.version, "panel": panel_version}).encode("utf-8"),
            mode=0o644,
        )
        return target_css

    def restore_theme(self, panel_dir: str) -> bool:
        """Restore previous theme/CSS snapshot."""
        return self.css_manager.restore_css(panel_dir)

    def apply_branding(
        self,
        panel_dir: str,
        branding: BrandingConfig,
        *,
        panel_version: Literal["v1", "v2"] = "v1",
        web_user: str = "www-data",
    ) -> None:
        """Safely update .env branding settings, custom logo/favicon, and brand CSS tokens."""
        InputValidator.validate_posix_path(panel_dir)
        for color in (branding.primary_color, branding.accent_color):
            if not _HEX_COLOR_RE.match(color):
                raise ValidationError(f"Invalid hex color: {color!r} (expected #RRGGBB)")

        base = panel_dir.rstrip("/")
        env_path = f"{base}/.env"
        if self.executor.file_exists(env_path):
            self.executor.run(["cp", "-a", env_path, f"{env_path}.branding.bak"], sudo=True)
            env_text = self.executor.read_file(env_path)
            updated_env = _upsert_env_vars(
                env_text,
                {
                    "APP_NAME": f'"{branding.panel_name}"',
                    "APP_TIMEZONE": branding.timezone,
                    "APP_LOCALE": branding.default_language,
                },
            )
            self.executor.write_file(env_path, updated_env.encode("utf-8"), mode=0o640)
            self.executor.run(["chown", f"{web_user}:{web_user}", env_path], sudo=True)

        assets_dir = f"{base}/public/assets/custom"
        self.executor.run(["mkdir", "-p", assets_dir], sudo=True)
        for local_src, dest_name in (
            (branding.logo_local_path, "logo.png"),
            (branding.favicon_local_path, "favicon.ico"),
        ):
            if local_src:
                src_path = Path(local_src)
                if not src_path.exists():
                    raise ConfigurationError(f"Branding asset not found: {src_path}")
                dest = f"{assets_dir}/{dest_name}"
                self.executor.write_file(dest, src_path.read_bytes(), mode=0o644)
                self.executor.run(["chown", f"{web_user}:{web_user}", dest], sudo=True)

        brand_css = (
            f"/* Branding: {branding.company_name} — {branding.panel_description} */\n"
            f":root {{\n"
            f"  --hd-primary: {branding.primary_color};\n"
            f"  --hd-accent: {branding.accent_color};\n"
            f"}}\n"
        )
        self.css_manager.apply_css(panel_dir, brand_css, panel_version=panel_version, web_user=web_user)
        self.executor.run(["php", f"{base}/artisan", "config:clear"], sudo=True)


def _upsert_env_vars(env_text: str, updates: dict[str, str]) -> str:
    lines = env_text.splitlines()
    seen: set[str] = set()
    result: list[str] = []
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.split("=", 1)[0].strip()
            if key in updates:
                result.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        result.append(line)
    for key, val in updates.items():
        if key not in seen:
            result.append(f"{key}={val}")
    return "\n".join(result) + "\n"
