"""DAG-based step scheduler with parallelism, retries and resource limits."""

from __future__ import annotations

import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from performance.concurrency.task_pool import TaskPriority


class SchedulerError(ValueError):
    """Base error for invalid scheduler definitions."""


class SchedulerCycleError(SchedulerError):
    """Raised when the dependency graph contains a cycle."""


@dataclass(frozen=True)
class ResourceCost:
    cpu_cores: float = 0.0
    memory_mb: int = 0
    disk_mb: int = 0
    network_mbps: int = 0

    def __add__(self, other: "ResourceCost") -> "ResourceCost":
        return ResourceCost(
            cpu_cores=self.cpu_cores + other.cpu_cores,
            memory_mb=self.memory_mb + other.memory_mb,
            disk_mb=self.disk_mb + other.disk_mb,
            network_mbps=self.network_mbps + other.network_mbps,
        )

    def __sub__(self, other: "ResourceCost") -> "ResourceCost":
        return ResourceCost(
            cpu_cores=max(0.0, self.cpu_cores - other.cpu_cores),
            memory_mb=max(0, self.memory_mb - other.memory_mb),
            disk_mb=max(0, self.disk_mb - other.disk_mb),
            network_mbps=max(0, self.network_mbps - other.network_mbps),
        )

    def fits_within(self, limit: "ResourceCost") -> bool:
        return (
            self.cpu_cores <= limit.cpu_cores
            and self.memory_mb <= limit.memory_mb
            and self.disk_mb <= limit.disk_mb
            and self.network_mbps <= limit.network_mbps
        )


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


@dataclass
class Step:
    """Single unit of work in a deployment workflow."""

    step_id: str
    name: str
    action: Callable[[], Any]
    dependencies: tuple[str, ...] = ()
    priority: TaskPriority = TaskPriority.NORMAL
    max_retries: int = 0
    retry_delay_seconds: float = 0.0
    resource_cost: ResourceCost = field(default_factory=ResourceCost)
    destructive: bool = False

    def __post_init__(self) -> None:
        if not self.step_id or not self.step_id.strip():
            raise SchedulerError("step_id must be a non-empty string")
        if not callable(self.action):
            raise TypeError(f"action for step {self.step_id!r} must be callable")
        if self.max_retries < 0:
            raise SchedulerError("max_retries must be >= 0")
        self.dependencies = tuple(dict.fromkeys(self.dependencies))


@dataclass
class StepResult:
    step_id: str
    name: str
    status: StepStatus
    output: Any = None
    error: str | None = None
    attempts: int = 0
    duration_seconds: float = 0.0


@dataclass
class SchedulerReport:
    results: dict[str, StepResult]
    order: list[str]
    total_duration_seconds: float
    cancelled: bool = False

    @property
    def succeeded(self) -> list[str]:
        return [sid for sid, res in self.results.items() if res.status is StepStatus.SUCCEEDED]

    @property
    def failed(self) -> list[str]:
        return [sid for sid, res in self.results.items() if res.status is StepStatus.FAILED]

    @property
    def all_succeeded(self) -> bool:
        return bool(self.results) and all(res.status is StepStatus.SUCCEEDED for res in self.results.values())


