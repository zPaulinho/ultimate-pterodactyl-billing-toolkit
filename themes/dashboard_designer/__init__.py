"""Dashboard Designer for Pterodactyl Panel."""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class CardSize(str, Enum):
    """Dashboard card sizes."""
    SMALL = "small"      # 1x1
    MEDIUM = "medium"    # 2x1
    LARGE = "large"      # 2x2
    WIDE = "wide"        # 4x1
    FULL = "full"        # Full width


class CardVisibility(str, Enum):
    """Card visibility options."""
    VISIBLE = "visible"
    HIDDEN = "hidden"
    COLLAPSED = "collapsed"


class LayoutDensity(str, Enum):
    """Dashboard layout density."""
    COMPACT = "compact"
    COMFORTABLE = "comfortable"
    SPACIOUS = "spacious"


@dataclass
class DashboardCard:
    """Dashboard card configuration."""
    id: str
    title: str
    component: str  # Component type: stats, servers, resources, activity, etc.
    size: CardSize = CardSize.MEDIUM
    position: int = 0  # Grid position
    visibility: CardVisibility = CardVisibility.VISIBLE
    config: Dict[str, Any] = field(default_factory=dict)
    refresh_interval: int = 30  # seconds


@dataclass
class DashboardLayout:
    """Dashboard layout configuration."""
    cards: List[DashboardCard] = field(default_factory=list)
    columns: int = 4  # Grid columns
    density: LayoutDensity = LayoutDensity.COMFORTABLE
    gap: str = "1rem"
    responsive_breakpoints: Dict[str, int] = field(default_factory=lambda: {
        "mobile": 1,
        "tablet": 2,
        "desktop": 4,
    })


# Default card configurations
DEFAULT_CARDS = [
    DashboardCard(
        id="stats-overview",
        title="System Overview",
        component="stats-overview",
        size=CardSize.LARGE,
        position=0,
        config={"show_cpu": True, "show_memory": True, "show_disk": True, "show_network": True},
    ),
    DashboardCard(
        id="server-status",
        title="Server Status",
        component="server-status",
        size=CardSize.MEDIUM,
        position=1,
        config={"show_offline": True, "max_servers": 10},
    ),
    DashboardCard(
        id="resource-usage",
        title="Resource Usage",
        component="resource-usage",
        size=CardSize.MEDIUM,
        position=2,
        config={"period": "1h", "metrics": ["cpu", "memory", "disk", "network"]},
    ),
    DashboardCard(
        id="recent-activity",
        title="Recent Activity",
        component="recent-activity",
        size=CardSize.WIDE,
        position=3,
        config={"limit": 20, "types": ["server_create", "server_delete", "server_start", "server_stop"]},
    ),
    DashboardCard(
        id="quick-actions",
        title="Quick Actions",
        component="quick-actions",
        size=CardSize.SMALL,
        position=4,
        config={"actions": ["create_server", "view_all_servers", "create_node", "view_allocations"]},
    ),
    DashboardCard(
        id="system-health",
        title="System Health",
        component="system-health",
        size=CardSize.SMALL,
        position=5,
        config={"checks": ["docker", "database", "redis", "wings"]},
    ),
]


