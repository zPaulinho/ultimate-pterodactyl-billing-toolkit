"""High-level Performance Optimizer facade."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from performance.cache import CacheManager, CacheStats
from performance.concurrency import ConcurrencyLimiter, ResourceQuota, ResourceUsage, StepScheduler
from performance.optimizer.bottlenecks import BottleneckDetector, BottleneckReport
from performance.optimizer.hardware_adapter import HardwareAdapter
from performance.optimizer.profiler import InstallationProfiler
from performance.optimizer.resources import ResourceMonitor, ResourceSnapshot


@dataclass
class OptimizerSummary:
    hardware: dict[str, Any]
    cache_stats: dict[str, CacheStats]
    quotas: ResourceQuota
    latest_snapshot: ResourceSnapshot | None
    bottleneck: BottleneckReport | None

    @property
    def score(self) -> int:
        return self.bottleneck.overall_score if self.bottleneck is not None else 100


class PerformanceOptimizer:
    """Coordinates hardware adaptation, caches, limits, monitoring and profiling.

    Typical usage::

        optimizer = PerformanceOptimizer()
        optimizer.initialize()
        optimizer.monitor.start()
        ...
        optimizer.monitor.stop()
    """

    def __init__(self, *, use_rust: bool = True, sample_interval_seconds: float = 1.0) -> None:
        self.use_rust = use_rust
        self.hardware = HardwareAdapter.detect(prefer_rust=use_rust)
        self.cache_manager = CacheManager()
        self.profiler = InstallationProfiler()
        self.detector = BottleneckDetector()
        self.monitor = ResourceMonitor(sample_interval_seconds=sample_interval_seconds)
        quotas = ResourceQuota.for_system(
            cpu_cores=self.hardware.profile.cpu_cores,
            total_memory_mb=self.hardware.profile.memory_total_mb or 4096,
            total_disk_mb=self.hardware.storage_mb(),
        )
        self.limiter = ConcurrencyLimiter(default_limit=quotas.max_concurrent_tasks, quotas=quotas)
        self._initialized = False

    def initialize(self) -> "PerformanceOptimizer":
        """Apply hardware-derived cache sizing and quotas."""
        self.cache_manager.apply_hardware_profile(self.hardware.cache_profile())
        quotas = ResourceQuota.for_system(
            cpu_cores=self.hardware.profile.cpu_cores,
            total_memory_mb=self.hardware.profile.memory_total_mb or 4096,
            total_disk_mb=self.hardware.storage_mb(),
        )
        self.limiter.set_quotas(quotas)
        self._initialized = True
        return self

    def create_scheduler(self, *, max_concurrent: int | None = None) -> StepScheduler:
        limit = max_concurrent or self.hardware.recommended_max_concurrent_steps()
        return StepScheduler(max_concurrent=limit)

    def sample(self) -> ResourceSnapshot:
        snapshot = self.monitor.sample_now()
        return snapshot

    def analyze_latest(self) -> BottleneckReport | None:
        snapshot = self.monitor.latest()
        if snapshot is None:
            return None
        return self.detector.analyze(snapshot, cpu_cores=self.hardware.profile.cpu_cores, profiler_report=self.profiler.report())

    def summary(self) -> OptimizerSummary:
        return OptimizerSummary(
            hardware=self.hardware.summary(),
            cache_stats=self.cache_manager.stats(),
            quotas=self.limiter.quotas,
            latest_snapshot=self.monitor.latest(),
            bottleneck=self.analyze_latest(),
        )

    def check_quota(self, required: ResourceUsage | None = None) -> None:
        self.limiter.check_quota(required)
