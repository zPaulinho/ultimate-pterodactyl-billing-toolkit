"""Theme library with built-in themes and management."""

from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from themes.studio.palettes import Palette, PaletteManager
from themes.studio.models import Theme, ThemeMetadata, ThemeCategory

logger = logging.getLogger(__name__)

BUILTIN_THEMES_DIR = Path(__file__).parent.parent / "resources" / "themes"
USER_THEMES_DIR = Path.home() / ".config" / "hosting-deployer" / "themes"
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _valid_theme_id(theme_id: str) -> bool:
    return bool(theme_id) and bool(_SAFE_ID.match(theme_id)) and ".." not in theme_id


class ThemeLibrary:
    """Manages built-in and user themes."""

    def __init__(
        self,
        builtin_dir: Optional[Path] = None,
        user_dir: Optional[Path] = None,
    ) -> None:
        self.builtin_dir = Path(builtin_dir) if builtin_dir is not None else BUILTIN_THEMES_DIR
        self.user_dir = Path(user_dir) if user_dir is not None else USER_THEMES_DIR
        self._cache: Dict[str, Theme] = {}
        self.palette_manager = PaletteManager()

    def list_themes(self, include_builtin: bool = True, include_user: bool = True) -> List[Theme]:
        """List all available themes."""
        themes = []

        if include_builtin and self.builtin_dir.is_dir():
            for theme_dir in sorted(self.builtin_dir.iterdir()):
                if theme_dir.is_dir():
                    theme = self._load_theme(theme_dir, builtin=True)
                    if theme:
                        themes.append(theme)

        if include_user and self.user_dir.is_dir():
            for theme_dir in sorted(self.user_dir.iterdir()):
                if theme_dir.is_dir():
                    theme = self._load_theme(theme_dir, builtin=False)
                    if theme:
                        themes.append(theme)

        return themes

    def get_theme(self, theme_id: str) -> Optional[Theme]:
        """Get theme by ID."""
        if not _valid_theme_id(theme_id):
            return None
        if theme_id in self._cache:
            return self._cache[theme_id]

        for base_dir, builtin in ((self.builtin_dir, True), (self.user_dir, False)):
            theme_dir = base_dir / theme_id
            if theme_dir.is_dir():
                theme = self._load_theme(theme_dir, builtin=builtin)
                if theme:
                    return theme

        return None

    def _load_theme(self, theme_dir: Path, builtin: bool) -> Optional[Theme]:
        """Load theme from directory."""
        metadata_file = theme_dir / "theme.json"
        if not metadata_file.exists():
            return None

        try:
            data = json.loads(metadata_file.read_text(encoding="utf-8"))
            metadata = ThemeMetadata.model_validate(data)

            # Load CSS files (keyed by filename, e.g. ``theme.css``)
            css_files = {}
            for css_file in sorted(theme_dir.glob("*.css")):
                css_files[css_file.name] = css_file.read_text(encoding="utf-8")

            theme = Theme(
                id=theme_dir.name,
                metadata=metadata,
                css_files=css_files,
                builtin=builtin,
                path=theme_dir,
            )
            self._cache[theme.id] = theme
            return theme
        except Exception as e:
            logger.warning(f"Failed to load theme {theme_dir.name}: {e}")
            return None

    def install_theme(self, theme: Theme, overwrite: bool = False) -> bool:
        """Install theme to user directory."""
        if not _valid_theme_id(theme.id):
            logger.warning("Invalid theme id: %r", theme.id)
            return False
        target_dir = self.user_dir / theme.id
        if target_dir.exists() and not overwrite:
            logger.warning(f"Theme {theme.id} already exists. Use overwrite=True.")
            return False
        try:
            target_dir.mkdir(parents=True, exist_ok=True)

            # Save metadata (mode="json" converts enums such as ThemeCategory)
            (target_dir / "theme.json").write_text(
                json.dumps(theme.metadata.model_dump(mode="json"), indent=2),
                encoding="utf-8",
            )

            # Save CSS files; keys are normalized to ``<name>.css``
            for name, content in theme.css_files.items():
                filename = name if name.endswith(".css") else f"{name}.css"
                if "/" in filename or "\\" in filename or ".." in filename:
                    logger.warning("Skipping unsafe CSS filename: %r", name)
                    continue
                (target_dir / filename).write_text(content, encoding="utf-8")

            self._cache[theme.id] = theme.model_copy(update={"path": target_dir, "builtin": False})
            logger.info(f"Installed theme: {theme.id}")
            return True
        except Exception as e:
            logger.error(f"Failed to install theme {theme.id}: {e}")
            return False

    def uninstall_theme(self, theme_id: str) -> bool:
        """Uninstall user theme."""
        if not _valid_theme_id(theme_id):
            return False
        target_dir = self.user_dir / theme_id
        if not target_dir.exists() or not target_dir.is_dir():
            return False
        try:
            shutil.rmtree(target_dir)
        except OSError as e:
            logger.error(f"Failed to uninstall theme {theme_id}: {e}")
            return False
        self._cache.pop(theme_id, None)
        logger.info(f"Uninstalled theme: {theme_id}")
        return True

    def get_categories(self) -> List[ThemeCategory]:
        """Get all theme categories."""
        themes = self.list_themes()
        return sorted(set(t.metadata.category for t in themes), key=lambda c: c.value)

    def search_themes(
        self,
        query: str = "",
        category: Optional[ThemeCategory] = None,
        builtin_only: bool = False,
    ) -> List[Theme]:
        """Search themes."""
        themes = self.list_themes(include_builtin=not builtin_only, include_user=not builtin_only)
        results = []

        for theme in themes:
            if category and theme.metadata.category != category:
                continue
            if query:
                q = query.lower()
                if q not in theme.metadata.name.lower() and q not in theme.metadata.description.lower():
                    continue
            results.append(theme)

        return results


