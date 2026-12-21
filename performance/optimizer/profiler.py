"""Installation profiling and baseline comparison."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Iterator


@dataclass
class StepTiming:
    name: str
    duration_seconds: float
    category: str = "general"
    success: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProfileReport:
    total_seconds: float
    steps: list[StepTiming] = field(default_factory=list)
    categories: dict[str, float] = field(default_factory=dict)

    @property
    def slowest(self) -> StepTiming | None:
        return max(self.steps, key=lambda s: s.duration_seconds) if self.steps else None

    def step_breakdown(self) -> dict[str, float]:
        breakdown: dict[str, float] = {}
        for step in self.steps:
            breakdown[step.name] = breakdown.get(step.name, 0.0) + step.duration_seconds
        return breakdown

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_seconds": self.total_seconds,
            "steps": [s.to_dict() for s in self.steps],
            "categories": dict(self.categories),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProfileReport":
        steps = [StepTiming(**s) for s in data.get("steps", [])]
        return cls(
            total_seconds=float(data.get("total_seconds", 0.0)),
            steps=steps,
            categories={str(k): float(v) for k, v in data.get("categories", {}).items()},
        )


@dataclass
class ProfileComparison:
    total_delta_seconds: float
    total_delta_percent: float
    regressed: bool
    step_deltas: dict[str, float]


class InstallationProfiler:
    """Records wall-clock timings for installation steps and categories."""

    def __init__(self) -> None:
        self._started_at: float | None = None
        self._stopped_at: float | None = None
        self._steps: list[StepTiming] = []
        self._lock = threading.RLock()

    def start(self) -> None:
        with self._lock:
            self._started_at = time.perf_counter()
            self._stopped_at = None

    def stop(self) -> None:
        with self._lock:
            if self._stopped_at is None:
                self._stopped_at = time.perf_counter()

    def record(self, name: str, duration_seconds: float, *, category: str = "general", success: bool = True) -> StepTiming:
        if duration_seconds < 0:
            raise ValueError("duration_seconds must be >= 0")
        timing = StepTiming(name=name, duration_seconds=float(duration_seconds), category=category or "general", success=success)
        with self._lock:
            self._steps.append(timing)
        return timing

    @contextmanager
    def track(self, name: str, *, category: str = "general") -> Iterator[None]:
        started = time.perf_counter()
        success = False
        try:
            yield
            success = True
        finally:
            self.record(name, time.perf_counter() - started, category=category, success=success)

    def reset(self) -> None:
        with self._lock:
            self._steps.clear()
            self._started_at = None
            self._stopped_at = None

    def report(self) -> ProfileReport:
        with self._lock:
            steps = list(self._steps)
            start = self._started_at
            stop = self._stopped_at
        categories: dict[str, float] = {}
        for step in steps:
            categories[step.category] = categories.get(step.category, 0.0) + step.duration_seconds
        steps_total = sum(s.duration_seconds for s in steps)
        if start is not None:
            elapsed = (stop if stop is not None else time.perf_counter()) - start
            total = max(elapsed, steps_total)
        else:
            total = steps_total
        return ProfileReport(total_seconds=total, steps=steps, categories=categories)

    def compare(self, baseline: ProfileReport | dict[str, Any], *, regression_threshold_percent: float = 10.0) -> ProfileComparison:
        """Compare the current report against a baseline report."""
        if isinstance(baseline, dict):
            baseline = ProfileReport.from_dict(baseline)
        current = self.report()
        delta = current.total_seconds - baseline.total_seconds
        if baseline.total_seconds > 0:
            delta_percent = (delta / baseline.total_seconds) * 100.0
        else:
            delta_percent = 0.0 if abs(delta) < 1e-9 else 100.0
        current_steps = current.step_breakdown()
        baseline_steps = baseline.step_breakdown()
        step_deltas: dict[str, float] = {}
        for name in sorted(set(current_steps) | set(baseline_steps)):
            step_deltas[name] = current_steps.get(name, 0.0) - baseline_steps.get(name, 0.0)
        return ProfileComparison(
            total_delta_seconds=delta,
            total_delta_percent=delta_percent,
            regressed=delta_percent > regression_threshold_percent,
            step_deltas=step_deltas,
        )
