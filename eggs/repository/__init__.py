"""Egg repository client for fetching and syncing eggs from official sources."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

import httpx
from pydantic import HttpUrl, ValidationError

from eggs.models import EggMetadata, EggRepositoryEntry

logger = logging.getLogger(__name__)

# Official egg repositories (pinned to the official organisations).
OFFICIAL_REPOS = {
    "game-eggs": "https://raw.githubusercontent.com/pterodactyl/game-eggs/main/",
    "application-eggs": "https://raw.githubusercontent.com/pterodactyl/application-eggs/main/",
}

GITHUB_API_BASE = "https://api.github.com/repos/pterodactyl"

# Only these hosts may be contacted for egg downloads (HTTPS only).
ALLOWED_DOWNLOAD_HOSTS = frozenset({"raw.githubusercontent.com", "github.com", "api.github.com"})

CACHE_DIR = Path.home() / ".cache" / "hosting-deployer" / "eggs"
CACHE_TTL = timedelta(hours=6)


class EggRepositoryError(Exception):
    """Egg repository operation error"""


def validate_download_url(url: str) -> HttpUrl:
    """Validate that a download URL is HTTPS and points at an allowed host."""
    try:
        parsed = urlparse(str(url))
    except Exception as exc:  # pragma: no cover - defensive
        raise EggRepositoryError(f"Invalid download URL: {url}") from exc
    if parsed.scheme != "https":
        raise EggRepositoryError(f"Refusing non-HTTPS download URL: {url}")
    if parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise EggRepositoryError(f"Refusing download from untrusted host: {parsed.hostname}")
    try:
        return HttpUrl(url)
    except ValidationError as exc:
        raise EggRepositoryError(f"Invalid download URL: {url}") from exc


class EggRepositoryClient:
    """Client for fetching and managing eggs from official repositories."""

    def __init__(
        self,
        http_client: Optional[httpx.AsyncClient] = None,
        cache_dir: Optional[Path] = None,
        offline_mode: bool = False,
        *,
        now_fn: Optional[Any] = None,
    ) -> None:
        self.http_client = http_client
        self.cache_dir = Path(cache_dir) if cache_dir is not None else CACHE_DIR
        self.metadata_cache_dir = self.cache_dir / "metadata"
        self.metadata_cache_dir.mkdir(parents=True, exist_ok=True)
        self.offline_mode = offline_mode
        self._now = now_fn or datetime.now
        self._index: Optional[List[EggRepositoryEntry]] = None
        self._index_timestamp: Optional[datetime] = None
        self._owns_client = http_client is None

    def _new_default_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=30.0,
            headers={"User-Agent": "Hosting-Deployer/2.0"},
            follow_redirects=True,
        )

    async def fetch_repository_index(self, force_refresh: bool = False) -> List[EggRepositoryEntry]:
        """Fetch and build complete egg repository index from official sources."""
        if not force_refresh and self._index is not None and self._is_index_fresh():
            return self._index

        if self.offline_mode:
            return await self._load_cached_index()

        all_entries: List[EggRepositoryEntry] = []
        last_error: Optional[Exception] = None
        client = self.http_client or self._new_default_client()
        try:
            for repo_name, base_url in OFFICIAL_REPOS.items():
                try:
                    entries = await self._fetch_repo_index(client, repo_name, base_url)
                    all_entries.extend(entries)
                    logger.info("Fetched %d eggs from %s", len(entries), repo_name)
                except Exception as exc:
                    last_error = exc
                    logger.warning("Failed to fetch %s: %s", repo_name, exc)
        finally:
            if self._owns_client:
                await client.aclose()

        if not all_entries and last_error is not None:
            cached = await self._load_cached_index()
            if cached:
                return cached
            raise EggRepositoryError(f"Failed to fetch egg repositories: {last_error}")

        # Deduplicate by category + name preserving order.
        seen: Set[str] = set()
        unique_entries: List[EggRepositoryEntry] = []
        for entry in all_entries:
            key = f"{entry.category}/{entry.name}".lower()
            if key not in seen:
                seen.add(key)
                unique_entries.append(entry)

        self._index = unique_entries
        self._index_timestamp = self._now()
        self._save_index_cache()
        return self._index

    async def _fetch_repo_index(
        self,
        client: httpx.AsyncClient,
        repo_name: str,
        base_url: str,
    ) -> List[EggRepositoryEntry]:
        """Fetch index from a single repository using the GitHub contents API."""
        entries: List[EggRepositoryEntry] = []
        repo_path = repo_name.replace("-", "/")
        api_url = f"{GITHUB_API_BASE}/{repo_path}/contents/"

        async def fetch_dir(url: str, current_category: str = "", depth: int = 0) -> None:
            if depth > 6:
                return
            resp = await client.get(url)
            resp.raise_for_status()
            items = resp.json()
            if not isinstance(items, list):
                return
            for item in sorted(items, key=lambda i: str(i.get("name", ""))):
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "dir":
                    name = str(item.get("name", ""))
                    new_category = f"{current_category}/{name}" if current_category else name
                    child_url = item.get("url")
                    if child_url:
                        await fetch_dir(str(child_url), new_category, depth + 1)
                elif item.get("type") == "file" and str(item.get("name", "")).endswith(".json") and str(item.get("name", "")).startswith("egg-"):
                    egg_name = str(item["name"])[4:-5]
                    raw_download = item.get("download_url")
                    if not raw_download:
                        continue
                    try:
                        download_url = validate_download_url(str(raw_download))
                    except EggRepositoryError as exc:
                        logger.warning("Skipping egg with invalid URL: %s", exc)
                        continue
                    entries.append(
                        EggRepositoryEntry(
                            name=egg_name,
                            category=self._normalize_category(current_category),
                            subcategory=current_category.split("/")[-1] if current_category else "other",
                            author="Pterodactyl Team" if repo_name == "game-eggs" else "Pterodactyl Applications",
                            description="",
                            updated_at=str(item.get("last_modified") or self._now().isoformat()),
                            download_url=download_url,
                        )
                    )

        await fetch_dir(api_url)
        return entries

    def _normalize_category(self, raw_category: str) -> str:
        """Normalize GitHub folder structure to standard categories."""
        key = raw_category.lower().strip("/")
        category_map = {
            "minecraft": "games/minecraft",
            "steam": "games/steam",
            "steam games": "games/steam",
            "other": "games/other",
            "games/other": "games/other",
            "bots/discord": "applications/bots/discord",
            "discord": "applications/bots/discord",
            "databases": "applications/databases",
            "voice": "applications/voice",
            "web": "applications/web",
            "programming": "applications/programming",
            "applications/other": "applications/other",
        }
        if key in category_map:
            return category_map[key]
        if "/" in key and key.split("/", 1)[0] in ("games", "applications"):
            return key
        return f"other/{key}" if key else "other"

    def _metadata_cache_file(self, entry: EggRepositoryEntry) -> Path:
        safe_category = re.sub(r"[^a-z0-9]+", "_", entry.category.lower()).strip("_") or "other"
        safe_name = re.sub(r"[^a-z0-9._-]+", "_", entry.name.lower()).strip("_") or "egg"
        return self.metadata_cache_dir / f"{safe_category}_{safe_name}.json"

    def _read_cached_metadata(self, cache_file: Path) -> Optional[EggMetadata]:
        if not cache_file.exists():
            return None
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if not isinstance(cached, dict):
                return None
            cached_at = cached.pop("_cached_at", None)
            if not cached_at:
                return None
            cached_time = datetime.fromisoformat(str(cached_at))
            if self._now() - cached_time >= CACHE_TTL:
                return None
            return EggMetadata.model_validate(cached)
        except Exception as exc:
            logger.debug("Ignoring invalid metadata cache %s: %s", cache_file, exc)
            return None

    def _write_cache_atomic(self, cache_file: Path, payload: Dict[str, Any]) -> None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_name(f".{cache_file.name}.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(cache_file)

    async def get_egg_metadata(self, entry: EggRepositoryEntry) -> EggMetadata:
        """Fetch full egg metadata from download URL (validated & cached)."""
        cache_file = self._metadata_cache_file(entry)

        cached = self._read_cached_metadata(cache_file)
        if cached is not None:
            return cached

        if self.offline_mode:
            raise EggRepositoryError("Offline mode: metadata not cached")

        download_url = validate_download_url(str(entry.download_url))
        client = self.http_client or self._new_default_client()
        try:
            resp = await client.get(str(download_url))
            resp.raise_for_status()
            data = resp.json()
        finally:
            if self._owns_client:
                await client.aclose()

        if not isinstance(data, dict):
            raise EggRepositoryError("Egg metadata response is not a JSON object")

        # Validate before caching or returning untrusted content.
        try:
            metadata = EggMetadata.model_validate(data)
        except ValidationError as exc:
            raise EggRepositoryError(f"Invalid egg metadata: {exc.errors()[:3]}") from exc

        cached_payload = dict(data)
        cached_payload["_cached_at"] = self._now().isoformat()
        self._write_cache_atomic(cache_file, cached_payload)
        return metadata

    async def search_eggs(
        self,
        query: str = "",
        category: Optional[str] = None,
        runtime: Optional[str] = None,
        steam_only: bool = False,
        limit: int = 50,
    ) -> List[EggRepositoryEntry]:
        """Search eggs with filters."""
        if limit < 1:
            return []
        all_eggs = await self.fetch_repository_index()
        results: List[EggRepositoryEntry] = []
        query_lower = (query or "").strip().lower()
        for egg in all_eggs:
            if query_lower and query_lower not in egg.name.lower() and query_lower not in egg.description.lower():
                continue
            if category and category.lower() not in egg.category.lower():
                continue
            if runtime and runtime.lower() not in [r.lower() for r in egg.runtimes]:
                continue
            if steam_only and egg.steam_app_id is None:
                continue
            results.append(egg)
            if len(results) >= limit:
                break
        return results

    async def get_categories(self) -> List[str]:
        """Get all unique categories."""
        eggs = await self.fetch_repository_index()
        return sorted(set(egg.category for egg in eggs))

    def _is_index_fresh(self) -> bool:
        if self._index_timestamp is None:
            return False
        return self._now() - self._index_timestamp < CACHE_TTL

    def _save_index_cache(self) -> None:
        if self._index is None:
            return
        cache_file = self.cache_dir / "repository_index.json"
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "timestamp": self._index_timestamp.isoformat() if self._index_timestamp else None,
            "entries": [e.model_dump(mode="json") for e in self._index],
        }
        tmp = cache_file.with_name(f".{cache_file.name}.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(cache_file)

    async def _load_cached_index(self) -> List[EggRepositoryEntry]:
        cache_file = self.cache_dir / "repository_index.json"
        if not cache_file.exists():
            return []
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            entries: List[EggRepositoryEntry] = []
            for raw in data.get("entries", []):
                try:
                    entries.append(EggRepositoryEntry.model_validate(raw))
                except ValidationError:
                    continue
            if data.get("timestamp"):
                try:
                    self._index_timestamp = datetime.fromisoformat(data["timestamp"])
                except ValueError:
                    self._index_timestamp = None
            self._index = entries
            return entries
        except Exception as exc:
            logger.warning("Failed to load cached index: %s", exc)
            return []


class SyncEggRepositoryClient:
    """Synchronous wrapper for EggRepositoryClient."""

    def __init__(self, **kwargs: Any) -> None:
        self._async_client = EggRepositoryClient(**kwargs)

    def fetch_repository_index(self, force_refresh: bool = False) -> List[EggRepositoryEntry]:
        return asyncio.run(self._async_client.fetch_repository_index(force_refresh))

    def get_egg_metadata(self, entry: EggRepositoryEntry) -> EggMetadata:
        return asyncio.run(self._async_client.get_egg_metadata(entry))

    def search_eggs(
        self,
        query: str = "",
        category: Optional[str] = None,
        runtime: Optional[str] = None,
        steam_only: bool = False,
        limit: int = 50,
    ) -> List[EggRepositoryEntry]:
        return asyncio.run(self._async_client.search_eggs(query, category, runtime, steam_only, limit))

    def get_categories(self) -> List[str]:
        return asyncio.run(self._async_client.get_categories())
