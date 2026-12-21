"""Semaphore-based concurrency limits and resource quota checks."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator


@dataclass
class ResourceQuota:
    """Upper bounds for concurrent work on a host."""

    max_cpu_percent: float = 80.0
    max_memory_mb: int = 8192
    max_disk_mb: int = 102_400
    max_network_mbps: int = 1000
    max_concurrent_tasks: int = 4
    max_file_descriptors: int = 10_000

    @classmethod
    def for_system(cls, cpu_cores: int, total_memory_mb: int, total_disk_mb: int = 102_400) -> "ResourceQuota":
        """Derive conservative quotas from detected hardware."""
        cores = max(1, int(cpu_cores))
        return cls(
            max_cpu_percent=80.0,
            max_memory_mb=max(512, int(total_memory_mb * 0.8)),
            max_disk_mb=max(1024, int(total_disk_mb * 0.8)),
            max_concurrent_tasks=max(1, min(cores, 4)),
        )


@dataclass
class ResourceUsage:
    cpu_percent: float = 0.0
    memory_mb: int = 0
    disk_mb: int = 0
    network_mbps: int = 0
    active_tasks: int = 0
    open_files: int = 0


class QuotaExceededError(RuntimeError):
    """Raised when a required resource allocation would exceed a quota."""


class ConcurrencyLimiter:
    """Named counting semaphores plus optional resource quota validation."""

    def __init__(self, default_limit: int = 4, quotas: ResourceQuota | None = None) -> None:
        if default_limit < 1:
            raise ValueError("default_limit must be >= 1")
        self._default_limit = default_limit
        self._quotas = quotas or ResourceQuota(max_concurrent_tasks=default_limit)
        self._lock = threading.RLock()
        self._semaphores: dict[str, threading.BoundedSemaphore] = {}
        self._usage = ResourceUsage()

    def _semaphore(self, name: str, limit: int | None) -> threading.BoundedSemaphore:
        if not name or not name.strip():
            raise ValueError("name must be a non-empty string")
        with self._lock:
            semaphore = self._semaphores.get(name)
            if semaphore is None:
                effective = limit or self._default_limit
                if effective < 1:
                    raise ValueError("limit must be >= 1")
                semaphore = threading.BoundedSemaphore(effective)
                self._semaphores[name] = semaphore
            return semaphore

    def try_acquire(self, name: str = "default", limit: int | None = None) -> bool:
        """Acquire a permit without blocking; return True when acquired."""
        semaphore = self._semaphore(name, limit)
        if semaphore.acquire(blocking=False):
            with self._lock:
                self._usage.active_tasks += 1
            return True
        return False

    def acquire(self, name: str = "default", limit: int | None = None, timeout: float | None = None) -> bool:
        """Acquire a permit, blocking up to ``timeout`` seconds if given."""
        semaphore = self._semaphore(name, limit)
        acquired = semaphore.acquire(blocking=True, timeout=timeout)
        if acquired:
            with self._lock:
                self._usage.active_tasks += 1
        return acquired

    def release(self, name: str = "default") -> None:
        """Release a permit previously acquired for ``name``."""
        with self._lock:
            semaphore = self._semaphores.get(name)
            if semaphore is None:
                raise ValueError(f"Unknown limiter: {name}")
            self._usage.active_tasks = max(0, self._usage.active_tasks - 1)
        semaphore.release()

    @contextmanager
    def slot(self, name: str = "default", limit: int | None = None, timeout: float | None = None) -> Iterator[None]:
        """Context manager acquiring and releasing a permit."""
        if not self.acquire(name, limit, timeout):
            raise TimeoutError(f"Timed out waiting for permit on {name!r}")
        try:
            yield
        finally:
            self.release(name)

    def available(self, name: str = "default", limit: int | None = None) -> int:
        semaphore = self._semaphore(name, limit)
        return max(0, semaphore._value)  # noqa: SLF001 - stdlib semaphore exposes no public counter

    @property
    def usage(self) -> ResourceUsage:
        with self._lock:
            return ResourceUsage(**vars(self._usage))

    @property
    def quotas(self) -> ResourceQuota:
        with self._lock:
            return ResourceQuota(**vars(self._quotas))

    def update_usage(self, usage: ResourceUsage) -> None:
        with self._lock:
            self._usage = ResourceUsage(**vars(usage))

    def set_quotas(self, quotas: ResourceQuota) -> None:
        with self._lock:
            self._quotas = quotas

    def check_quota(self, required: ResourceUsage | None = None) -> None:
        """Validate ``required`` against remaining quota, raising on violation."""
        required = required or ResourceUsage()
        with self._lock:
            quota = self._quotas
            usage = self._usage
            if usage.cpu_percent + required.cpu_percent > quota.max_cpu_percent:
                raise QuotaExceededError("CPU quota exceeded")
            if usage.memory_mb + required.memory_mb > quota.max_memory_mb:
                raise QuotaExceededError("Memory quota exceeded")
            if usage.disk_mb + required.disk_mb > quota.max_disk_mb:
                raise QuotaExceededError("Disk quota exceeded")
            if usage.network_mbps + required.network_mbps > quota.max_network_mbps:
                raise QuotaExceededError("Network quota exceeded")
            if usage.active_tasks + max(1, required.active_tasks) > quota.max_concurrent_tasks:
                raise QuotaExceededError("Concurrent task quota exceeded")
