"""Navigation helpers built on top of the Sidebar Manager."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from layout.sidebar import SidebarItem, SidebarManager


class NavigationManager:
    """Builds permission-aware navigation trees and active-route lookups."""

    def __init__(self, sidebar_manager: Optional[SidebarManager] = None) -> None:
        self.sidebar_manager = sidebar_manager or SidebarManager()

    @staticmethod
    def _allowed(item: SidebarItem, permissions: Optional[Set[str]], include_hidden: bool) -> bool:
        if not include_hidden and not item.visible:
            return False
        if not item.permissions:
            return True
        if permissions is None:
            return True
        return set(item.permissions).issubset(set(permissions))

    def _serialize(
        self,
        item: SidebarItem,
        permissions: Optional[Set[str]],
        include_hidden: bool,
    ) -> Optional[Dict[str, Any]]:
        if not self._allowed(item, permissions, include_hidden):
            return None
        children: List[Dict[str, Any]] = []
        for child in item.children:
            serialized = self._serialize(child, permissions, include_hidden)
            if serialized is not None:
                children.append(serialized)
        return {
            "id": item.id,
            "label": item.label,
            "icon": item.icon,
            "route": item.route,
            "section": item.section.value,
            "badge": item.badge,
            "badge_color": item.badge_color,
            "order": item.order,
            "visible": item.visible,
            "permissions": list(item.permissions),
            "children": children,
        }

    def get_navigation(
        self,
        panel_version: str = "v2",
        permissions: Optional[Set[str]] = None,
        include_hidden: bool = False,
    ) -> List[Dict[str, Any]]:
        """Return the filtered navigation tree for a panel version."""
        result: List[Dict[str, Any]] = []
        for item in self.sidebar_manager.get_sidebar(panel_version):
            serialized = self._serialize(item, permissions, include_hidden)
            if serialized is not None:
                result.append(serialized)
        return result

    def _flatten(
        self,
        nodes: List[Dict[str, Any]],
        depth: int = 0,
        parent_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        flat: List[Dict[str, Any]] = []
        for node in nodes:
            entry = {k: v for k, v in node.items() if k != "children"}
            entry["depth"] = depth
            entry["parent_id"] = parent_id
            flat.append(entry)
            flat.extend(self._flatten(node.get("children", []), depth + 1, node["id"]))
        return flat

    def get_flat_navigation(
        self,
        panel_version: str = "v2",
        permissions: Optional[Set[str]] = None,
        include_hidden: bool = False,
    ) -> List[Dict[str, Any]]:
        """Return a flattened navigation list including depth and parent IDs."""
        return self._flatten(self.get_navigation(panel_version, permissions, include_hidden))

    def find_active_item(
        self,
        path: str,
        panel_version: str = "v2",
        permissions: Optional[Set[str]] = None,
    ) -> Optional[str]:
        """Resolve the navigation item ID whose route best matches ``path``."""
        if not isinstance(path, str) or not path.startswith("/"):
            return None
        items = self.get_flat_navigation(panel_version, permissions=permissions)
        exact: Optional[str] = None
        best_prefix: Optional[str] = None
        best_length = -1
        for item in items:
            route = item.get("route")
            if not route:
                continue
            if path == route:
                exact = item["id"]
                break
            if path.startswith(route.rstrip("/") + "/") and len(route) > best_length:
                best_prefix = item["id"]
                best_length = len(route)
        return exact or best_prefix

    def get_breadcrumbs(
        self,
        item_id: str,
        panel_version: str = "v2",
        permissions: Optional[Set[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Return the ancestor chain (root → item) for a navigation item."""
        flat = self.get_flat_navigation(panel_version, permissions=permissions)
        by_id = {item["id"]: item for item in flat}
        chain: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        current: Optional[str] = item_id
        while current and current in by_id and current not in seen:
            seen.add(current)
            item = by_id[current]
            chain.append(item)
            current = item.get("parent_id")
        chain.reverse()
        return chain