class StepScheduler:
    """Execute steps in dependency order, running independent steps in parallel."""

    def __init__(self, max_concurrent: int = 4, resource_limits: ResourceCost | None = None) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        self.max_concurrent = max_concurrent
        self.resource_limits = resource_limits
        self._steps: dict[str, Step] = {}
        self._cancel_event = threading.Event()
        self._lock = threading.RLock()

    def add_step(self, step: Step | None = None, **kwargs: Any) -> Step:
        """Register a :class:`Step` instance or construct one from keyword args."""
        if step is None:
            step = Step(**kwargs)
        elif kwargs:
            raise SchedulerError("Pass either a Step instance or keyword arguments, not both")
        with self._lock:
            if step.step_id in self._steps:
                raise SchedulerError(f"Duplicate step id: {step.step_id}")
            self._steps[step.step_id] = step
        return step

    def step(self, step_id: str) -> Step | None:
        with self._lock:
            return self._steps.get(step_id)

    def cancel(self) -> None:
        self._cancel_event.set()

    def reset_cancel(self) -> None:
        """Re-arm the scheduler after a cancellation."""
        self._cancel_event.clear()

    def validate(self) -> None:
        """Validate dependencies and reject cycles before any step executes."""
        with self._lock:
            steps = dict(self._steps)
        if not steps:
            return
        for step in steps.values():
            for dep in step.dependencies:
                if dep == step.step_id:
                    raise SchedulerError(f"Step {step.step_id!r} cannot depend on itself")
                if dep not in steps:
                    raise SchedulerError(f"Step {step.step_id!r} depends on unknown step {dep!r}")
            if self.resource_limits is not None and not step.resource_cost.fits_within(self.resource_limits):
                raise SchedulerError(
                    f"Step {step.step_id!r} resource cost exceeds scheduler limits"
                )
        # Kahn's algorithm for cycle detection and topological check.
        indegree = {sid: len(step.dependencies) for sid, step in steps.items()}
        dependents: dict[str, list[str]] = {sid: [] for sid in steps}
        for sid, step in steps.items():
            for dep in step.dependencies:
                dependents[dep].append(sid)
        queue = [sid for sid, deg in indegree.items() if deg == 0]
        visited = 0
        while queue:
            current = queue.pop()
            visited += 1
            for child in dependents[current]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
        if visited != len(steps):
            cycle_nodes = sorted(sid for sid, deg in indegree.items() if deg > 0)
            raise SchedulerCycleError(f"Dependency cycle detected involving: {', '.join(cycle_nodes)}")

    def run(
        self,
        *,
        on_step_start: Callable[[Step], None] | None = None,
        on_step_complete: Callable[[StepResult], None] | None = None,
        fail_fast: bool = False,
    ) -> SchedulerReport:
        """Execute all registered steps and return a report.

        When ``fail_fast`` is true, no new steps are dispatched after the first
        permanent failure; already running steps are allowed to finish.
        Pending steps that can no longer run are reported as ``SKIPPED``.
        """
        self.validate()
        start = time.perf_counter()
        with self._lock:
            steps = dict(self._steps)

        statuses: dict[str, StepStatus] = {sid: StepStatus.PENDING for sid in steps}
        results: dict[str, StepResult] = {}
        attempts: dict[str, int] = {sid: 0 for sid in steps}
        order: list[str] = []
        running: dict[Future[Any], tuple[Step, float]] = {}
        used = ResourceCost()
        fail_fast_triggered = False
        cancelled = False

        if not steps:
            return SchedulerReport({}, [], 0.0, cancelled=False)

        def dependencies_satisfied(step: Step) -> bool:
            return all(statuses[dep] is StepStatus.SUCCEEDED for dep in step.dependencies)

        def dependencies_failed(step: Step) -> bool:
            return any(statuses[dep] in (StepStatus.FAILED, StepStatus.SKIPPED, StepStatus.CANCELLED) for dep in step.dependencies)

        def record(result: StepResult) -> None:
            results[result.step_id] = result
            statuses[result.step_id] = result.status
            order.append(result.step_id)
            if on_step_complete is not None:
                on_step_complete(result)

        with ThreadPoolExecutor(max_workers=self.max_concurrent, thread_name_prefix="perf-step") as executor:
            while True:
                if self._cancel_event.is_set():
                    cancelled = True

                # Mark steps blocked by failed dependencies or cancellation.
                for sid, step in steps.items():
                    if statuses[sid] is not StepStatus.PENDING:
                        continue
                    if cancelled:
                        record(StepResult(sid, step.name, StepStatus.CANCELLED, attempts=attempts[sid]))
                    elif dependencies_failed(step):
                        record(StepResult(sid, step.name, StepStatus.SKIPPED, error="Dependency did not succeed"))
                    elif fail_fast_triggered:
                        record(StepResult(sid, step.name, StepStatus.SKIPPED, error="Skipped after failure (fail_fast)"))

                # Dispatch ready steps in priority order.
                while len(running) < self.max_concurrent and not cancelled and not self._cancel_event.is_set():
                    ready = [
                        step
                        for sid, step in steps.items()
                        if statuses[sid] is StepStatus.PENDING and dependencies_satisfied(step)
                    ]
                    if not ready:
                        break
                    ready.sort(key=lambda s: (-int(s.priority), list(steps).index(s.step_id)))
                    dispatched = False
                    for step in ready:
                        cost = step.resource_cost
                        if self.resource_limits is not None and not (used + cost).fits_within(self.resource_limits):
                            continue
                        statuses[step.step_id] = StepStatus.RUNNING
                        attempts[step.step_id] += 1
                        used = used + cost
                        if on_step_start is not None:
                            on_step_start(step)
                        step_started = time.perf_counter()
                        future = executor.submit(step.action)
                        running[future] = (step, step_started)
                        dispatched = True
                        break
                    if not dispatched:
                        # Ready steps exist but resource limits block them. If nothing
                        # is running either, no progress is possible: skip them.
                        if not running:
                            for step in ready:
                                record(
                                    StepResult(
                                        step.step_id,
                                        step.name,
                                        StepStatus.SKIPPED,
                                        error="Insufficient resource budget to run step",
                                        attempts=attempts[step.step_id],
                                    )
                                )
                        break

                # Termination check.
                if not running:
                    if all(status is not StepStatus.PENDING for status in statuses.values()):
                        break
                    if not any(dependencies_satisfied(step) for sid, step in steps.items() if statuses[sid] is StepStatus.PENDING):
                        reason = "Resource limits blocked pending steps" if any(
                            dependencies_satisfied(step) for sid, step in steps.items() if statuses[sid] is StepStatus.PENDING
                        ) else "Unresolvable dependency state"
                        for sid, step in steps.items():
                            if statuses[sid] is StepStatus.PENDING:
                                record(StepResult(sid, step.name, StepStatus.SKIPPED, error=reason, attempts=attempts[sid]))
                        break

                done, _ = wait(list(running), timeout=0.05, return_when=FIRST_COMPLETED)
                if not done:
                    continue
                for future in done:
                    step, step_started = running.pop(future)
                    duration = time.perf_counter() - step_started
                    used = used - step.resource_cost
                    try:
                        output = future.result()
                    except BaseException as exc:
                        error = f"{type(exc).__name__}: {exc}"
                        if attempts[step.step_id] <= step.max_retries and not self._cancel_event.is_set():
                            statuses[step.step_id] = StepStatus.PENDING
                            if step.retry_delay_seconds > 0:
                                time.sleep(step.retry_delay_seconds)
                            continue
                        record(
                            StepResult(
                                step.step_id,
                                step.name,
                                StepStatus.FAILED,
                                error=error,
                                attempts=attempts[step.step_id],
                                duration_seconds=duration,
                            )
                        )
                        if fail_fast:
                            fail_fast_triggered = True
                    else:
                        record(
                            StepResult(
                                step.step_id,
                                step.name,
                                StepStatus.SUCCEEDED,
                                output=output,
                                attempts=attempts[step.step_id],
                                duration_seconds=duration,
                            )
                        )

        # Any step still pending (defensive) is marked skipped.
        for sid, step in steps.items():
            if sid not in results:
                record(StepResult(sid, step.name, StepStatus.SKIPPED, error="Not executed"))

        return SchedulerReport(
            results=results,
            order=order,
            total_duration_seconds=time.perf_counter() - start,
            cancelled=cancelled or self._cancel_event.is_set(),
        )


def run_steps(
    steps: list[Step],
    *,
    max_concurrent: int = 4,
    resource_limits: ResourceCost | None = None,
    fail_fast: bool = False,
) -> SchedulerReport:
    """Convenience helper to build and run a scheduler in one call."""
    scheduler = StepScheduler(max_concurrent=max_concurrent, resource_limits=resource_limits)
    for step in steps:
        scheduler.add_step(step)
    return scheduler.run(fail_fast=fail_fast)
