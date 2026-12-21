"""Sidebar Manager for Pterodactyl Panel navigation."""

from __future__ import annotations

import copy
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_CSS_UNSAFE = re.compile(r"[;{}\r\n]+")
MAX_SIDEBAR_ITEMS = 500

DEFAULT_SIDEBAR_COLORS: Dict[str, str] = {
    "primary": "#3b82f6",
    "background": "#0f172a",
    "surface": "#1e293b",
    "surface-hover": "#334155",
    "text-primary": "#f1f5f9",
    "text-secondary": "#94a3b8",
    "border": "#334155",
    "accent": "#3b82f6",
}


def _safe_id(value: str) -> bool:
    return bool(isinstance(value, str) and value and _SAFE_ID.match(value) and ".." not in value)


def _css_value(value: Any, default: str) -> str:
    text = _CSS_UNSAFE.sub(" ", str(value)).strip() if value is not None else ""
    return text or default


def _resolve_colors(color_scheme: Optional[Dict[str, str]]) -> Dict[str, str]:
    merged = dict(DEFAULT_SIDEBAR_COLORS)
    if color_scheme:
        for key, default in DEFAULT_SIDEBAR_COLORS.items():
            if key in color_scheme:
                merged[key] = _css_value(color_scheme[key], default)
    return merged


class SidebarSection(str, Enum):
    """Sidebar section identifiers."""
    MAIN = "main"
    ADMIN = "admin"
    SETTINGS = "settings"
    CUSTOM = "custom"


@dataclass
class SidebarItem:
    """Sidebar navigation item."""
    id: str
    label: str
    icon: str  # Lucide icon name or custom SVG
    route: Optional[str] = None
    section: SidebarSection = SidebarSection.MAIN
    children: List["SidebarItem"] = field(default_factory=list)
    order: int = 0
    visible: bool = True
    permissions: List[str] = field(default_factory=list)
    badge: Optional[str] = None
    badge_color: str = "primary"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "icon": self.icon,
            "route": self.route,
            "section": self.section.value,
            "children": [c.to_dict() for c in self.children],
            "order": self.order,
            "visible": self.visible,
            "permissions": self.permissions,
            "badge": self.badge,
            "badge_color": self.badge_color,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SidebarItem":
        return cls(
            id=data["id"],
            label=data["label"],
            icon=data["icon"],
            route=data.get("route"),
            section=SidebarSection(data.get("section", "main")),
            children=[cls.from_dict(c) for c in data.get("children", [])],
            order=data.get("order", 0),
            visible=data.get("visible", True),
            permissions=data.get("permissions", []),
            badge=data.get("badge"),
            badge_color=data.get("badge_color", "primary"),
        )


# Default sidebar configurations for Pterodactyl v1 and v2
DEFAULT_SIDEBAR_V1 = [
    SidebarItem(id="dashboard", label="Dashboard", icon="layout-dashboard", route="/admin", order=0),
    SidebarItem(id="servers", label="Servers", icon="server", route="/admin/servers", order=1),
    SidebarItem(id="users", label="Users", icon="users", route="/admin/users", order=2),
    SidebarItem(id="nodes", label="Nodes", icon="server-cog", route="/admin/nodes", order=3),
    SidebarItem(id="allocations", label="Allocations", icon="network", route="/admin/allocations", order=4),
    SidebarItem(
        id="settings",
        label="Settings",
        icon="settings",
        route="/admin/settings",
        section=SidebarSection.SETTINGS,
        order=0,
        children=[
            SidebarItem(id="general", label="General", icon="settings", route="/admin/settings", order=0),
            SidebarItem(id="theme", label="Theme", icon="palette", route="/admin/settings/theme", order=1),
            SidebarItem(id="mail", label="Mail", icon="mail", route="/admin/settings/mail", order=2),
            SidebarItem(id="api", label="API", icon="key", route="/admin/settings/api", order=3),
        ],
    ),
]

