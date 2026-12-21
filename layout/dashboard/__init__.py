"""Dashboard Layout Manager for Pterodactyl Panel."""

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

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SAFE_AREA_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_CSS_UNSAFE = re.compile(r"[;{}\r\n]+")
_ALLOWED_DENSITIES = {"compact", "comfortable", "spacious"}
MAX_GRID_AREAS = 100
MAX_GRID_TRACKS = 24

DEFAULT_LAYOUT_COLORS: Dict[str, str] = {
    "background": "#f8fafc",
    "surface": "#ffffff",
    "border": "#e2e8f0",
    "primary": "#3b82f6",
    "text_primary": "#0f172a",
}


def _safe_name(value: Any) -> bool:
    return bool(isinstance(value, str) and value and _SAFE_NAME.match(value) and ".." not in value)


def _safe_area_name(value: Any) -> bool:
    return bool(isinstance(value, str) and value and _SAFE_AREA_NAME.match(value))


def _css_value(value: Any, default: str) -> str:
    text = _CSS_UNSAFE.sub(" ", str(value)).strip() if value is not None else ""
    return text or default


def _resolve_colors(color_scheme: Optional[Dict[str, str]]) -> Dict[str, str]:
    merged = dict(DEFAULT_LAYOUT_COLORS)
    if color_scheme:
        for key, default in DEFAULT_LAYOUT_COLORS.items():
            if key in color_scheme:
                merged[key] = _css_value(color_scheme[key], default)
    return merged


def _validate_areas(areas: List[GridArea]) -> None:
    if len(areas) > MAX_GRID_AREAS:
        raise ValueError("too many grid areas")
    seen: set[str] = set()
    for area in areas:
        if not isinstance(area, GridArea) or not _safe_area_name(area.name):
            raise ValueError(f"invalid grid area name: {getattr(area, 'name', area)!r}")
        if area.name in seen:
            raise ValueError(f"duplicate grid area: {area.name}")
        seen.add(area.name)
        for value in (area.row_start, area.column_start, area.row_span, area.column_span):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f"grid area {area.name} has invalid coordinates")
        if area.row_start + area.row_span > MAX_GRID_TRACKS or area.column_start + area.column_span > MAX_GRID_TRACKS:
            raise ValueError(f"grid area {area.name} exceeds maximum grid size")
    if areas:
        build_grid_template_areas(areas)


def build_grid_template_areas(areas: List[GridArea]) -> str:
    """Build a valid CSS grid-template-areas matrix from positioned areas."""
    if not areas:
        return ""
    rows = max(a.row_start + a.row_span - 1 for a in areas)
    cols = max(a.column_start + a.column_span - 1 for a in areas)
    matrix = [["." for _ in range(cols)] for _ in range(rows)]
    occupied: set[tuple[int, int]] = set()
    for area in areas:
        for r in range(area.row_start, area.row_start + area.row_span):
            for c in range(area.column_start, area.column_start + area.column_span):
                if (r, c) in occupied:
                    raise ValueError(f"grid area {area.name} overlaps another area")
                occupied.add((r, c))
                matrix[r - 1][c - 1] = area.name
    return " ".join('"' + " ".join(row) + '"' for row in matrix)


class GridSize(str, Enum):
    """CSS Grid sizes."""
    AUTO = "auto"
    FR_1 = "1fr"
    FR_2 = "2fr"
    FR_3 = "3fr"
    FR_4 = "4fr"
    PX_100 = "100px"
    PX_200 = "200px"
    PX_300 = "300px"


@dataclass
class GridArea:
    """CSS Grid area definition."""
    name: str
    row_start: int
    column_start: int
    row_span: int = 1
    column_span: int = 1


@dataclass
class DashboardLayoutConfig:
    """Dashboard layout configuration."""
    name: str
    grid_template_columns: str = "repeat(4, 1fr)"
    grid_template_rows: str = "auto"
    grid_gap: str = "1rem"
    grid_areas: List[GridArea] = field(default_factory=list)
    responsive: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    density: str = "comfortable"  # compact, comfortable, spacious


