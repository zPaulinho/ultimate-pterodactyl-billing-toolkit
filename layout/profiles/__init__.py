"""Navigation profiles for different administrator personas."""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Dict, List, Optional

from core.configuration_manager import LocalizationManager
from layout.sidebar import SidebarManager

ALL_SIDEBAR_ITEMS_V2 = (
    "dashboard",
    "servers",
    "locations",
    "nests",
    "users",
    "nodes",
    "allocations",
    "database-hosts",
    "settings",
)


class ProfileName(str, Enum):
    """Built-in navigation profile identifiers."""

    BEGINNER = "beginner"
    ADVANCED = "advanced"
    MINIMAL = "minimal"
    ADMINISTRATOR = "administrator"
    CUSTOM = "custom"


@dataclass
class NavigationProfile:
    """Declarative sidebar/dashboard profile (a view, never a data copy)."""

    name: ProfileName
    title: str
    description: str
    target_user: str
    sidebar_mode: str
    sidebar_items: List[str]
    collapsed: bool
    dashboard_layout: str
    layout_name: str
    density: str
    extra_admin_section: bool = False

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["name"] = self.name.value
        return data


def _build_profiles() -> Dict[str, NavigationProfile]:
    return {
        ProfileName.BEGINNER.value: NavigationProfile(
            name=ProfileName.BEGINNER,
            title="Beginner",
            description="Simplified navigation and a minimal dashboard for new administrators.",
            target_user="New admins",
            sidebar_mode="simplified",
            sidebar_items=["dashboard", "servers", "users", "nodes", "settings"],
            collapsed=False,
            dashboard_layout="minimal",
            layout_name="minimal",
            density="compact",
        ),
        ProfileName.ADVANCED.value: NavigationProfile(
            name=ProfileName.ADVANCED,
            title="Advanced",
            description="Full navigation and the admin dashboard for experienced administrators.",
            target_user="Experienced admins",
            sidebar_mode="full",
            sidebar_items=list(ALL_SIDEBAR_ITEMS_V2),
            collapsed=False,
            dashboard_layout="admin",
            layout_name="admin",
            density="spacious",
        ),
        ProfileName.MINIMAL.value: NavigationProfile(
            name=ProfileName.MINIMAL,
            title="Minimal",
            description="Collapsed icon-first sidebar and compact dashboard for small screens.",
            target_user="Small screens",
            sidebar_mode="collapsed",
            sidebar_items=["dashboard", "servers", "nodes", "settings"],
            collapsed=True,
            dashboard_layout="minimal",
            layout_name="minimal",
            density="compact",
        ),
        ProfileName.ADMINISTRATOR.value: NavigationProfile(
            name=ProfileName.ADMINISTRATOR,
            title="Administrator",
            description="All sections plus an admin section and spacious dashboard density.",
            target_user="Root admins",
            sidebar_mode="all",
            sidebar_items=list(ALL_SIDEBAR_ITEMS_V2),
            collapsed=False,
            dashboard_layout="admin",
            layout_name="standard",
            density="spacious",
            extra_admin_section=True,
        ),
        ProfileName.CUSTOM.value: NavigationProfile(
            name=ProfileName.CUSTOM,
            title="Custom",
            description="User-defined sidebar and dashboard; nothing is changed automatically.",
            target_user="Power users",
            sidebar_mode="custom",
            sidebar_items=[],
            collapsed=False,
            dashboard_layout="default",
            layout_name="standard",
            density="comfortable",
        ),
    }


class ProfileManager:
    """Provides and optionally applies built-in navigation profiles."""

    def __init__(self, i18n: Optional[LocalizationManager] = None) -> None:
        self._profiles: Dict[str, NavigationProfile] = _build_profiles()
        self.active_profile: Optional[ProfileName] = None
        self.i18n = i18n

    def _localize(self, profile: NavigationProfile) -> NavigationProfile:
        localized = copy.deepcopy(profile)
        if self.i18n is not None:
            prefix = f"layout.profiles.{profile.name.value}"
            for field in ("title", "description", "target_user"):
                key = f"{prefix}.{field}"
                value = self.i18n.t(key)
                if value != key:
                    setattr(localized, field, value)
        return localized

    def list_profiles(self) -> Dict[str, str]:
        """List profile IDs with their localized descriptions."""
        return {
            key: self._localize(profile).description
            for key, profile in self._profiles.items()
        }

    def get_profile(self, name: str | ProfileName) -> Optional[NavigationProfile]:
        """Return a defensive (and optionally localized) copy of a profile."""
        key = name.value if isinstance(name, ProfileName) else name
        profile = self._profiles.get(key)
        return self._localize(profile) if profile is not None else None

    def apply_profile(
        self,
        name: str | ProfileName,
        sidebar_manager: Optional[SidebarManager] = None,
        panel_version: str = "v2",
    ) -> bool:
        """Apply profile visibility to a SidebarManager and remember the active profile."""
        profile = self.get_profile(name)
        if profile is None:
            return False
        if sidebar_manager is not None and profile.sidebar_mode != "custom":
            allowed = set(profile.sidebar_items)
            for item in sidebar_manager.get_sidebar(panel_version):
                if not sidebar_manager.set_visibility(panel_version, item.id, item.id in allowed):
                    return False
        self.active_profile = profile.name
        return True
