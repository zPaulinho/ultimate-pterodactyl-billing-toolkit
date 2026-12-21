"""Egg browser with search, filtering, and inspection capabilities."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from eggs.models import EggMetadata, EggRepositoryEntry
from eggs.repository import EggRepositoryError, SyncEggRepositoryClient


@dataclass
class EggFilter:
    """Filter criteria for egg browsing."""

    query: str = ""
    category: Optional[str] = None
    subcategory: Optional[str] = None
    runtime: Optional[str] = None
    steam_only: bool = False
    featured_only: bool = False
    author: Optional[str] = None
    limit: int = 50
    offset: int = 0

    def __post_init__(self) -> None:
        if self.limit < 0:
            raise ValueError("limit must be >= 0")
        if self.offset < 0:
            raise ValueError("offset must be >= 0")


@dataclass
class EggSummary:
    """Summarized egg info for listing."""

    name: str
    category: str
    subcategory: str
    author: str
    description: str
    updated_at: str
    featured: bool
    steam_app_id: Optional[int]
    runtimes: List[str]
    download_url: str
    docker_images: Dict[str, str] = field(default_factory=dict)
    variables_count: int = 0
    features: List[str] = field(default_factory=list)

    @classmethod
    def from_entry(cls, entry: "EggRepositoryEntry", metadata: Optional[Dict[str, Any]] = None) -> "EggSummary":
        features: List[str] = []
        docker_images: Dict[str, str] = {}
        variables_count = 0
        if metadata:
            docker_images = dict(metadata.get("docker_images") or {})
            variables_count = len(metadata.get("variables") or [])
            raw_features = metadata.get("features") or []
            features = [getattr(f, "value", str(f)) for f in raw_features]
        return cls(
            name=entry.name,
            category=entry.category,
            subcategory=entry.subcategory,
            author=entry.author,
            description=entry.description,
            updated_at=entry.updated_at,
            featured=entry.featured,
            steam_app_id=entry.steam_app_id,
            runtimes=list(entry.runtimes),
            download_url=str(entry.download_url),
            docker_images=docker_images,
            variables_count=variables_count,
            features=features,
        )


class EggBrowser:
    """Interactive egg browser with search, filtering, and detailed inspection."""

    def __init__(self, client: Optional[SyncEggRepositoryClient] = None) -> None:
        self.client = client or SyncEggRepositoryClient()
        self._cache: Dict[str, Dict[str, Any]] = {}

    def search(self, filter: EggFilter) -> List[EggSummary]:
        """Search eggs with filters and pagination."""
        if filter.limit == 0:
            return []
        # Fetch enough entries to apply in-memory filters and pagination.
        requested = min(filter.limit + filter.offset + 50, 500)
        entries = self.client.search_eggs(
            query=filter.query,
            category=filter.category,
            runtime=filter.runtime,
            steam_only=filter.steam_only,
            limit=requested,
        )

        results: List[EggRepositoryEntry] = []
        for entry in entries:
            if filter.subcategory and filter.subcategory.lower() not in entry.subcategory.lower():
                continue
            if filter.featured_only and not entry.featured:
                continue
            if filter.author and filter.author.lower() not in entry.author.lower():
                continue
            results.append(entry)

        paginated = results[filter.offset : filter.offset + filter.limit]
        return [EggSummary.from_entry(e) for e in paginated]

    def get_egg_detail(self, entry: EggRepositoryEntry) -> EggMetadata:
        """Get full egg metadata (cached in memory after first fetch)."""
        cache_key = f"{entry.category}/{entry.name}".lower()
        if cache_key not in self._cache:
            self._cache[cache_key] = self.client.get_egg_metadata(entry).model_dump(mode="json")
        return EggMetadata.model_validate(self._cache[cache_key])

    def get_categories(self) -> List[str]:
        """Get all available categories."""
        return self.client.get_categories()

    def get_runtimes(self) -> List[str]:
        """Get all unique runtimes."""
        eggs = self.client.fetch_repository_index()
        runtimes: set[str] = set()
        for egg in eggs:
            runtimes.update(egg.runtimes)
        return sorted(runtimes)

    def get_authors(self) -> List[str]:
        """Get all unique authors."""
        eggs = self.client.fetch_repository_index()
        return sorted(set(egg.author for egg in eggs if egg.author))

    def filter_by_runtime(self, runtime: str, eggs: List[EggRepositoryEntry]) -> List[EggRepositoryEntry]:
        """Filter eggs by runtime."""
        needle = runtime.lower()
        return [e for e in eggs if any(needle == r.lower() for r in e.runtimes)]

    def filter_steam(self, eggs: List[EggRepositoryEntry]) -> List[EggRepositoryEntry]:
        """Filter eggs that are Steam games."""
        return [e for e in eggs if e.steam_app_id is not None]

    def sort_eggs(
        self,
        eggs: List[EggRepositoryEntry],
        key: str = "updated_at",
        reverse: bool = True,
    ) -> List[EggRepositoryEntry]:
        """Sort eggs by various criteria."""
        sort_keys = {
            "name": lambda e: e.name.lower(),
            "category": lambda e: e.category,
            "updated_at": lambda e: e.updated_at,
            "author": lambda e: e.author.lower(),
            "featured": lambda e: (not e.featured, e.name.lower()),
        }
        if key == "featured":
            # Featured-first is expressed by ascending tuple; ignore reverse
            # for this pseudo-key so callers reliably get featured eggs first.
            return sorted(eggs, key=sort_keys[key])
        sort_fn = sort_keys.get(key, lambda e: e.updated_at)
        return sorted(eggs, key=sort_fn, reverse=reverse)

    def get_featured_eggs(self, limit: int = 10) -> List[EggSummary]:
        """Get featured eggs."""
        return self.search(EggFilter(featured_only=True, limit=limit))

    def get_latest_eggs(self, limit: int = 20) -> List[EggSummary]:
        """Get recently updated eggs sorted by update timestamp."""
        entries = self.client.fetch_repository_index()
        latest = self.sort_eggs(entries, "updated_at", reverse=True)[:limit]
        return [EggSummary.from_entry(e) for e in latest]

    def compare_eggs(self, egg_names: List[str]) -> Dict[str, Any]:
        """Compare multiple eggs side by side."""
        comparison: Dict[str, Any] = {}
        for name in egg_names:
            try:
                eggs = self.client.search_eggs(query=name, limit=1)
                if not eggs:
                    continue
                entry = eggs[0]
                metadata = self.get_egg_detail(entry)
            except EggRepositoryError:
                continue
            comparison[name] = {
                "category": entry.category,
                "docker_images": dict(metadata.docker_images),
                "variables": len(metadata.variables),
                "features": list(metadata.features),
                "startup": metadata.startup,
            }
        return comparison