# Predefined layouts
PREDEFINED_LAYOUTS = {
    "standard": DashboardLayoutConfig(
        name="standard",
        grid_template_columns="repeat(4, 1fr)",
        grid_template_rows="auto 1fr auto",
        grid_gap="1rem",
        grid_areas=[
            GridArea("header", 1, 1, 1, 4),
            GridArea("sidebar", 2, 1, 1, 1),
            GridArea("main", 2, 2, 1, 3),
            GridArea("footer", 3, 1, 1, 4),
        ],
        responsive={
            "mobile": {"grid_template_columns": "1fr"},
            "tablet": {"grid_template_columns": "1fr 3fr"},
        },
    ),
    "dashboard": DashboardLayoutConfig(
        name="dashboard",
        grid_template_columns="repeat(4, 1fr)",
        grid_gap="1rem",
        grid_areas=[
            GridArea("header", 1, 1, 1, 4),
            GridArea("stats", 2, 1, 1, 4),
            GridArea("servers", 3, 1, 1, 2),
            GridArea("resources", 3, 3, 1, 2),
            GridArea("activity", 4, 1, 1, 4),
            GridArea("footer", 5, 1, 1, 4),
        ],
        responsive={
            "mobile": {"grid_template_columns": "1fr"},
            "tablet": {"grid_template_columns": "repeat(2, 1fr)"},
        },
    ),
    "admin": DashboardLayoutConfig(
        name="admin",
        grid_template_columns="240px repeat(4, 1fr)",
        grid_gap="1.5rem",
        grid_areas=[
            GridArea("sidebar", 1, 1, 3, 1),
            GridArea("header", 1, 2, 1, 4),
            GridArea("stats", 2, 2, 1, 4),
            GridArea("content", 3, 2, 1, 4),
        ],
        responsive={
            "mobile": {"grid_template_columns": "1fr"},
        },
    ),
    "minimal": DashboardLayoutConfig(
        name="minimal",
        grid_template_columns="repeat(2, 1fr)",
        grid_gap="1rem",
        grid_areas=[
            GridArea("header", 1, 1, 1, 2),
            GridArea("main", 2, 1, 1, 2),
            GridArea("sidebar", 3, 1, 1, 1),
            GridArea("footer", 3, 2, 1, 1),
        ],
        responsive={
            "mobile": {"grid_template_columns": "1fr"},
        },
    ),
}


