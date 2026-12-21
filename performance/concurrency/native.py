"""Thin adapters around the Rust concurrent primitives (optional).

These wrappers are only available when the native ``hosting_deployer_rust``
extension is compiled. They exist so the optimizer can use the Rust engine
directly where its API fits (task pool callbacks, native limiter/monitor and
the single-step scheduler) while higher-level orchestration keeps Python's
thread-based scheduler for parallel DAG execution and rich results.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from performance.rust_bridge import get_rust_module


class NativeUnavailableError(RuntimeError):
    """Raised when the native extension is not built/importable."""


def _module() -> Any:
    module = get_rust_module()
    if module is None:
        raise NativeUnavailableError(
            "hosting_deployer_rust is not available; build engine/rust-core first"
        )
    return module


class NativeTaskPool:
    """Callback-oriented task pool backed by the Rust Tokio engine."""

    def __init__(self, worker_count: int = 4, max_concurrent: int = 8) -> None:
        module = _module()
        self._pool = module.PyTaskPool(int(worker_count), int(max_concurrent))

    def submit(self, callback: Callable[[], Any], priority: str = "normal") -> None:
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._pool.spawn(callback, priority)

    @property
    def worker_count(self) -> int:
        return int(self._pool.worker_count())

    @property
    def available_permits(self) -> int:
        return int(self._pool.available_permits())

    @property
    def is_shutdown(self) -> bool:
        return bool(self._pool.is_shutdown())

    def shutdown(self) -> None:
        """Drain queued callbacks and stop the worker tasks (idempotent)."""
        self._pool.shutdown()


class NativeConcurrencyLimiter:
    """Adapter for the Rust semaphore/quota limiter."""

    def __init__(self, default_limit: int = 4, max_cpu_percent: float = 80.0, max_memory_mb: int = 8192, max_concurrent_tasks: int = 4) -> None:
        module = _module()
        self._limiter = module.PyConcurrencyLimiter(int(default_limit), float(max_cpu_percent), int(max_memory_mb), int(max_concurrent_tasks))

    def try_acquire(self, name: str = "default", limit: int = 1) -> Any | None:
        return self._limiter.try_acquire(name, int(limit))

    def acquire(self, name: str = "default", limit: int = 1) -> Any:
        return self._limiter.acquire(name, int(limit))

    def check_quota(self, cpu_percent: float = 0.0, memory_mb: int = 0, disk_mb: int = 0, active_tasks: int = 1) -> None:
        self._limiter.check_quota(float(cpu_percent), int(memory_mb), int(disk_mb), int(active_tasks))

    def quotas(self) -> tuple[float, int, int, int, int]:
        return self._limiter.get_quotas()


@dataclass
class NativeSnapshot:
    timestamp: int
    cpu_percent: float
    memory_used_mb: int
    memory_total_mb: int
    swap_used_mb: int
    swap_total_mb: int
    disk_read_mbps: float
    disk_write_mbps: float
    network_rx_mbps: float
    network_tx_mbps: float
    load_average: tuple[float, float, float]
    open_files: int = 0


class NativeResourceMonitor:
    """Adapter for the Rust sysinfo-based resource monitor."""

    def __init__(self, sample_interval_ms: int = 1000, history_size: int = 300, cpu_threshold_percent: float = 80.0, memory_threshold_percent: float = 85.0) -> None:
        module = _module()
        self._monitor = module.PyResourceMonitor(int(sample_interval_ms), int(history_size), float(cpu_threshold_percent), float(memory_threshold_percent))

    def start(self) -> None:
        self._monitor.start()

    def stop(self) -> None:
        self._monitor.stop()

    @property
    def is_running(self) -> bool:
        return bool(self._monitor.is_running())

    def latest(self) -> NativeSnapshot | None:
        snap = self._monitor.get_latest()
        if snap is None:
            return None
        return self._snapshot_to_dataclass(snap)

    def history(self) -> list[NativeSnapshot]:
        return [self._snapshot_to_dataclass(s) for s in self._monitor.get_history()]

    def latest_bottleneck(self) -> Any | None:
        return self._monitor.get_latest_bottleneck()

    def bottlenecks(self) -> list[Any]:
        return list(self._monitor.get_bottlenecks())

    @staticmethod
    def _snapshot_to_dataclass(snap: Any) -> NativeSnapshot:
        return NativeSnapshot(
            timestamp=int(snap.timestamp),
            cpu_percent=float(snap.cpu_percent),
            memory_used_mb=int(snap.memory_used_mb),
            memory_total_mb=int(snap.memory_total_mb),
            swap_used_mb=int(snap.swap_used_mb),
            swap_total_mb=int(snap.swap_total_mb),
            disk_read_mbps=float(snap.disk_read_mbps),
            disk_write_mbps=float(snap.disk_write_mbps),
            network_rx_mbps=float(snap.network_rx_mbps),
            network_tx_mbps=float(snap.network_tx_mbps),
            load_average=tuple(snap.load_average),  # type: ignore[arg-type]
            open_files=int(getattr(snap, "open_files", 0)),
        )


class NativeStepScheduler:
    """Adapter for the Rust DAG scheduler (executes one runnable step per call)."""

    def __init__(self, max_concurrent: int = 4, resource_limits: dict[str, Any] | None = None) -> None:
        module = _module()
        limits = resource_limits or {}
        self._scheduler = module.PyStepScheduler(
            int(max_concurrent),
            float(limits.get("cpu_cores", 4.0)),
            int(limits.get("memory_mb", 4096)),
            int(limits.get("disk_mb", 10240)),
            int(limits.get("network_mbps", 1000)),
        )

    def add_step(self, step_id: str, name: str, dependencies: list[str] | None = None, priority: str = "normal", cpu_cores: float = 0.0, memory_mb: int = 0, disk_mb: int = 0, network_mbps: int = 0) -> None:
        self._scheduler.add_step(step_id, name, dependencies or [], priority, float(cpu_cores), int(memory_mb), int(disk_mb), int(network_mbps))

    def finalize(self) -> None:
        self._scheduler.finalize()

    def execute_next(self, callback: Callable[[str, str], Any]) -> tuple[str, bool, str | None] | None:
        result = self._scheduler.execute_next(callback)
        if result is None:
            return None
        step_id, success, output = result
        return (str(step_id), bool(success), output)

    @property
    def is_complete(self) -> bool:
        return bool(self._scheduler.is_complete())

    @property
    def has_failures(self) -> bool:
        return bool(self._scheduler.has_failures())

    def status(self) -> dict[str, int]:
        total, pending, running, completed, failed = self._scheduler.status()
        return {"total": total, "pending": pending, "running": running, "completed": completed, "failed": failed}


def measure_native_scan(target_label: str = "local") -> dict[str, Any]:
    """Run a native scan and return timing/metadata for benchmarks."""
    module = _module()
    runner = module.PyScannerRunner(4, 300)
    started = time.perf_counter()
    report = runner.scan(target_label)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "elapsed_ms": elapsed_ms,
        "probe_duration_ms": int(report.probe_duration_ms),
        "target_label": report.target_label,
        "os_id": report.os_id,
    }