class DashboardDesigner:
    """Customizes Pterodactyl Panel dashboard layout and cards."""

    def __init__(self) -> None:
        self.layouts: Dict[str, DashboardLayout] = {
            "default": DashboardLayout(cards=copy.deepcopy(DEFAULT_CARDS)),
            "minimal": DashboardLayout(
                cards=copy.deepcopy([c for c in DEFAULT_CARDS if c.id in ["stats-overview", "server-status", "quick-actions"]]),
                density=LayoutDensity.COMPACT,
            ),
            "admin": DashboardLayout(
                cards=copy.deepcopy(DEFAULT_CARDS),
                density=LayoutDensity.SPACIOUS,
            ),
            "operator": DashboardLayout(
                cards=copy.deepcopy([c for c in DEFAULT_CARDS if c.id in ["server-status", "recent-activity", "system-health"]]),
                density=LayoutDensity.COMFORTABLE,
            ),
        }

    def list_layouts(self) -> Dict[str, str]:
        """List available dashboard layouts."""
        return {
            "default": "Standard dashboard with all cards",
            "minimal": "Compact dashboard with essential cards only",
            "admin": "Full dashboard with spacious layout for administrators",
            "operator": "Operator-focused dashboard with server management cards",
        }

    def get_layout(self, name: str) -> Optional[DashboardLayout]:
        """Get layout by name."""
        return self.layouts.get(name)

    def create_custom_layout(
        self,
        name: str,
        cards: List[DashboardCard],
        density: LayoutDensity = LayoutDensity.COMFORTABLE,
        columns: int = 4,
    ) -> DashboardLayout:
        """Create a custom dashboard layout."""
        if columns < 1:
            raise ValueError("columns must be >= 1")
        layout = DashboardLayout(
            cards=list(cards),
            columns=columns,
            density=density,
        )
        self.layouts[name] = layout
        return layout

    def add_card(self, layout_name: str, card: DashboardCard) -> bool:
        """Add a card to a layout."""
        layout = self.layouts.get(layout_name)
        if not layout:
            return False
        layout.cards.append(card)
        return True

    def remove_card(self, layout_name: str, card_id: str) -> bool:
        """Remove a card from a layout."""
        layout = self.layouts.get(layout_name)
        if not layout:
            return False
        layout.cards = [c for c in layout.cards if c.id != card_id]
        return True

    def reorder_cards(self, layout_name: str, card_ids: List[str]) -> bool:
        """Reorder cards in a layout."""
        layout = self.layouts.get(layout_name)
        if not layout:
            return False

        card_map = {c.id: c for c in layout.cards}
        new_cards = []
        for card_id in card_ids:
            if card_id in card_map:
                new_cards.append(card_map[card_id])

        # Add any cards not in the new order
        for card in layout.cards:
            if card.id not in card_ids:
                new_cards.append(card)

        layout.cards = new_cards
        return True

    def update_card(self, layout_name: str, card_id: str, updates: Dict[str, Any]) -> bool:
        """Update card configuration."""
        layout = self.layouts.get(layout_name)
        if not layout:
            return False

        for card in layout.cards:
            if card.id == card_id:
                for key, value in updates.items():
                    if hasattr(card, key):
                        setattr(card, key, value)
                return True
        return False

    def generate_dashboard_css(self, layout: DashboardLayout, color_scheme: Optional[Dict[str, str]] = None) -> str:
        """Generate CSS for dashboard layout."""
        colors = color_scheme or {
            "primary": "#3b82f6",
            "background": "#f8fafc",
            "surface": "#ffffff",
            "border": "#e2e8f0",
            "text-primary": "#0f172a",
        }

        density_spacing = {
            "compact": "0.5rem",
            "comfortable": "1rem",
            "spacious": "1.5rem",
        }

        root_block = ""
        if color_scheme:
            var_names = {
                "primary": "--primary",
                "background": "--background",
                "surface": "--surface",
                "border": "--border",
                "text-primary": "--text-primary",
                "text_primary": "--text-primary",
            }
            declarations = [
                f"  {var_names[k]}: {v};"
                for k, v in colors.items()
                if k in var_names
            ]
            if declarations:
                root_block = ":root {\n" + "\n".join(declarations) + "\n}\n"

        gap = density_spacing.get(layout.density.value, "1rem")
        cols = layout.columns

        css = f"""
/* Dashboard Layout */
.dashboard-grid {{
  display: grid;
  grid-template-columns: repeat({cols}, 1fr);
  gap: {gap};
  padding: {gap};
}}

/* Card Sizes */
.dashboard-card--small {{ grid-column: span 1; grid-row: span 1; }}
.dashboard-card--medium {{ grid-column: span 2; grid-row: span 1; }}
.dashboard-card--large {{ grid-column: span 2; grid-row: span 2; }}
.dashboard-card--wide {{ grid-column: span 4; grid-row: span 1; }}
.dashboard-card--full {{ grid-column: span 4; grid-row: span 1; }}

/* Responsive */
@media (max-width: 640px) {{
  .dashboard-grid {{ grid-template-columns: 1fr; }}
  .dashboard-card--medium, .dashboard-card--large, .dashboard-card--wide, .dashboard-card--full {{ grid-column: span 1; }}
}}

@media (min-width: 641px) and (max-width: 1024px) {{
  .dashboard-grid {{ grid-template-columns: repeat(2, 1fr); }}
  .dashboard-card--large, .dashboard-card--wide, .dashboard-card--full {{ grid-column: span 2; }}
  .dashboard-card--medium {{ grid-column: span 2; }}
}}

@media (min-width: 1025px) and (max-width: 1280px) {{
  .dashboard-grid {{ grid-template-columns: repeat({min(cols, 3)}, 1fr); }}
}}

.card-hidden {{ display: none; }}
.card-collapsed .card-content {{ display: none; }}

.dashboard-card {{
  background: var(--surface, #ffffff);
  border: 1px solid var(--border, #e2e8f0);
  border-radius: 0.75rem;
  padding: 1.5rem;
  transition: box-shadow 0.2s, transform 0.2s;
}}

.dashboard-card:hover {{
  box-shadow: 0 4px 6px -1px rgb(0 0 0 / 0.1);
  transform: translateY(-1px);
}}

.card-header {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1rem;
  padding-bottom: 0.75rem;
  border-bottom: 1px solid var(--border, #e2e8f0);
}}

.card-title {{
  font-size: 1.125rem;
  font-weight: 600;
  color: var(--text-primary, #0f172a);
}}

.card-actions {{ display: flex; gap: 0.5rem; }}

.card-content {{ transition: opacity 0.2s, height 0.2s; }}

.stat-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 1rem;
}}

.stat-item {{
  text-align: center;
  padding: 1rem;
  background: var(--surface, #f8fafc);
  border-radius: 0.5rem;
  border: 1px solid var(--border, #e2e8f0);
}}

.stat-value {{
  font-size: 2rem;
  font-weight: 700;
  color: var(--primary, #3b82f6);
}}

.stat-label {{
  font-size: 0.875rem;
  color: var(--text-secondary, #64748b);
  margin-top: 0.25rem;
}}

.server-list {{
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}}

.server-item {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.75rem;
  background: var(--surface, #f8fafc);
  border-radius: 0.5rem;
  border: 1px solid var(--border, #e2e8f0);
}}

.server-status {{
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  padding: 0.25rem 0.5rem;
  border-radius: 9999px;
  font-size: 0.75rem;
  font-weight: 500;
}}

.server-status--running {{ background: #dcfce7; color: #166534; }}
.server-status--stopped {{ background: #fee2e2; color: #991b1b; }}
.server-status--starting {{ background: #fef3c7; color: #92400e; }}
.server-status--error {{ background: #fee2e2; color: #991b1b; }}

.resource-chart {{
  height: 200px;
  width: 100%;
}}

.activity-list {{
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}}

.activity-item {{
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.75rem;
  background: var(--surface, #f8fafc);
  border-radius: 0.5rem;
  border: 1px solid var(--border, #e2e8f0);
}}

.activity-icon {{
  width: 2.5rem;
  height: 2.5rem;
  border-radius: 0.5rem;
  display: flex;
  align-items: center;
  justify-content: center;
}}

.activity-content {{
  flex: 1;
  min-width: 0;
}}

.activity-title {{
  font-weight: 500;
  color: var(--text-primary, #0f172a);
}}

.activity-time {{
  font-size: 0.75rem;
  color: var(--text-secondary, #64748b);
}}

.quick-action-buttons {{
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 0.5rem;
}}

.quick-action-btn {{
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.375rem;
  padding: 1rem;
  background: var(--surface, #f8fafc);
  border: 1px solid var(--border, #e2e8f0);
  border-radius: 0.5rem;
  cursor: pointer;
  transition: all 0.2s;
}}

.quick-action-btn:hover {{
  border-color: var(--primary, #3b82f6);
  background: var(--surface-hover, #f1f5f9);
}}

.health-checks {{
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}}

.health-item {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.75rem;
  background: var(--surface, #f8fafc);
  border-radius: 0.5rem;
  border: 1px solid var(--border, #e2e8f0);
}}

.health-status {{
  width: 0.75rem;
  height: 0.75rem;
  border-radius: 50%;
}}

.health-status--healthy {{ background: #10b981; }}
.health-status--warning {{ background: #f59e0b; }}
.health-status--error {{ background: #ef4444; }}
"""

        return root_block + css

    def apply_dashboard_layout(
        self,
        panel_dir: Path,
        layout_name: str = "default",
        color_scheme: Optional[Dict[str, str]] = None,
    ) -> bool:
        """Apply dashboard layout to Panel."""
        try:
            layout = self.get_layout(layout_name)
            if not layout:
                logger.error(f"Layout '{layout_name}' not found")
                return False

            css = self.generate_dashboard_css(layout, color_scheme)

            # Write dashboard CSS
            css_dir = Path(panel_dir) / "public" / "assets" / "css"
            css_dir.mkdir(parents=True, exist_ok=True)

            dashboard_css = Path(panel_dir) / "public" / "assets" / "css" / "dashboard-custom.css"
            dashboard_css.write_text(css, encoding="utf-8")

            # Inject into Panel
            self._inject_dashboard_css(Path(panel_dir))

            return True
        except Exception as e:
            logger.error(f"Failed to apply dashboard layout: {e}")
            return False

    def _inject_dashboard_css(self, panel_dir: Path) -> None:
        """Inject dashboard CSS into Panel."""
        custom_css = Path(panel_dir) / "public" / "assets" / "css" / "custom.css"
        dashboard_css = Path(panel_dir) / "public" / "assets" / "css" / "dashboard-custom.css"

        if dashboard_css.exists():
            custom_css.parent.mkdir(parents=True, exist_ok=True)
            if custom_css.exists():
                existing = custom_css.read_text(encoding="utf-8")
                if "dashboard-custom.css" not in existing:
                    if existing and not existing.endswith("\n"):
                        existing += "\n"
                    custom_css.write_text(existing + "@import 'dashboard-custom.css';\n", encoding="utf-8")
            else:
                custom_css.write_text("@import 'dashboard-custom.css';\n", encoding="utf-8")

    def export_layout(self, layout_name: str, output_path: Path) -> bool:
        """Export layout as JSON."""
        layout = self.get_layout(layout_name)
        if not layout:
            return False

        try:
            import json
            data = {
                "name": layout_name,
                "columns": layout.columns,
                "density": layout.density.value,
                "gap": layout.gap,
                "responsive_breakpoints": layout.responsive_breakpoints,
                "cards": [
                    {
                        "id": c.id,
                        "title": c.title,
                        "component": c.component,
                        "size": c.size.value,
                        "position": c.position,
                        "visibility": c.visibility.value,
                        "config": c.config,
                        "refresh_interval": c.refresh_interval,
                    }
                    for c in layout.cards
                ],
            }
            Path(output_path).write_text(json.dumps(data, indent=2), encoding="utf-8")
            return True
        except Exception as e:
            logger.error(f"Failed to export layout: {e}")
            return False

    def import_layout(self, input_path: Path, name: Optional[str] = None) -> Optional[str]:
        """Import layout from JSON."""
        try:
            import json
            data = json.loads(input_path.read_text())

            cards = []
            for c in data.get("cards", []):
                cards.append(DashboardCard(
                    id=c["id"],
                    title=c["title"],
                    component=c["component"],
                    size=CardSize(c["size"]),
                    position=c["position"],
                    visibility=CardVisibility(c["visibility"]),
                    config=c["config"],
                    refresh_interval=c["refresh_interval"],
                ))

            layout_name = name or data.get("name", "imported")
            self.layouts[layout_name] = DashboardLayout(
                cards=cards,
                columns=data.get("columns", 4),
                density=LayoutDensity(data.get("density", "comfortable")),
                gap=data.get("gap", "1rem"),
                responsive_breakpoints=data.get("responsive_breakpoints", {}),
            )
            return layout_name
        except Exception as e:
            logger.error(f"Failed to import layout: {e}")
            return None