# Built-in theme definitions
BUILTIN_THEMES = {
    "obsidian-green": {
        "name": "Obsidian Green",
        "description": "Dark theme with emerald accents for reduced eye strain",
        "category": ThemeCategory.DARK,
        "author": "HostingDeployer Team",
        "version": "1.0.0",
        "compatible_versions": ["v1", "v2"],
        "colors": {
            "primary": "#10b981",
            "primary_hover": "#059669",
            "secondary": "#064e3b",
            "background": "#0f172a",
            "surface": "#1e293b",
            "surface_hover": "#334155",
            "text_primary": "#f1f5f9",
            "text_secondary": "#94a3b8",
            "border": "#334155",
            "accent": "#10b981",
            "success": "#10b981",
            "warning": "#f59e0b",
            "error": "#ef4444",
        },
    },
    "midnight-blue": {
        "name": "Midnight Blue",
        "description": "Deep blue professional theme for late-night administration",
        "category": ThemeCategory.DARK,
        "author": "HostingDeployer Team",
        "version": "1.0.0",
        "compatible_versions": ["v1", "v2"],
        "colors": {
            "primary": "#3b82f6",
            "primary_hover": "#2563eb",
            "secondary": "#1e3a5f",
            "background": "#0c1522",
            "surface": "#162540",
            "surface_hover": "#1e3a5f",
            "text_primary": "#e2e8f0",
            "text_secondary": "#94a3b8",
            "border": "#1e3a5f",
            "accent": "#3b82f6",
            "success": "#10b981",
            "warning": "#f59e0b",
            "error": "#ef4444",
        },
    },
    "pure-light": {
        "name": "Pure Light",
        "description": "Clean light theme with high contrast for accessibility",
        "category": ThemeCategory.LIGHT,
        "author": "HostingDeployer Team",
        "version": "1.0.0",
        "compatible_versions": ["v1", "v2"],
        "colors": {
            "primary": "#2563eb",
            "primary_hover": "#1d4ed8",
            "secondary": "#e2e8f0",
            "background": "#ffffff",
            "surface": "#f8fafc",
            "surface_hover": "#f1f5f9",
            "text_primary": "#0f172a",
            "text_secondary": "#475569",
            "border": "#e2e8f0",
            "accent": "#2563eb",
            "success": "#059669",
            "warning": "#d97706",
            "error": "#dc2626",
        },
    },
    "purple-night": {
        "name": "Purple Night",
        "description": "Gaming-inspired dark theme with purple accents",
        "category": ThemeCategory.GAMING,
        "author": "HostingDeployer Team",
        "version": "1.0.0",
        "compatible_versions": ["v1", "v2"],
        "colors": {
            "primary": "#a855f7",
            "primary_hover": "#9333ea",
            "secondary": "#3b0764",
            "background": "#0d061a",
            "surface": "#1a0a2e",
            "surface_hover": "#2d1340",
            "text_primary": "#f5f0ff",
            "text_secondary": "#c4b5fd",
            "border": "#3b0764",
            "accent": "#a855f7",
            "success": "#10b981",
            "warning": "#f59e0b",
            "error": "#ef4444",
        },
    },
}


