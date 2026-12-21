"""Thread-safe TTL/LRU cache with optional atomic JSON persistence."""

from __future__ import annotations

import json
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Generic, Hashable, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


@dataclass(frozen=True)
class CacheStats:
    """Snapshot of cache counters."""

    size: int
    max_entries: int
    hits: int
    misses: int
    evictions: int
    expirations: int

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    @property
    def hit_ratio(self) -> float:
        return self.hit_rate


class TTLCache(Generic[K, V]):
    """In-memory cache with per-entry TTL and LRU eviction.

    All public methods are safe to call from multiple threads.
    """

    def __init__(self, max_entries: int = 1000, default_ttl_seconds: float = 300.0, *, clock: Callable[[], float] | None = None) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        if default_ttl_seconds < 0:
            raise ValueError("default_ttl_seconds must be >= 0")
        self._max_entries = max_entries
        self._default_ttl = default_ttl_seconds
        self._clock = clock or time.monotonic
        self._entries: "OrderedDict[K, tuple[V, float]]" = OrderedDict()
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._expirations = 0

    @property
    def max_entries(self) -> int:
        return self._max_entries

    @property
    def default_ttl_seconds(self) -> float:
        return self._default_ttl

    def _is_expired(self, expires_at: float, now: float) -> bool:
        return expires_at <= now

    def get(self, key: K, default: Any = None) -> Any:
        with self._lock:
            now = self._clock()
            item = self._entries.get(key)
            if item is None:
                self._misses += 1
                return default
            value, expires_at = item
            if self._is_expired(expires_at, now):
                del self._entries[key]
                self._expirations += 1
                self._misses += 1
                return default
            self._entries.move_to_end(key)
            self._hits += 1
            return value

    def peek(self, key: K, default: Any = None) -> Any:
        """Read without updating hit/miss counters or LRU order."""
        with self._lock:
            item = self._entries.get(key)
            if item is None or self._is_expired(item[1], self._clock()):
                return default
            return item[0]

    def set(self, key: K, value: V, ttl_seconds: float | None = None) -> None:
        ttl = self._default_ttl if ttl_seconds is None else ttl_seconds
        if ttl < 0:
            raise ValueError("ttl_seconds must be >= 0")
        with self._lock:
            now = self._clock()
            self._entries[key] = (value, now + ttl)
            self._entries.move_to_end(key)
            # Drop expired entries first (cheap), then enforce LRU capacity.
            expired = [k for k, (_, exp) in self._entries.items() if self._is_expired(exp, now)]
            for k in expired:
                del self._entries[k]
                self._expirations += 1
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
                self._evictions += 1

    def get_or_set(self, key: K, factory: Callable[[], V], ttl_seconds: float | None = None) -> V:
        sentinel = object()
        existing = self.get(key, sentinel)
        if existing is not sentinel:
            return existing  # type: ignore[return-value]
        value = factory()
        self.set(key, value, ttl_seconds)
        return value

    def delete(self, key: K) -> bool:
        with self._lock:
            return self._entries.pop(key, None) is not None

    def invalidate(self, key: K) -> bool:
        return self.delete(key)

    def contains(self, key: K) -> bool:
        sentinel = object()
        return self.peek(key, sentinel) is not sentinel

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def purge_expired(self) -> int:
        with self._lock:
            now = self._clock()
            expired = [k for k, (_, exp) in self._entries.items() if self._is_expired(exp, now)]
            for k in expired:
                del self._entries[k]
            self._expirations += len(expired)
            return len(expired)

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                size=len(self._entries),
                max_entries=self._max_entries,
                hits=self._hits,
                misses=self._misses,
                evictions=self._evictions,
                expirations=self._expirations,
            )

    def resize(self, max_entries: int) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        with self._lock:
            self._max_entries = max_entries
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
                self._evictions += 1

    # -- persistence -----------------------------------------------------
    def dump(self) -> dict[str, Any]:
        """Return a JSON-serializable payload of non-expired entries."""
        with self._lock:
            now = self._clock()
            entries = []
            for key, (value, expires_at) in self._entries.items():
                remaining = expires_at - now
                if remaining > 0:
                    entries.append({"key": key, "value": value, "ttl": remaining})
            return {"version": 1, "entries": entries}

    def load_payload(self, payload: dict[str, Any]) -> int:
        """Load entries produced by :meth:`dump`; malformed entries are skipped."""
        if not isinstance(payload, dict) or payload.get("version") != 1:
            raise ValueError("Unsupported cache payload")
        entries = payload.get("entries")
        if not isinstance(entries, list):
            raise ValueError("Invalid cache payload: entries must be a list")
        loaded = 0
        for item in entries:
            if not isinstance(item, dict) or "key" not in item or "value" not in item:
                continue
            ttl = item.get("ttl", self._default_ttl)
            if not isinstance(ttl, (int, float)) or ttl <= 0:
                continue
            try:
                self.set(item["key"], item["value"], float(ttl))
                loaded += 1
            except (TypeError, ValueError):
                continue
        return loaded

    def save(self, path: str | os.PathLike[str]) -> None:
        """Atomically persist the cache contents to ``path`` as JSON."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.dump()
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2, sort_keys=False), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def load(self, path: str | os.PathLike[str]) -> int:
        """Load persistent cache contents from ``path`` if it exists."""
        target = Path(path)
        if not target.exists():
            return 0
        payload = json.loads(target.read_text(encoding="utf-8"))
        return self.load_payload(payload)