DEFAULT_SIDEBAR_V2 = [
    SidebarItem(id="dashboard", label="Dashboard", icon="layout-dashboard", route="/admin", order=0),
    SidebarItem(
        id="servers",
        label="Servers",
        icon="server",
        route="/admin/servers",
        order=1,
        children=[
            SidebarItem(id="servers-list", label="All Servers", icon="list", route="/admin/servers", order=0),
            SidebarItem(id="create-server", label="Create Server", icon="plus", route="/admin/servers/create", order=1),
            SidebarItem(id="server-templates", label="Templates", icon="layout-template", route="/admin/servers/templates", order=2),
        ],
    ),
    SidebarItem(
        id="locations",
        label="Locations",
        icon="map-pin",
        route="/admin/locations",
        order=2,
    ),
    SidebarItem(
        id="nests",
        label="Nests & Eggs",
        icon="package",
        route="/admin/nests",
        order=3,
    ),
    SidebarItem(id="users", label="Users", icon="users", route="/admin/users", order=4),
    SidebarItem(id="nodes", label="Nodes", icon="server-cog", route="/admin/nodes", order=5),
    SidebarItem(id="allocations", label="Allocations", icon="network", route="/admin/allocations", order=6),
    SidebarItem(id="database-hosts", label="Database Hosts", icon="database", route="/admin/database-hosts", order=7),
    SidebarItem(
        id="settings",
        label="Settings",
        icon="settings",
        route="/admin/settings",
        section=SidebarSection.SETTINGS,
        order=0,
        children=[
            SidebarItem(id="general", label="General", icon="settings", route="/admin/settings", order=0),
            SidebarItem(id="theme", label="Theme", icon="palette", route="/admin/settings/theme", order=1),
            SidebarItem(id="mail", label="Mail", icon="mail", route="/admin/settings/mail", order=2),
            SidebarItem(id="api", label="API", icon="key", route="/admin/settings/api", order=3),
            SidebarItem(id="security", label="Security", icon="shield", route="/admin/settings/security", order=4),
        ],
    ),
]