def initialize_builtin_themes(target_dir: Optional[Path] = None) -> None:
    """Create built-in theme files if they don't exist."""
    base = Path(target_dir) if target_dir is not None else BUILTIN_THEMES_DIR
    for theme_id, data in BUILTIN_THEMES.items():
        theme_dir = base / theme_id
        theme_dir.mkdir(parents=True, exist_ok=True)

        metadata_file = theme_dir / "theme.json"
        if not metadata_file.exists():
            serializable = dict(data)
            category = serializable.get("category")
            if hasattr(category, "value"):
                serializable["category"] = category.value
            metadata_file.write_text(json.dumps(serializable, indent=2), encoding="utf-8")

        # Create base CSS
        css_content = generate_theme_css(data)
        (theme_dir / "theme.css").write_text(css_content, encoding="utf-8")


def generate_theme_css(data: Dict[str, Any]) -> str:
    """Generate CSS from theme data."""
    colors = data.get("colors", {})
    css_vars = "\n".join(f"  --{k.replace('_', '-')}: {v};" for k, v in colors.items())

    return f""":root {{
{css_vars}
}}

/* Base theme styles */
body {{
  background-color: var(--background);
  color: var(--text-primary);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
}}

/* Panel header */
.p-panel-header {{
  background-color: var(--surface);
  border-bottom: 1px solid var(--border);
}}

/* Sidebar */
.p-sidebar {{
  background-color: var(--background);
  border-right: 1px solid var(--border);
}}

/* Cards */
.p-card {{
  background-color: var(--surface);
  border: 1px solid var(--border);
  border-radius: 0.5rem;
}}

/* Buttons */
.p-button--primary {{
  background-color: var(--primary);
  color: white;
}}
.p-button--primary:hover {{
  background-color: var(--primary-hover);
}}

/* Tables */
.p-table {{
  border-color: var(--border);
}}
.p-table th {{
  background-color: var(--surface);
  color: var(--text-primary);
}}
.p-table tr:hover {{
  background-color: var(--surface-hover);
}}

/* Forms */
.p-input {{
  background-color: var(--surface);
  border: 1px solid var(--border);
  color: var(--text-primary);
}}
.p-input:focus {{
  border-color: var(--primary);
  box-shadow: 0 0 0 2px var(--primary);
}}

/* Alerts */
.p-alert--success {{
  background-color: var(--success);
  color: white;
}}
.p-alert--warning {{
  background-color: var(--warning);
  color: white;
}}
.p-alert--error {{
  background-color: var(--error);
  color: white;
}}

/* Scrollbars */
::-webkit-scrollbar {{
  width: 8px;
  height: 8px;
}}
::-webkit-scrollbar-track {{
  background: var(--background);
}}
::-webkit-scrollbar-thumb {{
  background: var(--border);
  border-radius: 4px;
}}
::-webkit-scrollbar-thumb:hover {{
  background: var(--text-secondary);
}}
"""