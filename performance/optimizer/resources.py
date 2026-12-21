"""Resource sampling and history for the Performance Optimizer."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Callable

from performance.rust_bridge import RUST_AVAILABLE

logger = logging.getLogger(__name__)


@dataclass
class ResourceSnapshot:
    timestamp: float
    cpu_percent: float = 0.0
    memory_used_mb: int = 0
    memory_total_mb: int = 0
    swap_used_mb: int = 0
    swap_total_mb: int = 0
    disk_read_mbps: float = 0.0
    disk_write_mbps: float = 0.0
    network_rx_mbps: float = 0.0
    network_tx_mbps: float = 0.0
    load_average: tuple[float, float, float] = (0.0, 0.0, 0.0)
    active_tasks: int = 0
    open_files: int = 0

    @property
    def memory_percent(self) -> float:
        if self.memory_total_mb <= 0:
            return 0.0
        return (self.memory_used_mb / self.memory_total_mb) * 100.0

    @property
    def swap_percent(self) -> float:
        if self.swap_total_mb <= 0:
            return 0.0
        return (self.swap_used_mb / self.swap_total_mb) * 100.0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["load_average"] = list(self.load_average)
        return data


def _fallback_snapshot() -> ResourceSnapshot:
    """Best-effort snapshot without psutil or the native module."""
    load = (0.0, 0.0, 0.0)
    if hasattr(os, "getloadavg"):
        try:
            load = tuple(os.getloadavg())  # type: ignore[assignment]
        except OSError:
            pass
    memory_total_mb = 0
    memory_available_mb = 0
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        total_pages = os.sysconf("SC_PHYS_PAGES")
        if page_size > 0 and total_pages > 0:
            memory_total_mb = int((page_size * total_pages) / (1024 * 1024))
        avail_pages = os.sysconf("SC_AVPHYS_PAGES")
        if page_size > 0 and avail_pages > 0:
            memory_available_mb = int((page_size * avail_pages) / (1024 * 1024))
    except (ValueError, OSError, AttributeError):
        pass
    return ResourceSnapshot(
        timestamp=time.time(),
        cpu_percent=0.0,
        memory_used_mb=max(0, memory_total_mb - memory_available_mb),
        memory_total_mb=memory_total_mb,
        load_average=load,
    )


def _psutil_monitor():
    import psutil  # type: ignore

    def sample() -> ResourceSnapshot:
        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        try:
            load = tuple(os.getloadavg())  # type: ignore[assignment]
        except (OSError, AttributeError):
            load = (0.0, 0.0, 0.0)
        return ResourceSnapshot(
            timestamp=time.time(),
            cpu_percent=float(psutil.cpu_percent(interval=None)),
            memory_used_mb=int(vm.used / (1024 * 1024)),
            memory_total_mb=int(vm.total / (1024 * 1024)),
            swap_used_mb=int(swap.used / (1024 * 1024)),
            swap_total_mb=int(swap.total / (1024 * 1024)),
            load_average=load,
        )

    return sample


class ResourceMonitor:
    """Periodic CPU/RAM/disk/network sampler with bounded history.

    Backends (in order of preference):
      * ``sampler`` injected callable (useful for tests/custom metrics)
      * Rust ``PyResourceMonitor`` when the native extension is available
      * ``psutil`` when installed
      * POSIX fallback (load average + memory; CPU% unavailable -> 0.0)
    """

    def __init__(
        self,
        sample_interval_seconds: float = 1.0,
        history_size: int = 300,
        *,
        sampler: Callable[[], ResourceSnapshot] | None = None,
        backend: str = "auto",
    ) -> None:
        if sample_interval_seconds <= 0:
            raise ValueError("sample_interval_seconds must be > 0")
        if history_size < 1:
            raise ValueError("history_size must be >= 1")
        self.sample_interval_seconds = float(sample_interval_seconds)
        self.history_size = history_size
        self._sampler = sampler
        self._backend = "custom" if sampler is not None else "fallback"
        self._native: Any | None = None
        self._native_interval_ms = max(1, int(sample_interval_seconds * 1000))
        self._history: deque[ResourceSnapshot] = deque(maxlen=history_size)
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        if sampler is None:
            if backend in ("auto", "native") and RUST_AVAILABLE:
                self._backend = "native"
            elif backend in ("auto", "psutil"):
                try:
                    self._sampler = _psutil_monitor()
                    self._backend = "psutil"
                except Exception:
                    self._backend = "fallback"
                    self._sampler = _fallback_snapshot
            elif backend == "native":
                self._backend = "fallback"
                self._sampler = _fallback_snapshot
            else:
                self._backend = "fallback"
                self._sampler = _fallback_snapshot

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def running(self) -> bool:
        if self._native is not None:
            return True
        return self._thread is not None and self._thread.is_alive()

    # -- single sample ---------------------------------------------------
    def _ensure_native(self) -> None:
        if self._native is None:
            from performance.concurrency.native import NativeResourceMonitor

            self._native = NativeResourceMonitor(
                sample_interval_ms=self._native_interval_ms,
                history_size=self.history_size,
            )
            self._native.start()
            time.sleep(max(0.05, min(0.25, self.sample_interval_seconds)))

    def sample_now(self) -> ResourceSnapshot:
        """Take/return a fresh snapshot from the configured backend."""
        if self._backend == "native":
            self._ensure_native()
            native_snap = self._native.latest()
            if native_snap is None:
                raise RuntimeError("Native resource monitor has no samples yet")
            snapshot = ResourceSnapshot(
                timestamp=float(native_snap.timestamp),
                cpu_percent=native_snap.cpu_percent,
                memory_used_mb=native_snap.memory_used_mb,
                memory_total_mb=native_snap.memory_total_mb,
                swap_used_mb=native_snap.swap_used_mb,
                swap_total_mb=native_snap.swap_total_mb,
                disk_read_mbps=native_snap.disk_read_mbps,
                disk_write_mbps=native_snap.disk_write_mbps,
                network_rx_mbps=native_snap.network_rx_mbps,
                network_tx_mbps=native_snap.network_tx_mbps,
                load_average=native_snap.load_average,
            )
            self.record(snapshot)
            return snapshot
        assert self._sampler is not None
        snapshot = self._sampler()
        if not isinstance(snapshot, ResourceSnapshot):
            raise TypeError("sampler must return a ResourceSnapshot")
        self.record(snapshot)
        return snapshot

    def record(self, snapshot: ResourceSnapshot) -> None:
        """Append a manually provided snapshot to the history."""
        with self._lock:
            self._history.append(snapshot)

    # -- background sampling --------------------------------------------
    def start(self) -> None:
        if self.running:
            return
        self._stop_event.clear()
        if self._backend == "native":
            self._ensure_native()
            return
        self._thread = threading.Thread(target=self._loop, name="perf-resource-monitor", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.sample_now()
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Resource sampling error: %s", exc)
            self._stop_event.wait(self.sample_interval_seconds)

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=max(1.0, self.sample_interval_seconds * 2))
            self._thread = None
        if self._native is not None:
            self._native.stop()
            self._native = None

    def latest(self) -> ResourceSnapshot | None:
        if self._native is not None:
            native_snap = self._native.latest()
            if native_snap is None:
                return None
            return ResourceSnapshot(
                timestamp=float(native_snap.timestamp),
                cpu_percent=native_snap.cpu_percent,
                memory_used_mb=native_snap.memory_used_mb,
                memory_total_mb=native_snap.memory_total_mb,
                swap_used_mb=native_snap.swap_used_mb,
                swap_total_mb=native_snap.swap_total_mb,
                disk_read_mbps=native_snap.disk_read_mbps,
                disk_write_mbps=native_snap.disk_write_mbps,
                network_rx_mbps=native_snap.network_rx_mbps,
                network_tx_mbps=native_snap.network_tx_mbps,
                load_average=native_snap.load_average,
            )
        with self._lock:
            return self._history[-1] if self._history else None

    def history(self) -> list[ResourceSnapshot]:
        with self._lock:
            return list(self._history)

    def clear(self) -> None:
        with self._lock:
            self._history.clear()

    def __enter__(self) -> "ResourceMonitor":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