class SidebarManager:
    """Manages sidebar navigation for Pterodactyl Panel."""

    def __init__(self) -> None:
        self.configs: Dict[str, List[SidebarItem]] = {
            "v1": copy.deepcopy(DEFAULT_SIDEBAR_V1),
            "v2": copy.deepcopy(DEFAULT_SIDEBAR_V2),
        }

    def get_sidebar(self, panel_version: str = "v2") -> List[SidebarItem]:
        """Get a defensive copy of the sidebar configuration for a panel version."""
        configured = self.configs.get(panel_version)
        if configured is None:
            return []
        return copy.deepcopy(configured)

    def get_sidebar_dict(self, panel_version: str = "v2") -> List[Dict[str, Any]]:
        """Get sidebar as list of dicts."""
        return [item.to_dict() for item in self.get_sidebar(panel_version)]

    def add_item(
        self,
        panel_version: str,
        item: SidebarItem,
        parent_id: Optional[str] = None,
    ) -> bool:
        """Add a new sidebar item."""
        sidebar = self.configs.get(panel_version)
        if not sidebar or not isinstance(item, SidebarItem):
            return False
        if not _safe_id(item.id) or self._find_item(sidebar, item.id) is not None:
            return False
        if self._count_items(sidebar) >= MAX_SIDEBAR_ITEMS:
            return False

        if parent_id:
            parent = self._find_item(sidebar, parent_id)
            if not parent:
                return False
            parent.children.append(item)
        else:
            sidebar.append(item)

        self._reorder(sidebar)
        return True

    def remove_item(self, panel_version: str, item_id: str) -> bool:
        """Remove a sidebar item (recursively)."""
        sidebar = self.configs.get(panel_version)
        if not sidebar:
            return False
        return self._detach(sidebar, item_id)

    def update_item(self, panel_version: str, item_id: str, updates: Dict[str, Any]) -> bool:
        """Update a sidebar item."""
        sidebar = self.configs.get(panel_version)
        if not sidebar:
            return False

        item = self._find_item(sidebar, item_id)
        if not item or not isinstance(updates, dict):
            return False

        allowed = {
            "label", "icon", "route", "section", "order",
            "visible", "permissions", "badge", "badge_color",
        }
        for key, value in updates.items():
            if key not in allowed:
                continue
            if key == "section":
                try:
                    value = value if isinstance(value, SidebarSection) else SidebarSection(value)
                except ValueError:
                    return False
            elif key == "order":
                if not isinstance(value, int) or isinstance(value, bool):
                    return False
            elif key in {"visible"}:
                if not isinstance(value, bool):
                    return False
            elif key == "permissions":
                if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
                    return False
            setattr(item, key, value)

        return True

    def move_item(
        self,
        panel_version: str,
        item_id: str,
        new_parent_id: Optional[str] = None,
        new_order: Optional[int] = None,
    ) -> bool:
        """Move a sidebar item to new parent/order."""
        sidebar = self.configs.get(panel_version)
        if not sidebar:
            return False

        item = self._find_item(sidebar, item_id)
        if not item:
            return False

        parent: Optional[SidebarItem] = None
        if new_parent_id is not None:
            if new_parent_id == item_id:
                return False
            parent = self._find_item(sidebar, new_parent_id)
            if not parent:
                return False
            # Refuse moving an item inside its own subtree (would orphan a cycle).
            if self._find_item([item], new_parent_id) is not None:
                return False

        if new_order is not None and (not isinstance(new_order, int) or isinstance(new_order, bool)):
            return False

        # Validate destination before detaching so a failure never loses the item.
        if not self._detach(sidebar, item_id):
            return False

        if parent is not None:
            parent.children.append(item)
        else:
            sidebar.append(item)

        if new_order is not None:
            item.order = new_order
            self._reorder(sidebar)

        return True

    def reorder_items(self, panel_version: str, item_ids: List[str]) -> bool:
        """Reorder top-level sidebar items."""
        sidebar = self.configs.get(panel_version)
        if not sidebar or not isinstance(item_ids, list):
            return False

        item_map = {item.id: item for item in sidebar}
        new_sidebar: List[SidebarItem] = []
        seen: set[str] = set()
        for item_id in item_ids:
            if item_id in item_map and item_id not in seen:
                new_sidebar.append(item_map[item_id])
                seen.add(item_id)

        # Add any items not in the new order
        for item in sidebar:
            if item.id not in seen:
                new_sidebar.append(item)

        self.configs[panel_version] = new_sidebar
        return True

    def set_visibility(self, panel_version: str, item_id: str, visible: bool) -> bool:
        """Set item visibility."""
        sidebar = self.configs.get(panel_version)
        if not sidebar:
            return False

        item = self._find_item(sidebar, item_id)
        if not item:
            return False

        item.visible = visible
        return True

    def set_badge(self, panel_version: str, item_id: str, badge: str, color: str = "primary") -> bool:
        """Set item badge."""
        sidebar = self.configs.get(panel_version)
        if not sidebar:
            return False

        item = self._find_item(sidebar, item_id)
        if not item:
            return False

        item.badge = badge
        item.badge_color = color
        return True

    def _find_item(self, sidebar: List[SidebarItem], item_id: str) -> Optional[SidebarItem]:
        """Find item by ID recursively."""
        for item in sidebar:
            if item.id == item_id:
                return item
            found = self._find_item(item.children, item_id)
            if found:
                return found
        return None

    def _detach(self, sidebar: List[SidebarItem], item_id: str) -> bool:
        """Remove an item from anywhere in the tree, returning whether it existed."""
        for index, item in enumerate(sidebar):
            if item.id == item_id:
                sidebar.pop(index)
                return True
            if self._detach(item.children, item_id):
                return True
        return False

    @staticmethod
    def _count_items(sidebar: List[SidebarItem]) -> int:
        return sum(1 + SidebarManager._count_items(item.children) for item in sidebar)

    def _reorder(self, sidebar: List[SidebarItem]) -> None:
        """Reorder items by order field."""
        sidebar.sort(key=lambda x: x.order)
        for item in sidebar:
            item.children.sort(key=lambda x: x.order)
            self._reorder(item.children)

    def generate_sidebar_css(self, panel_version: str = "v2", color_scheme: Optional[Dict[str, str]] = None) -> str:
        """Generate CSS for sidebar."""
        colors = _resolve_colors(color_scheme)

        return f"""
/* Sidebar Styles */
.sidebar {{
  background: var(--sidebar-bg, {colors['background']});
  border-right: 1px solid var(--sidebar-border, {colors['border']});
  height: 100vh;
  display: flex;
  flex-direction: column;
}}

.sidebar-section {{
  padding: 0.75rem 0;
  border-bottom: 1px solid var(--sidebar-border, {colors['border']});
}}

.sidebar-section:last-child {{
  border-bottom: none;
}}

.sidebar-section-title {{
  font-size: 0.625rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--sidebar-text-muted, {colors['text-secondary']});
  padding: 0 1rem;
  margin-bottom: 0.25rem;
}}

.sidebar-item {{
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.5rem 1rem;
  border-radius: 0.5rem;
  color: var(--sidebar-text, {colors['text-primary']});
  text-decoration: none;
  transition: background 0.15s, color 0.15s;
  position: relative;
}}

.sidebar-item:hover {{
  background: var(--sidebar-hover, {colors['surface-hover']});
  color: var(--sidebar-text-hover, {colors['text-primary']});
}}

.sidebar-item.active {{
  background: color-mix(in srgb, var(--sidebar-active, {colors['primary']}) 12%, transparent);
  color: var(--sidebar-active-text, {colors['primary']});
}}

.sidebar-item.hidden {{
  display: none;
}}

.sidebar-item-icon {{
  width: 1.25rem;
  height: 1.25rem;
  flex-shrink: 0;
}}

.sidebar-item-label {{
  flex: 1;
  font-size: 0.875rem;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}

.sidebar-item-badge {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 1.25rem;
  height: 1.25rem;
  padding: 0 0.375rem;
  font-size: 0.625rem;
  font-weight: 600;
  border-radius: 9999px;
  background: var(--sidebar-badge-bg, var(--primary));
  color: var(--sidebar-badge-text, white);
}}

.sidebar-item-badge--warning {{ background: #f59e0b; }}
.sidebar-item-badge--error {{ background: #ef4444; }}
.sidebar-item-badge--success {{ background: #10b981; }}

.sidebar-collapsible {{
  display: flex;
  align-items: center;
  justify-content: space-between;
}}

.sidebar-collapsible-toggle {{
  width: 1.25rem;
  height: 1.25rem;
  color: var(--sidebar-text-muted, {colors['text-secondary']});
  transition: transform 0.2s;
}}

.sidebar-item.open .sidebar-collapsible-toggle {{
  transform: rotate(90deg);
}}

.sidebar-children {{
  padding-left: 2.5rem;
  border-left: 1px solid var(--sidebar-border, {colors['border']});
  margin-left: 1.5rem;
  overflow: hidden;
  transition: max-height 0.2s ease-out;
}}

.sidebar-children.collapsed {{
  max-height: 0;
  opacity: 0;
}}

.sidebar-children:not(.collapsed) {{
  max-height: 500px;
  opacity: 1;
}}

.sidebar-child-item {{
  padding: 0.375rem 1rem;
  font-size: 0.8125rem;
}}

.sidebar-child-item:hover {{
  background: var(--sidebar-hover, {colors['surface-hover']});
}}

/* Collapsed Sidebar */
.sidebar.collapsed .sidebar-item-label,
.sidebar.collapsed .sidebar-section-title,
.sidebar.collapsed .sidebar-item-badge,
.sidebar.collapsed .sidebar-collapsible-toggle,
.sidebar.collapsed .sidebar-children {{
  display: none;
}}

.sidebar.collapsed .sidebar-item {{
  justify-content: center;
  padding: 0.5rem;
}}

.sidebar.collapsed .sidebar-item-icon {{
  margin: 0;
}}

/* Mobile */
@media (max-width: 768px) {{
  .sidebar {{
    position: fixed;
    left: 0;
    top: 0;
    bottom: 0;
    z-index: 50;
    width: 16rem;
    transform: translateX(-100%);
    transition: transform 0.3s ease;
  }}

  .sidebar.open {{
    transform: translateX(0);
  }}

  .sidebar-overlay {{
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.5);
    z-index: 40;
    opacity: 0;
    visibility: hidden;
    transition: opacity 0.3s, visibility 0.3s;
  }}

  .sidebar-overlay.visible {{
    opacity: 1;
    visibility: visible;
  }}
}}
"""

    def apply_sidebar_config(self, panel_dir: Path, panel_version: str = "v2") -> bool:
        """Apply sidebar configuration to Panel."""
        try:
            sidebar = self.get_sidebar(panel_version)
            css = self.generate_sidebar_css(panel_version)

            # Write sidebar CSS
            css_dir = Path(panel_dir) / "public" / "assets" / "css"
            css_dir.mkdir(parents=True, exist_ok=True)

            sidebar_css = Path(panel_dir) / "public" / "assets" / "css" / "sidebar-custom.css"
            sidebar_css.write_text(css, encoding="utf-8")

            # Inject into Panel
            self._inject_sidebar_css(Path(panel_dir))

            return True
        except Exception as e:
            logger.error(f"Failed to apply sidebar config: {e}")
            return False

    def _inject_sidebar_css(self, panel_dir: Path) -> None:
        """Inject sidebar CSS into Panel."""
        custom_css = Path(panel_dir) / "public" / "assets" / "css" / "custom.css"
        sidebar_css = Path(panel_dir) / "public" / "assets" / "css" / "sidebar-custom.css"
        custom_css.parent.mkdir(parents=True, exist_ok=True)

        if sidebar_css.exists():
            if custom_css.exists():
                existing = custom_css.read_text(encoding="utf-8")
                if "sidebar-custom.css" not in existing:
                    custom_css.write_text(existing + "\n@import 'sidebar-custom.css';\n", encoding="utf-8")
            else:
                custom_css.write_text("@import 'sidebar-custom.css';\n", encoding="utf-8")

    def export_config(self, panel_version: str, output_path: Path) -> bool:
        """Export sidebar config as JSON."""
        sidebar = self.get_sidebar(panel_version)
        try:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "version": panel_version,
                "items": [item.to_dict() for item in sidebar],
            }
            output_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return True
        except Exception as e:
            logger.error("Failed to export sidebar config: %s", e)
            return False

    def import_config(self, input_path: Path, panel_version: str = "v2") -> bool:
        """Import sidebar config from JSON, rejecting malformed or duplicate entries."""
        try:
            data = json.loads(Path(input_path).read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                return False
            raw_items = data["items"]
            if len(raw_items) > MAX_SIDEBAR_ITEMS:
                return False
            sidebar: List[SidebarItem] = []
            for raw in raw_items:
                if not isinstance(raw, dict):
                    return False
                item = SidebarItem.from_dict(raw)
                if not _safe_id(item.id):
                    return False
                sidebar.append(item)
            if self._count_items(sidebar) > MAX_SIDEBAR_ITEMS:
                return False

            seen: set[str] = set()

            def _unique(items: List[SidebarItem]) -> bool:
                for entry in items:
                    if not _safe_id(entry.id) or entry.id in seen or not _unique(entry.children):
                        return False
                    seen.add(entry.id)
                return True

            if not _unique(sidebar):
                return False
            self.configs[panel_version] = sidebar
            return True
        except Exception as e:
            logger.error("Failed to import sidebar config: %s", e)
            return False