class LayoutManager:
    """Manages dashboard grid layouts for Pterodactyl Panel."""

    def __init__(self) -> None:
        self.layouts: Dict[str, DashboardLayoutConfig] = copy.deepcopy(PREDEFINED_LAYOUTS)

    def get_layout(self, name: str) -> Optional[DashboardLayoutConfig]:
        """Get layout by name."""
        return self.layouts.get(name)

    def list_layouts(self) -> Dict[str, str]:
        """List available layouts."""
        descriptions = {
            "standard": "Standard admin layout with sidebar",
            "dashboard": "Dashboard-focused layout with stats grid",
            "admin": "Full admin layout with persistent sidebar",
            "minimal": "Minimal two-column layout",
        }
        return {k: descriptions.get(k, "Custom layout") for k in self.layouts.keys()}

    def create_custom_layout(
        self,
        name: str,
        columns: str = "repeat(4, 1fr)",
        rows: str = "auto",
        gap: str = "1rem",
        areas: Optional[List[GridArea]] = None,
        responsive: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> DashboardLayoutConfig:
        """Create a custom layout."""
        if not _safe_name(name):
            raise ValueError("invalid layout name")
        if len(areas or []) > MAX_GRID_AREAS:
            raise ValueError("too many grid areas")
        _validate_areas(list(areas or []))
        layout = DashboardLayoutConfig(
            name=name,
            grid_template_columns=_css_value(columns, "repeat(4, 1fr)"),
            grid_template_rows=_css_value(rows, "auto"),
            grid_gap=_css_value(gap, "1rem"),
            grid_areas=copy.deepcopy(list(areas or [])),
            responsive=copy.deepcopy(responsive or {}),
        )
        self.layouts[name] = layout
        return layout

    def create_area(
        self,
        name: str,
        row_start: int,
        column_start: int,
        row_span: int = 1,
        column_span: int = 1,
    ) -> GridArea:
        """Create a validated grid area."""
        if not _safe_area_name(name):
            raise ValueError("invalid grid area name")
        for value in (row_start, column_start, row_span, column_span):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError("grid area coordinates must be positive integers")
        if row_start + row_span > MAX_GRID_TRACKS or column_start + column_span > MAX_GRID_TRACKS:
            raise ValueError("grid area exceeds maximum grid size")
        return GridArea(
            name=name,
            row_start=row_start,
            column_start=column_start,
            row_span=row_span,
            column_span=column_span,
        )

    def generate_layout_css(self, layout: DashboardLayoutConfig, color_scheme: Optional[Dict[str, str]] = None) -> str:
        """Generate CSS for grid layout."""
        if not _safe_name(getattr(layout, "name", None)):
            raise ValueError("invalid layout name")
        colors = _resolve_colors(color_scheme)
        root_block = ""
        if color_scheme:
            declarations = [
                f"  --layout-{key.replace('_', '-')}: {colors[key]};"
                for key in DEFAULT_LAYOUT_COLORS
            ]
            root_block = ":root {\n" + "\n".join(declarations) + "\n}\n\n"

        columns = _css_value(layout.grid_template_columns, "repeat(4, 1fr)")
        rows = _css_value(layout.grid_template_rows, "auto")
        gap = _css_value(layout.grid_gap, "1rem")
        safe_areas = [a for a in layout.grid_areas if _safe_area_name(a.name)]
        template_areas = build_grid_template_areas(safe_areas) if safe_areas else ""

        css = root_block + f"""
/* Layout: {layout.name} */
.layout-{layout.name} {{
  display: grid;
  grid-template-columns: {columns};
  grid-template-rows: {rows};
  gap: {gap};
  min-height: 100vh;
  background: var(--layout-bg, {colors['background']});
}}
"""

        # Grid areas
        if safe_areas:
            css += f"""
.layout-{layout.name} {{
  grid-template-areas: {template_areas};
}}
"""

            for area in safe_areas:
                css += f"""
.{area.name} {{
  grid-area: {area.name};
  grid-row: {area.row_start} / span {area.row_span};
  grid-column: {area.column_start} / span {area.column_span};
}}
"""

        # Responsive breakpoints
        for breakpoint, config in layout.responsive.items():
            if not isinstance(config, dict):
                continue
            bp = {"mobile": "640px", "tablet": "1024px", "desktop": "1280px"}.get(breakpoint, breakpoint)
            css += f"""
@media (max-width: {bp}) {{
  .layout-{layout.name} {{
"""
            if "grid_template_columns" in config:
                css += f"    grid-template-columns: {_css_value(config['grid_template_columns'], 'repeat(4, 1fr)')};\n"
            if "grid_template_rows" in config:
                css += f"    grid-template-rows: {_css_value(config['grid_template_rows'], 'auto')};\n"
            if "grid_gap" in config:
                css += f"    gap: {_css_value(config['grid_gap'], '1rem')};\n"
            css += "  }\n}\n"

        # Density classes
        density_padding = {
            "compact": "0.5rem",
            "comfortable": "1rem",
            "spacious": "2rem",
        }
        for density, padding in density_padding.items():
            css += f"""
.layout-{layout.name}.density-{density} {{
  padding: {padding};
  gap: {density == 'compact' and '0.5rem' or density == 'spacious' and '1.5rem' or '1rem'};
}}
"""

        return css

    def apply_layout(
        self,
        panel_dir: Path,
        layout_name: str = "standard",
        color_scheme: Optional[Dict[str, str]] = None,
    ) -> bool:
        """Apply layout to Panel."""
        try:
            layout = self.get_layout(layout_name)
            if not layout:
                logger.error(f"Layout '{layout_name}' not found")
                return False

            css = self.generate_layout_css(layout, color_scheme=color_scheme)

            css_dir = Path(panel_dir) / "public" / "assets" / "css"
            css_dir.mkdir(parents=True, exist_ok=True)

            layout_css = Path(panel_dir) / "public" / "assets" / "css" / f"layout-{layout_name}.css"
            layout_css.write_text(css, encoding="utf-8")

            self._inject_layout_css(Path(panel_dir), layout_name)

            return True
        except Exception as e:
            logger.error(f"Failed to apply layout: {e}")
            return False

    def _inject_layout_css(self, panel_dir: Path, layout_name: str) -> None:
        custom_css = Path(panel_dir) / "public" / "assets" / "css" / "custom.css"
        layout_css = Path(panel_dir) / "public" / "assets" / "css" / f"layout-{layout_name}.css"
        custom_css.parent.mkdir(parents=True, exist_ok=True)

        if layout_css.exists():
            if custom_css.exists():
                existing = custom_css.read_text(encoding="utf-8")
                if f"layout-{layout_name}.css" not in existing:
                    custom_css.write_text(existing + f"\n@import 'layout-{layout_name}.css';\n", encoding="utf-8")
            else:
                custom_css.write_text(f"@import 'layout-{layout_name}.css';\n", encoding="utf-8")

    def export_layout(self, layout_name: str, output_path: Path) -> bool:
        """Export layout as JSON."""
        layout = self.get_layout(layout_name)
        if not layout:
            return False

        try:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "name": layout.name,
                "grid_template_columns": layout.grid_template_columns,
                "grid_template_rows": layout.grid_template_rows,
                "grid_gap": layout.grid_gap,
                "grid_areas": [
                    {
                        "name": a.name,
                        "row_start": a.row_start,
                        "column_start": a.column_start,
                        "row_span": a.row_span,
                        "column_span": a.column_span,
                    }
                    for a in layout.grid_areas
                ],
                "responsive": layout.responsive,
                "density": layout.density,
            }
            output_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return True
        except Exception as e:
            logger.error("Failed to export layout: %s", e)
            return False

    def import_layout(self, input_path: Path, name: Optional[str] = None) -> Optional[str]:
        """Import layout from JSON with strict validation."""
        try:
            data = json.loads(Path(input_path).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            raw_areas = data.get("grid_areas", [])
            if not isinstance(raw_areas, list) or len(raw_areas) > MAX_GRID_AREAS:
                return None

            areas: List[GridArea] = []
            for a in raw_areas:
                if not isinstance(a, dict):
                    return None
                area = GridArea(
                    name=a["name"],
                    row_start=a["row_start"],
                    column_start=a["column_start"],
                    row_span=a.get("row_span", 1),
                    column_span=a.get("column_span", 1),
                )
                areas.append(area)
            _validate_areas(areas)

            layout_name = name or data.get("name", "imported")
            if not _safe_name(layout_name):
                return None
            responsive = data.get("responsive", {})
            if not isinstance(responsive, dict):
                return None
            density = data.get("density", "comfortable")
            if density not in _ALLOWED_DENSITIES:
                density = "comfortable"
            layout = DashboardLayoutConfig(
                name=layout_name,
                grid_template_columns=_css_value(data.get("grid_template_columns", "repeat(4, 1fr)"), "repeat(4, 1fr)"),
                grid_template_rows=_css_value(data.get("grid_template_rows", "auto"), "auto"),
                grid_gap=_css_value(data.get("grid_gap", "1rem"), "1rem"),
                grid_areas=areas,
                responsive=responsive,
                density=density,
            )
            self.layouts[layout_name] = layout
            return layout_name
        except Exception as e:
            logger.error("Failed to import layout: %s", e)
            return None
