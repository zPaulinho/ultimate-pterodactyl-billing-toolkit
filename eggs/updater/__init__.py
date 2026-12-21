"""Egg updater for synchronizing with repository and managing updates.

All updates go through :class:`eggs.importer.EggImporter` so they inherit the
approval requirement, static script inspection and backup/rollback handling.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from eggs.compatibility import EggCompatibilityAnalyzer
from eggs.importer import EggImporter, ImportResult
from eggs.models import CompatibilityReport, EggMetadata, EggRepositoryEntry
from eggs.repository import SyncEggRepositoryClient
from pterodactyl.api import BasePterodactylApiClient

logger = logging.getLogger(__name__)

CACHE_DIR = Path.home() / ".cache" / "hosting-deployer" / "eggs" / "updater"
UPDATE_CACHE_FILE = CACHE_DIR / "update_checks.json"
SYNC_STATE_FILE = CACHE_DIR / "sync_state.json"
SYNC_INTERVAL = timedelta(hours=24)


@dataclass
class UpdateInfo:
    """Information about an available update."""

    egg_name: str
    current_version: str
    latest_version: str
    changes: List[str] = field(default_factory=list)
    breaking: bool = False
    download_url: str = ""
    compatibility: Optional[CompatibilityReport] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if self.compatibility is not None:
            data["compatibility"] = self.compatibility.model_dump(mode="json")
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UpdateInfo":
        compatibility = data.get("compatibility")
        if isinstance(compatibility, dict):
            compatibility = CompatibilityReport.model_validate(compatibility)
        return cls(
            egg_name=str(data.get("egg_name", "")),
            current_version=str(data.get("current_version", "")),
            latest_version=str(data.get("latest_version", "")),
            changes=list(data.get("changes") or []),
            breaking=bool(data.get("breaking", False)),
            download_url=str(data.get("download_url", "")),
            compatibility=compatibility,
        )


@dataclass
class SyncResult:
    """Result of repository synchronization."""

    new_eggs: List[EggRepositoryEntry]
    updated_eggs: List[EggRepositoryEntry]
    removed_eggs: List[str]
    errors: List[str]
    synced_at: datetime


class EggUpdater:
    """Manages egg updates from repository to Panel."""

    def __init__(
        self,
        api_client: BasePterodactylApiClient,
        repository_client: Optional[SyncEggRepositoryClient] = None,
        auto_approve: bool = False,
        approval_callback: Optional[Callable[[EggMetadata, List[str]], bool]] = None,
        *,
        cache_file: Optional[Path] = None,
        state_file: Optional[Path] = None,
        importer: Optional[EggImporter] = None,
    ) -> None:
        self.api_client = api_client
        self.repository = repository_client or SyncEggRepositoryClient()
        self.auto_approve = auto_approve
        self.approval_callback = approval_callback
        self.importer = importer or EggImporter(
            api_client,
            self.repository,
            approval_callback=approval_callback,
            auto_approve=auto_approve,
        )
        self.cache_file = Path(cache_file) if cache_file is not None else UPDATE_CACHE_FILE
        self.state_file = Path(state_file) if state_file is not None else SYNC_STATE_FILE
        self._update_cache: Dict[str, UpdateInfo] = {}
        self._load_cache()

    # -- cache persistence --------------------------------------------------
    def _load_cache(self) -> None:
        self._update_cache = {}
        if not self.cache_file.exists():
            return
        try:
            data = json.loads(self.cache_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            for key, value in data.items():
                try:
                    self._update_cache[str(key)] = UpdateInfo.from_dict(value)
                except Exception:
                    continue
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("Ignoring update cache: %s", exc)
            self._update_cache = {}

    def _save_cache(self) -> None:
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {name: info.to_dict() for name, info in sorted(self._update_cache.items())}
        tmp = self.cache_file.with_name(f".{self.cache_file.name}.{tmp_suffix()}.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.cache_file)

    # -- update discovery ---------------------------------------------------
    async def check_for_updates(self) -> List[UpdateInfo]:
        """Check repository for eggs that differ from what is installed."""
        updates: List[UpdateInfo] = []
        repo_eggs = self.repository.fetch_repository_index()

        installed_eggs = self._get_installed_eggs()

        for entry in repo_eggs:
            installed = installed_eggs.get(entry.name)
            if not installed:
                continue  # Only check updates for installed eggs.

            try:
                latest_meta = self.repository.get_egg_metadata(entry)
            except Exception as exc:
                logger.warning("Failed to fetch metadata for %s: %s", entry.name, exc)
                continue

            installed_updated = str(installed.get("updated_at") or "")
            if entry.updated_at and entry.updated_at > installed_updated:
                analyzer = EggCompatibilityAnalyzer(latest_meta)
                compat = analyzer.analyze("v2")

                update = UpdateInfo(
                    egg_name=entry.name,
                    current_version=installed_updated or "unknown",
                    latest_version=entry.updated_at,
                    changes=[],
                    breaking=not compat.compatible,
                    download_url=str(entry.download_url),
                    compatibility=compat,
                )
                updates.append(update)
                self._update_cache[entry.name] = update

        self._save_cache()
        return updates

    def get_pending_updates(self) -> List[UpdateInfo]:
        """Get cached pending updates."""
        return list(self._update_cache.values())

    async def apply_update(
        self,
        egg_name: str,
        force: bool = False,
        nest_id: Optional[int] = None,
    ) -> ImportResult:
        """Apply a specific update.

        ``force`` overrides compatibility errors; overwriting the installed
        egg always requires approval (via ``approval_callback`` or
        ``auto_approve``) and is backed up first by the importer.
        """
        if not egg_name or not egg_name.strip():
            return ImportResult(success=False, egg_name=egg_name, message="Egg name is required")
        entries = self.repository.search_eggs(query=egg_name, limit=5)
        if not entries:
            return ImportResult(
                success=False,
                egg_name=egg_name,
                message=f"Egg '{egg_name}' not found in repository",
            )
        entry = next((e for e in entries if e.name.lower() == egg_name.lower()), entries[0])
        try:
            metadata = self.repository.get_egg_metadata(entry)
        except Exception as exc:
            return ImportResult(success=False, egg_name=egg_name, message=f"Failed to fetch egg metadata: {exc}")

        analyzer = EggCompatibilityAnalyzer(metadata)
        compat = analyzer.analyze("v2")
        if not compat.compatible and not force:
            return ImportResult(
                success=False,
                egg_name=egg_name,
                message=f"Update has compatibility issues: {', '.join(compat.issues)}",
                compatibility=compat,
            )

        # Updates intentionally overwrite the installed egg, so force=True is
        # used for the importer's duplicate check; approval still applies.
        result = self.importer.import_egg(metadata, nest_id=nest_id, force=True)
        if result.success:
            self._update_cache.pop(egg_name, None)
            self._update_cache.pop(entry.name, None)
            self._save_cache()
        return result

    async def apply_all_updates(
        self,
        force: bool = False,
        filter_critical_only: bool = False,
    ) -> List[ImportResult]:
        """Apply all pending updates (breaking-only when ``filter_critical_only``)."""
        updates = await self.check_for_updates()
        results: List[ImportResult] = []
        for update in updates:
            if filter_critical_only and not update.breaking:
                continue
            result = await self.apply_update(update.egg_name, force=force)
            results.append(result)
            if result.success:
                self._update_cache.pop(update.egg_name, None)
        self._save_cache()
        return results

    # -- repository synchronization ----------------------------------------
    def _load_sync_state(self) -> Dict[str, str]:
        if not self.state_file.exists():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            entries = data.get("eggs", {}) if isinstance(data, dict) else {}
            return {str(k): str(v) for k, v in entries.items()} if isinstance(entries, dict) else {}
        except Exception:
            return {}

    def _save_sync_state(self, state: Dict[str, str]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_name(f".{self.state_file.name}.{tmp_suffix()}.tmp")
        payload = {"version": 1, "eggs": dict(sorted(state.items()))}
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    async def sync_repository(self) -> SyncResult:
        """Full repository synchronization with persisted change detection."""
        new_eggs: List[EggRepositoryEntry] = []
        updated_eggs: List[EggRepositoryEntry] = []
        removed_eggs: List[str] = []
        errors: List[str] = []
        now = datetime.now()

        try:
            repo_eggs = self.repository.fetch_repository_index(force_refresh=True)
        except Exception as exc:
            return SyncResult([], [], [], [str(exc)], now)

        previous = self._load_sync_state()
        current: Dict[str, str] = {}
        for entry in repo_eggs:
            current[entry.name] = entry.updated_at
            if entry.name not in previous:
                new_eggs.append(entry)
            elif previous[entry.name] != entry.updated_at:
                updated_eggs.append(entry)
        removed_eggs = sorted(name for name in previous if name not in current)
        if not errors:
            self._save_sync_state(current)

        return SyncResult(
            new_eggs=new_eggs,
            updated_eggs=updated_eggs,
            removed_eggs=removed_eggs,
            errors=errors,
            synced_at=now,
        )

    # -- Panel metadata -----------------------------------------------------
    def _get_installed_eggs(self) -> Dict[str, Dict[str, Any]]:
        """Get currently installed eggs from Panel."""
        installed: Dict[str, Dict[str, Any]] = {}
        if self.api_client is None:
            return installed
        try:
            nests = self.api_client.request("GET", "/api/application/nests")
            for nest in nests.get("data", []):
                nest_attrs = nest.get("attributes", {})
                nest_id = nest_attrs.get("id")
                if not nest_id:
                    continue
                eggs = self.api_client.request("GET", f"/api/application/nests/{nest_id}/eggs")
                for egg in eggs.get("data", []):
                    attrs = egg.get("attributes", {})
                    name = attrs.get("name", "")
                    if name:
                        installed[name] = {
                            "id": attrs.get("id"),
                            "updated_at": attrs.get("updated_at", ""),
                            "nest_id": nest_id,
                        }
        except Exception as exc:
            logger.warning("Failed to fetch installed eggs: %s", exc)
        return installed


def tmp_suffix() -> str:
    import os

    return str(os.getpid())


class EggSyncScheduler:
    """Background scheduler for automatic egg synchronization."""

    def __init__(self, updater: EggUpdater, interval: timedelta = SYNC_INTERVAL) -> None:
        if interval.total_seconds() <= 0:
            raise ValueError("interval must be positive")
        self.updater = updater
        self.interval = interval
        self._running = False
        self._task: Optional[asyncio.Task[Any]] = None

    @property
    def running(self) -> bool:
        return self._running

    async def start(self) -> None:
        """Start background sync."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run())
        logger.info("Egg sync scheduler started")

    async def stop(self) -> None:
        """Stop background sync."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("Egg sync scheduler stopped")

    async def _run(self) -> None:
        while self._running:
            try:
                logger.info("Running scheduled egg sync")
                await self.updater.sync_repository()
                await self.updater.check_for_updates()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Scheduled egg sync failed: %s", exc)
            try:
                await asyncio.sleep(self.interval.total_seconds())
            except asyncio.CancelledError:
                raise
