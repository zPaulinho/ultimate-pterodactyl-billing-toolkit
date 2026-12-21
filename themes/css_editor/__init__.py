"""Advanced CSS editor with validation, live preview, and management."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

CSS_TEMPLATES_DIR = Path(__file__).parent.parent / "resources" / "templates" / "css"
PRESETS_DIR = Path.home() / ".config" / "hosting-deployer" / "css_presets"
BUILTIN_PRESETS = ("modern-dark", "minimal-light", "gaming-neon", "high-contrast", "compact")


def _safe_preset_name(name: str) -> bool:
    import re
    return bool(name) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)) and ".." not in name


class CSSEditor:
    """CSS editor with presets, import/export, backup, and restore."""

    def __init__(
        self,
        templates_dir: Optional[Path] = None,
        presets_dir: Optional[Path] = None,
    ) -> None:
        self.templates_dir = Path(templates_dir) if templates_dir else CSS_TEMPLATES_DIR
        self.presets_dir = Path(presets_dir) if presets_dir is not None else PRESETS_DIR
        self._presets_cache: Dict[str, str] = {}
        self._load_presets()

    def _load_presets(self) -> None:
        """Load CSS presets from disk."""
        # Built-in presets
        self._presets_cache = {
            "modern-dark": self._get_modern_dark_preset(),
            "minimal-light": self._get_minimal_light_preset(),
            "gaming-neon": self._get_gaming_neon_preset(),
            "high-contrast": self._get_high_contrast_preset(),
            "compact": self._get_compact_preset(),
        }

        # Load user presets
        if self.presets_dir.is_dir():
            for preset_file in sorted(self.presets_dir.glob("*.css")):
                try:
                    name = preset_file.stem
                    if name not in self._presets_cache:
                        self._presets_cache[name] = preset_file.read_text(encoding="utf-8")
                except Exception:
                    pass

    def _get_modern_dark_preset(self) -> str:
        return """
/* Modern Dark Preset */
:root {
  --primary: #6366f1;
  --primary-hover: #4f46e5;
  --background: #0f172a;
  --surface: #1e293b;
  --surface-hover: #334155;
  --text-primary: #f1f5f9;
  --text-secondary: #94a3b8;
  --border: #334155;
  --accent: #6366f1;
  --success: #10b981;
  --warning: #f59e0b;
  --error: #ef4444;
}

.p-panel-header { background: var(--surface); border-bottom: 1px solid var(--border); }
.p-sidebar { background: var(--background); border-right: 1px solid var(--border); }
.p-card { background: var(--surface); border: 1px solid var(--border); border-radius: 0.75rem; }
.p-button--primary { background: var(--primary); }
.p-button--primary:hover { background: var(--primary-hover); }
.p-input { background: var(--surface); border: 1px solid var(--border); color: var(--text-primary); }
.p-input:focus { border-color: var(--primary); box-shadow: 0 0 0 3px color-mix(in srgb, var(--primary) 30%, transparent); }
"""

    def _get_minimal_light_preset(self) -> str:
        return """
/* Minimal Light Preset */
:root {
  --primary: #0f172a;
  --primary-hover: #1e293b;
  --background: #ffffff;
  --surface: #f8fafc;
  --surface-hover: #f1f5f9;
  --text-primary: #0f172a;
  --text-secondary: #64748b;
  --border: #e2e8f0;
  --accent: #0f172a;
  --success: #059669;
  --warning: #d97706;
  --error: #dc2626;
}

.p-panel-header { background: var(--surface); border-bottom: 1px solid var(--border); }
.p-sidebar { background: var(--background); border-right: 1px solid var(--border); }
.p-card { background: var(--surface); border: 1px solid var(--border); border-radius: 0.5rem; }
.p-button--primary { background: var(--primary); color: white; }
.p-button--primary:hover { background: var(--primary-hover); }
.p-input { background: var(--surface); border: 1px solid var(--border); color: var(--text-primary); }
.p-input:focus { border-color: var(--primary); }
"""

    def _get_gaming_neon_preset(self) -> str:
        return """
