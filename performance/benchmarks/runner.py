"""Micro-benchmark runner used by the Performance Optimizer."""

from __future__ import annotations

import statistics
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable


@dataclass
class BenchmarkResult:
    name: str
    iterations: int
    total_seconds: float
    mean_ms: float
    min_ms: float
    max_ms: float
    stdev_ms: float
    timestamp: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BenchmarkResult":
        return cls(
            name=str(data["name"]),
            iterations=int(data["iterations"]),
            total_seconds=float(data["total_seconds"]),
            mean_ms=float(data["mean_ms"]),
            min_ms=float(data["min_ms"]),
            max_ms=float(data["max_ms"]),
            stdev_ms=float(data.get("stdev_ms", 0.0)),
            timestamp=float(data.get("timestamp", 0.0)),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class BenchmarkComparison:
    name: str
    baseline_mean_ms: float
    current_mean_ms: float
    delta_ms: float
    delta_percent: float
    regressed: bool
    speedup: float


class BenchmarkRunner:
    """Runs a callable several times and reports timing statistics in ms."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.perf_counter

    def benchmark(
        self,
        name: str,
        func: Callable[[], Any],
        *,
        iterations: int = 5,
        warmup: int = 0,
        metadata: dict[str, Any] | None = None,
    ) -> BenchmarkResult:
        if not callable(func):
            raise TypeError("func must be callable")
        if iterations < 1:
            raise ValueError("iterations must be >= 1")
        if warmup < 0:
            raise ValueError("warmup must be >= 0")
        for _ in range(warmup):
            func()

        durations_ms: list[float] = []
        started = self._clock()
        for _ in range(iterations):
            t0 = self._clock()
            func()
            durations_ms.append((self._clock() - t0) * 1000.0)
        total_seconds = self._clock() - started

        mean_ms = statistics.fmean(durations_ms)
        return BenchmarkResult(
            name=name,
            iterations=iterations,
            total_seconds=total_seconds,
            mean_ms=mean_ms,
            min_ms=min(durations_ms),
            max_ms=max(durations_ms),
            stdev_ms=statistics.pstdev(durations_ms) if len(durations_ms) > 1 else 0.0,
            timestamp=time.time(),
            metadata=dict(metadata or {}),
        )

    def compare(
        self,
        current: BenchmarkResult,
        baseline: BenchmarkResult,
        *,
        regression_threshold_percent: float = 10.0,
    ) -> BenchmarkComparison:
        """Compare current against baseline; a higher mean is a regression."""
        delta = current.mean_ms - baseline.mean_ms
        delta_percent = (delta / baseline.mean_ms * 100.0) if baseline.mean_ms > 0 else 0.0
        if current.mean_ms == 0:
            speedup = float("inf")
        elif baseline.mean_ms == 0:
            speedup = 0.0
        else:
            speedup = baseline.mean_ms / current.mean_ms
        return BenchmarkComparison(
            name=current.name,
            baseline_mean_ms=baseline.mean_ms,
            current_mean_ms=current.mean_ms,
            delta_ms=delta,
            delta_percent=delta_percent,
            regressed=delta_percent > regression_threshold_percent,
            speedup=speedup,
        )
