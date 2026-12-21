"""Safe CSS validation, preset discovery, isolated injection, backup, and restoration."""

from __future__ import annotations

import re
import shlex
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from core.exceptions import ValidationError
from core.security import InputValidator
from deployment.base import CommandExecutor

_DANGEROUS_CSS_RE = re.compile(r"<\s*/?\s*script|javascript\s*:|expression\s*\(", re.IGNORECASE)
_MARKER_COMMENT = "<!-- hosting-deployer-custom-css -->"


class CssCustomizationManager:
    """Applies custom CSS without permanently overwriting upstream core styles."""

    def __init__(self, executor: CommandExecutor, templates_dir: Path) -> None:
        self.executor = executor
        self.templates_dir = templates_dir

    def list_presets(self) -> dict[str, Path]:
        """Return mapping of preset name -> CSS template path."""
        if not self.templates_dir.exists():
            return {}
        return {p.stem: p for p in sorted(self.templates_dir.glob("*.css"))}

    def load_preset(self, name: str) -> str:
        """Read a predefined CSS template by stem name."""
        presets = self.list_presets()
        if name not in presets:
            raise ValidationError(f"Unknown CSS preset: {name!r}")
        return presets[name].read_text(encoding="utf-8")

    @staticmethod
    def validate_css(css_text: str) -> str:
        """Validate CSS syntax balance and reject script-injection patterns."""
        cleaned = css_text.strip()
        if not cleaned:
            raise ValidationError("CSS content cannot be empty.")
        if _DANGEROUS_CSS_RE.search(cleaned):
            raise ValidationError(
                "Unsafe CSS construct detected (<script>, javascript:, or expression()).",
                remediation="Remove executable HTML/JS constructs from custom CSS.",
            )
        if cleaned.count("{") != cleaned.count("}"):
            raise ValidationError(
                "Malformed CSS: unbalanced curly braces '{' and '}'.",
                remediation="Check CSS block braces before applying.",
            )
        return cleaned + "\n"

    def backup_css(self, panel_dir: str) -> str | None:
        """Back up current custom CSS file if present and return backup path."""
        InputValidator.validate_posix_path(panel_dir)
        css_path = f"{panel_dir.rstrip('/')}/public/css/deployer-custom.css"
        if not self.executor.file_exists(css_path):
            return None
        backup_dir = f"{panel_dir.rstrip('/')}/.deployer-backups"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_path = f"{backup_dir}/custom-css-{stamp}.css"
        self.executor.run(["mkdir", "-p", backup_dir], sudo=True)
        self.executor.run(["cp", "-a", css_path, backup_path], sudo=True)
        return backup_path

    def apply_css(
        self,
        panel_dir: str,
        css_text: str,
        *,
        panel_version: Literal["v1", "v2"] = "v1",
        web_user: str = "www-data",
    ) -> str:
        """Validate, back up existing custom CSS, and write isolated stylesheet."""
        InputValidator.validate_posix_path(panel_dir)
        safe_css = self.validate_css(css_text)
        self.backup_css(panel_dir)

        css_dir = f"{panel_dir.rstrip('/')}/public/css"
        css_path = f"{css_dir}/deployer-custom.css"
        self.executor.run(["mkdir", "-p", css_dir], sudo=True)
        self.executor.write_file(css_path, safe_css.encode("utf-8"), mode=0o644)
        self.executor.run(["chown", f"{web_user}:{web_user}", css_path], sudo=True)

        # Attach non-destructive stylesheet reference in wrapper template if present
        wrapper_candidates = (
            [f"{panel_dir.rstrip('/')}/resources/views/templates/wrapper.blade.php"]
            if panel_version == "v1"
            else [
                f"{panel_dir.rstrip('/')}/resources/views/layouts/app.blade.php",
                f"{panel_dir.rstrip('/')}/resources/views/templates/wrapper.blade.php",
            ]
        )
        link_tag = f'{_MARKER_COMMENT}<link rel="stylesheet" href="/css/deployer-custom.css">'
        for wrapper in wrapper_candidates:
            if self.executor.file_exists(wrapper):
                content = self.executor.read_file(wrapper)
                if "/css/deployer-custom.css" not in content and "</head>" in content:
                    self.executor.run(["cp", "-a", wrapper, f"{wrapper}.deployer.bak"], sudo=True)
                    updated = content.replace("</head>", f"    {link_tag}\n</head>", 1)
                    self.executor.write_file(wrapper, updated.encode("utf-8"), mode=0o644)
                break

        return css_path

    def restore_css(self, panel_dir: str) -> bool:
        """Restore the latest backed-up custom CSS or remove custom stylesheet cleanly."""
        InputValidator.validate_posix_path(panel_dir)
        base = panel_dir.rstrip("/")
        backup_dir = f"{base}/.deployer-backups"
        css_path = f"{base}/public/css/deployer-custom.css"
        latest_res = self.executor.run(
            ["sh", "-c", f"ls -1t {shlex.quote(backup_dir)}/custom-css-*.css 2>/dev/null | head -n1"],
            read_only=True,
            check=False,
        )
        latest = latest_res.stdout.strip()
        if latest:
            self.executor.run(["cp", "-a", latest, css_path], sudo=True)
            return True

        # No prior backup: remove injected CSS and restore wrapper backup if created
        self.executor.run(["rm", "-f", css_path], sudo=True, check=False)
        for wrapper in (
            f"{base}/resources/views/templates/wrapper.blade.php",
            f"{base}/resources/views/layouts/app.blade.php",
        ):
            bak = f"{wrapper}.deployer.bak"
            if self.executor.file_exists(bak):
                self.executor.run(["mv", "-f", bak, wrapper], sudo=True)
        return False