/* Gaming Neon Preset */
:root {
  --primary: #a855f7;
  --primary-hover: #9333ea;
  --background: #0d061a;
  --surface: #1a0a2e;
  --surface-hover: #2d1340;
  --text-primary: #f5f0ff;
  --text-secondary: #c4b5fd;
  --border: #3b0764;
  --accent: #a855f7;
  --success: #10b981;
  --warning: #f59e0b;
  --error: #ef4444;
  --glow: 0 0 20px color-mix(in srgb, #a855f7 50%, transparent);
}

.p-panel-header { background: var(--surface); border-bottom: 1px solid var(--border); box-shadow: var(--glow); }
.p-sidebar { background: var(--background); border-right: 1px solid var(--border); }
.p-card { background: var(--surface); border: 1px solid var(--border); border-radius: 1rem; box-shadow: var(--glow); }
.p-button--primary { background: linear-gradient(135deg, var(--primary), #ec4899); }
.p-button--primary:hover { filter: brightness(1.1); box-shadow: var(--glow); }
.p-input { background: var(--surface); border: 1px solid var(--border); color: var(--text-primary); }
.p-input:focus { border-color: var(--primary); box-shadow: 0 0 0 3px color-mix(in srgb, var(--primary) 40%, transparent), var(--glow); }
"""

    def _get_high_contrast_preset(self) -> str:
        return """
/* High Contrast Preset (WCAG AAA) */
:root {
  --primary: #0000ff;
  --primary-hover: #0000cc;
  --background: #ffffff;
  --surface: #ffffff;
  --surface-hover: #f0f0f0;
  --text-primary: #000000;
  --text-secondary: #333333;
  --border: #000000;
  --accent: #0000ff;
  --success: #008000;
  --warning: #cc7700;
  --error: #cc0000;
}

.p-panel-header { background: var(--surface); border-bottom: 2px solid var(--border); }
.p-sidebar { background: var(--background); border-right: 2px solid var(--border); }
.p-card { background: var(--surface); border: 2px solid var(--border); border-radius: 0.25rem; }
.p-button--primary { background: var(--primary); color: white; border: 2px solid var(--primary); }
.p-button--primary:hover { background: white; color: var(--primary); }
.p-input { background: var(--surface); border: 2px solid var(--border); color: var(--text-primary); }
.p-input:focus { outline: 3px solid var(--primary); outline-offset: 2px; }
"""

    def _get_compact_preset(self) -> str:
        return """
/* Compact Density Preset */
:root {
  --spacing-xs: 0.125rem;
  --spacing-sm: 0.25rem;
  --spacing-md: 0.5rem;
  --spacing-lg: 0.75rem;
  --spacing-xl: 1rem;
  --font-size-xs: 0.7rem;
  --font-size-sm: 0.8rem;
  --font-size-base: 0.875rem;
  --font-size-lg: 0.95rem;
  --font-size-xl: 1.1rem;
  --border-radius: 0.25rem;
  --border-radius-lg: 0.375rem;
}

.p-card { padding: var(--spacing-sm); }
.p-button--primary { padding: var(--spacing-xs) var(--spacing-sm); font-size: var(--font-size-sm); }
.p-input { padding: var(--spacing-xs) var(--spacing-sm); font-size: var(--font-size-sm); }
.p-table th, .p-table td { padding: var(--spacing-xs) var(--spacing-sm); }
.p-panel-header { padding: var(--spacing-sm) var(--spacing-md); }
"""

    def list_presets(self) -> Dict[str, str]:
        """List all available presets with descriptions."""
        descriptions = {
            "modern-dark": "Modern dark theme with indigo accents",
            "minimal-light": "Clean minimal light theme",
            "gaming-neon": "Gaming neon theme with purple glow effects",
            "high-contrast": "WCAG AAA compliant high contrast",
            "compact": "Compact density for information-dense displays",
        }
        return {name: descriptions.get(name, "Custom preset") for name in self._presets_cache.keys()}

    def load_preset(self, name: str) -> Optional[str]:
        """Load a preset by name."""
        return self._presets_cache.get(name)

    def save_preset(self, name: str, css: str) -> bool:
        """Save a custom preset."""
        if not _safe_preset_name(name):
            logger.warning("Refusing to save preset with unsafe name: %r", name)
            return False
        if not isinstance(css, str):
            return False
        try:
            self.presets_dir.mkdir(parents=True, exist_ok=True)
            preset_file = self.presets_dir / f"{name}.css"
            preset_file.write_text(css, encoding="utf-8")
            self._presets_cache[name] = css
            return True
        except Exception as e:
            logger.error(f"Failed to save preset: {e}")
            return False

    def delete_preset(self, name: str) -> bool:
        """Delete a custom preset."""
        if name in BUILTIN_PRESETS:
            return False  # Built-in presets cannot be deleted
        if not _safe_preset_name(name):
            return False

        preset_file = self.presets_dir / f"{name}.css"
        if preset_file.exists():
            preset_file.unlink()
            self._presets_cache.pop(name, None)
            return True
        return False

    def validate(self, css: str) -> Dict[str, Any]:
        """Validate CSS balanced braces and basic safety."""
        errors: List[str] = []
        warnings: List[str] = []
        if css.count("{") != css.count("}"):
            errors.append(f"Unbalanced braces: {css.count('{')} open, {css.count('}')} close")
        if css.count("/*") != css.count("*/"):
            errors.append("Unterminated CSS comment")
        if "expression(" in css.lower():
            errors.append("CSS expression() is unsafe")
        if "javascript:" in css.lower():
            errors.append("javascript: URLs are unsafe")
        return {"valid": not errors, "errors": errors, "warnings": warnings}


class CSSCustomizationManager:
    """Manages custom CSS for Pterodactyl Panel."""

    def __init__(
        self,
        templates_dir: Optional[Path] = None,
        backup_dir: Optional[Path] = None,
        presets_dir: Optional[Path] = None,
    ) -> None:
        self.editor = CSSEditor(templates_dir, presets_dir)
        self.backup_dir = (
            Path(backup_dir)
            if backup_dir is not None
            else Path.home() / ".config" / "hosting-deployer" / "css_backups"
        )

    def list_presets(self) -> Dict[str, str]:
        """List available CSS presets."""
        return self.editor.list_presets()

    def load_preset(self, name: str) -> Optional[str]:
        """Load a CSS preset."""
        return self.editor.load_preset(name)

    def apply_css(
        self,
        panel_dir: Path,
        css: str,
        panel_version: str = "v2",
        backup: bool = True,
    ) -> Path:
        """Apply custom CSS to Panel installation."""
        css_dir = panel_dir / "public" / "assets" / "css"
        css_dir.mkdir(parents=True, exist_ok=True)

        custom_css_file = css_dir / "custom.css"

        if backup and custom_css_file.exists():
            self._backup_css(custom_css_file)

        # Write custom CSS
        custom_css_file.write_text(css, encoding="utf-8")

        # Ensure it's loaded in Panel
        self._inject_css_into_panel(Path(panel_dir), panel_version)

        return custom_css_file

    def _backup_css(self, css_file: Path) -> Path:
        """Backup existing CSS file."""
        import time
        timestamp = int(time.time())
        backup_file = self.backup_dir / f"custom.css.{timestamp}.bak"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        import shutil
        shutil.copy2(css_file, backup_file)
        return backup_file

    def _inject_css_into_panel(self, panel_dir: Path, panel_version: str) -> None:
        """Ensure custom CSS is loaded in Panel layout."""
        # For v2, custom.css is auto-loaded if present in public/assets/css
        # For v1, need to modify layout
        if panel_version == "v1":
            layout_file = Path(panel_dir) / "resources" / "views" / "layouts" / "default.blade.php"
            if layout_file.exists():
                content = layout_file.read_text(encoding="utf-8")
                if "custom.css" not in content and "</head>" in content:
                    # Inject before closing head tag (first occurrence only)
                    content = content.replace(
                        "</head>",
                        '    <link rel="stylesheet" href="{{ asset(\'assets/css/custom.css\') }}">\n</head>',
                        1,
                    )
                    layout_file.write_text(content, encoding="utf-8")

    def restore_css(self, panel_dir: Path, backup_timestamp: Optional[int] = None) -> bool:
        """Restore CSS from backup."""
        if backup_timestamp:
            backup_file = self.backup_dir / f"custom.css.{backup_timestamp}.bak"
        else:
            # Latest backup
            backups = sorted(self.backup_dir.glob("custom.css.*.bak"))
            if not backups:
                return False
            backup_file = backups[-1]

        if not backup_file.exists():
            return False

        css_dir = Path(panel_dir) / "public" / "assets" / "css"
        custom_css_file = css_dir / "custom.css"
        css_dir.mkdir(parents=True, exist_ok=True)

        import shutil
        shutil.copy2(backup_file, custom_css_file)
        return True

    def get_backups(self) -> List[Dict[str, Any]]:
        """List available CSS backups."""
        backups = []
        for backup_file in sorted(self.backup_dir.glob("custom.css.*.bak")):
            import time
            stat = backup_file.stat()
            timestamp = int(backup_file.stem.split(".")[-1])
            backups.append({
                "timestamp": timestamp,
                "date": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(timestamp)),
                "file": str(backup_file),
                "size": stat.st_size,
            })
        return backups


class CustomCSSManager:
    """High-level manager for custom CSS workflows."""

    def __init__(
        self,
        panel_dir: Path,
        panel_version: str = "v2",
        backup_dir: Optional[Path] = None,
    ) -> None:
        self.panel_dir = Path(panel_dir)
        self.panel_version = panel_version
        self.customization_manager = CSSCustomizationManager(backup_dir=backup_dir)

    def apply_preset(self, preset_name: str) -> bool:
        """Apply a built-in preset."""
        css = self.customization_manager.editor.load_preset(preset_name)
        if not css:
            return False
        self.customization_manager.apply_css(self.panel_dir, css, self.panel_version)
        return True

    def apply_custom_css(self, css: str) -> bool:
        """Apply custom CSS."""
        validation = self._validate_css(css)
        if not validation["valid"]:
            raise ValueError(f"Invalid CSS: {', '.join(validation['errors'])}")
        self.customization_manager.apply_css(self.panel_dir, css, self.panel_version)
        return True

    def _validate_css(self, css: str) -> Dict[str, Any]:
        """Validate CSS for safety and compatibility."""
        errors = []
        warnings = []

        # Check for dangerous patterns
        dangerous = [
            (r"expression\s*\(", "CSS expressions are deprecated and unsafe"),
            (r"behavior\s*:", "IE behaviors are deprecated"),
            (r"@import\s+[\"']javascript:", "JavaScript imports are unsafe"),
            (r"url\s*\(\s*[\"']?\s*javascript:", "JavaScript URLs are unsafe"),
        ]
        for pattern, msg in dangerous:
            if re.search(pattern, css, re.IGNORECASE):
                errors.append(msg)

        # Check for overly broad selectors that could break Panel
        broad_selectors = ["*", "html", "body", "div", "span"]
        for selector in broad_selectors:
            if re.search(rf"^\s*{re.escape(selector)}\s*\{{", css, re.MULTILINE):
                warnings.append(f"Broad selector '{selector}' may affect Panel layout")

        return {"valid": len(errors) == 0, "errors": errors, "warnings": warnings}

    def get_current_css(self) -> Optional[str]:
        """Get currently applied custom CSS."""
        css_file = self.panel_dir / "public" / "assets" / "css" / "custom.css"
        if css_file.exists():
            return css_file.read_text(encoding="utf-8")
        return None

    def remove_custom_css(self) -> bool:
        """Remove custom CSS."""
        css_file = self.panel_dir / "public" / "assets" / "css" / "custom.css"
        if css_file.exists():
            css_file.unlink()
        return True

    def backup_current(self) -> Optional[int]:
        """Backup current CSS and return timestamp."""
        import time
        css_file = self.panel_dir / "public" / "assets" / "css" / "custom.css"
        if css_file.exists():
            timestamp = int(time.time())
            backup_file = self.customization_manager.backup_dir / f"custom.css.{timestamp}.bak"
            import shutil
            shutil.copy2(css_file, backup_file)
            return timestamp
        return None