# Card component configurations
CARD_COMPONENTS = {
    "stats-overview": {
        "name": "System Overview",
        "description": "CPU, Memory, Disk, Network overview",
        "default_size": CardSize.LARGE,
        "config_schema": {
            "show_cpu": {"type": "boolean", "default": True},
            "show_memory": {"type": "boolean", "default": True},
            "show_disk": {"type": "boolean", "default": True},
            "show_network": {"type": "boolean", "default": True},
        },
    },
    "server-status": {
        "name": "Server Status",
        "description": "List of servers with status indicators",
        "default_size": CardSize.MEDIUM,
        "config_schema": {
            "show_offline": {"type": "boolean", "default": True},
            "max_servers": {"type": "integer", "default": 10, "min": 1, "max": 50},
        },
    },
    "resource-usage": {
        "name": "Resource Usage",
        "description": "Real-time resource usage charts",
        "default_size": CardSize.MEDIUM,
        "config_schema": {
            "period": {"type": "string", "default": "1h", "enum": ["15m", "1h", "6h", "24h", "7d"]},
            "metrics": {"type": "array", "items": {"type": "string", "enum": ["cpu", "memory", "disk", "network"]}, "default": ["cpu", "memory", "disk", "network"]},
        },
    },
    "recent-activity": {
        "name": "Recent Activity",
        "description": "Recent server actions and events",
        "default_size": CardSize.WIDE,
        "config_schema": {
            "limit": {"type": "integer", "default": 20, "min": 5, "max": 100},
            "types": {"type": "array", "items": {"type": "string"}, "default": []},
        },
    },
    "quick-actions": {
        "name": "Quick Actions",
        "description": "Common administrative actions",
        "default_size": CardSize.SMALL,
        "config_schema": {
            "actions": {"type": "array", "items": {"type": "string"}, "default": ["create_server", "view_all_servers"]},
        },
    },
    "system-health": {
        "name": "System Health",
        "description": "Docker, Database, Redis, Wings health checks",
        "default_size": CardSize.SMALL,
        "config_schema": {
            "checks": {"type": "array", "items": {"type": "string", "enum": ["docker", "database", "redis", "wings"]}, "default": ["docker", "database", "redis", "wings"]},
        },
    },
    "server-resources": {
        "name": "Server Resources",
        "description": "Per-server resource allocation",
        "default_size": CardSize.MEDIUM,
        "config_schema": {
            "server_id": {"type": "integer", "default": 0},
            "show_limits": {"type": "boolean", "default": True},
        },
    },
    "backup-status": {
        "name": "Backup Status",
        "description": "Recent backup status and schedule",
        "default_size": CardSize.MEDIUM,
        "config_schema": {
            "limit": {"type": "integer", "default": 10},
        },
    },
}