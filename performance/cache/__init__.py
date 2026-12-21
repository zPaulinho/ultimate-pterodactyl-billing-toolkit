"""Cache layer for the Performance Optimizer.

Provides namespaced TTL/LRU caches, a scanner report cache and a dependency
metadata cache. All implementations are thread-safe and require no external
services; persistence is explicit and opt-in.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from performance.cache.ttl_cache import CacheStats, TTLCache

__all__ = [
    "CacheStats",
    "TTLCache",
    "CacheManager",
    "ProbeCache",
    "DependencyCache",
]


@dataclass(frozen=True)
class CacheProfile:
    """Cache sizing derived from host hardware."""

    max_entries_per_namespace: int
    default_ttl_seconds: float
    persisted: bool = False


class CacheManager:
    """Registry of named :class:`TTLCache` instances with shared defaults."""

    def __init__(self, max_entries: int = 1000, default_ttl_seconds: float = 300.0) -> None:
        self._default_max_entries = max_entries
        self._default_ttl = default_ttl_seconds
        self._caches: dict[str, TTLCache[str, Any]] = {}
        self._lock = threading.RLock()

    def cache(self, namespace: str, *, max_entries: int | None = None, ttl_seconds: float | None = None) -> TTLCache[str, Any]:
        """Return (creating if needed) the cache for ``namespace``."""
        if not namespace or not namespace.strip():
            raise ValueError("namespace must be a non-empty string")
        with self._lock:
            cache = self._caches.get(namespace)
            if cache is None:
                cache = TTLCache(
                    max_entries=max_entries or self._default_max_entries,
                    default_ttl_seconds=self._default_ttl if ttl_seconds is None else ttl_seconds,
                )
                self._caches[namespace] = cache
            return cache

    def get(self, namespace: str, key: str, default: Any = None) -> Any:
        return self.cache(namespace).get(key, default)

    def set(self, namespace: str, key: str, value: Any, ttl_seconds: float | None = None) -> None:
        self.cache(namespace).set(key, value, ttl_seconds)

    def delete(self, namespace: str, key: str) -> bool:
        with self._lock:
            cache = self._caches.get(namespace)
        return cache.delete(key) if cache is not None else False

    def namespaces(self) -> list[str]:
        with self._lock:
            return sorted(self._caches)

    def stats(self) -> dict[str, CacheStats]:
        with self._lock:
            return {name: cache.stats() for name, cache in self._caches.items()}

    def clear(self, namespace: str | None = None) -> None:
        with self._lock:
            targets = list(self._caches.values()) if namespace is None else [self._caches[namespace]] if namespace in self._caches else []
        for cache in targets:
            cache.clear()

    def apply_hardware_profile(self, profile: CacheProfile) -> None:
        """Resize existing caches and update defaults for new namespaces."""
        with self._lock:
            self._default_max_entries = profile.max_entries_per_namespace
            self._default_ttl = profile.default_ttl_seconds
            for cache in self._caches.values():
                cache.resize(profile.max_entries_per_namespace)


class ProbeCache:
    """TTL cache for system scan reports keyed by target label."""

    def __init__(self, max_entries: int = 64, ttl_seconds: float = 300.0) -> None:
        self._cache: TTLCache[str, Any] = TTLCache(max_entries=max_entries, default_ttl_seconds=ttl_seconds)

    def _key(self, target_label: str) -> str:
        if not isinstance(target_label, str) or not target_label.strip():
            raise ValueError("target_label must be a non-empty string")
        return target_label.strip().lower()

    def get(self, target_label: str) -> Any | None:
        return self._cache.get(self._key(target_label))

    def put(self, report: Any, ttl_seconds: float | None = None) -> None:
        label = getattr(report, "target_label", None)
        if not isinstance(label, str) or not label.strip():
            raise ValueError("report must expose a non-empty target_label")
        self._cache.set(self._key(label), report, ttl_seconds)

    def invalidate(self, target_label: str) -> bool:
        return self._cache.delete(self._key(target_label))

    def clear(self) -> None:
        self._cache.clear()

    def stats(self) -> CacheStats:
        return self._cache.stats()


class DependencyCache:
    """TTL cache for package version / availability metadata."""

    def __init__(self, max_entries: int = 512, ttl_seconds: float = 3600.0) -> None:
        self._cache: TTLCache[tuple[str, str], Any] = TTLCache(max_entries=max_entries, default_ttl_seconds=ttl_seconds)

    def _key(self, manager: str, package: str) -> tuple[str, str]:
        if not manager or not package:
            raise ValueError("manager and package must be non-empty strings")
        return (manager.strip().lower(), package.strip().lower())

    def get(self, manager: str, package: str) -> Any | None:
        return self._cache.get(self._key(manager, package))

    def put(self, manager: str, package: str, metadata: Any, ttl_seconds: float | None = None) -> None:
        self._cache.set(self._key(manager, package), metadata, ttl_seconds)

    def invalidate(self, manager: str | None = None, package: str | None = None) -> int:
        removed = 0
        # Invalidate one package or all entries for a package manager.
        for key in list(self._cache.dump()["entries"]):
            manager_name, package_name = key["key"]
            if (manager is None or manager_name == manager.strip().lower()) and (package is None or package_name == package.strip().lower()):
                if self._cache.delete((manager_name, package_name)):
                    removed += 1
        return removed

    def stats(self) -> CacheStats:
        return self._cache.stats()
