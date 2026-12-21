"""Layout customization package (Generation 2 Phase 7)."""

from __future__ import annotations

from layout.dashboard import (
    DashboardLayoutConfig,
    GridArea,
    GridSize,
    LayoutManager,
    PREDEFINED_LAYOUTS,
    build_grid_template_areas,
)
from layout.navigation import NavigationManager
from layout.profiles import (
    ALL_SIDEBAR_ITEMS_V2,
    NavigationProfile,
    ProfileManager,
    ProfileName,
)
from layout.sidebar import (
    DEFAULT_SIDEBAR_V1,
    DEFAULT_SIDEBAR_V2,
    SidebarItem,
    SidebarManager,
    SidebarSection,
)

__all__ = [
    "ALL_SIDEBAR_ITEMS_V2",
    "DEFAULT_SIDEBAR_V1",
    "DEFAULT_SIDEBAR_V2",
    "DashboardLayoutConfig",
    "GridArea",
    "GridSize",
    "LayoutManager",
    "NavigationManager",
    "NavigationProfile",
    "PREDEFINED_LAYOUTS",
    "ProfileManager",
    "ProfileName",
    "SidebarItem",
    "SidebarManager",
    "SidebarSection",
    "build_grid_template_areas",
]
