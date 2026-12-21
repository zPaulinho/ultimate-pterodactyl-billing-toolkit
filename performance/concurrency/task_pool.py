"""Priority-aware thread task pool used by the performance optimizer."""

from __future__ import annotations

import heapq
import itertools
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Callable


class TaskPriority(IntEnum):
    LOW = 0
    NORMAL = 1
    HIGH = 2
    CRITICAL = 3


@dataclass(frozen=True)
class TaskPoolStats:
    workers: int
    max_concurrent: int
    pending: int
    active: int
    completed: int
    failed: int


class PoolClosedError(RuntimeError):
    """Raised when submitting to a shut down pool."""


class TaskPool:
    """Fixed-size worker pool with priority ordering and bounded concurrency.

    Higher priority tasks are dequeued first. Ties preserve FIFO submission
    order. Workers are daemon threads so a forgotten shutdown never blocks
    interpreter exit.
    """

    def __init__(self, worker_count: int = 4, max_concurrent: int | None = None) -> None:
        if worker_count < 1:
            raise ValueError("worker_count must be >= 1")
        if max_concurrent is not None and max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        self._worker_count = worker_count
        self._max_concurrent = max_concurrent or worker_count
        self._queue: list[tuple[int, int, str, Callable[..., Any], tuple[Any, ...], dict[str, Any], Future[Any]]] = []
        self._seq = itertools.count()
        self._condition = threading.Condition()
        self._idle_workers = 0
        self._active = 0
        self._completed = 0
        self._failed = 0
        self._closed = False
        self._workers: list[threading.Thread] = []
        for i in range(self._worker_count):
            thread = threading.Thread(target=self._worker_loop, name=f"perf-task-{i}", daemon=True)
            thread.start()
            self._workers.append(thread)

    @property
    def worker_count(self) -> int:
        return self._worker_count

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    @property
    def available_permits(self) -> int:
        with self._condition:
            return max(0, self._max_concurrent - self._active)

    def submit(
        self,
        fn: Callable[..., Any],
        *args: Any,
        priority: TaskPriority | int = TaskPriority.NORMAL,
        name: str | None = None,
        **kwargs: Any,
    ) -> Future[Any]:
        """Schedule ``fn(*args, **kwargs)`` and return a :class:`Future`."""
        if not callable(fn):
            raise TypeError("fn must be callable")
        try:
            prio = TaskPriority(priority)
        except ValueError as exc:
            raise ValueError(f"Invalid priority: {priority!r}") from exc
        future: Future[Any] = Future()
        with self._condition:
            if self._closed:
                raise PoolClosedError("TaskPool is closed")
            task_name = name or getattr(fn, "__name__", repr(fn))
            heapq.heappush(self._queue, (-int(prio), next(self._seq), task_name, fn, args, kwargs, future))
            self._condition.notify()
        return future

    def _worker_loop(self) -> None:
        while True:
            with self._condition:
                while not self._closed and (not self._queue or self._active >= self._max_concurrent):
                    self._idle_workers += 1
                    self._condition.wait()
                    self._idle_workers -= 1
                if self._closed and not self._queue:
                    return
                if not self._queue:
                    continue
                _, _, _, fn, args, kwargs, future = heapq.heappop(self._queue)
                self._active += 1
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:  # propagate all failures through the Future
                with self._condition:
                    self._failed += 1
                    self._active -= 1
                    self._condition.notify_all()
                future.set_exception(exc)
            else:
                with self._condition:
                    self._completed += 1
                    self._active -= 1
                    self._condition.notify_all()
                future.set_result(result)

    def map(self, fn: Callable[..., Any], items: list[Any], *, priority: TaskPriority | int = TaskPriority.NORMAL) -> list[Any]:
        """Submit all items with the same function and return results in order."""
        futures = [self.submit(fn, item, priority=priority) for item in items]
        return [future.result() for future in futures]

    def stats(self) -> TaskPoolStats:
        with self._condition:
            return TaskPoolStats(
                workers=self._worker_count,
                max_concurrent=self._max_concurrent,
                pending=len(self._queue),
                active=self._active,
                completed=self._completed,
                failed=self._failed,
            )

    def shutdown(self, wait: bool = True, *, cancel_pending: bool = False) -> None:
        """Stop accepting work and join workers.

        If ``cancel_pending`` is true queued (not yet started) futures are
        cancelled with :class:`concurrent.futures.CancelledError`.
        """
        with self._condition:
            self._closed = True
            pending = []
            if cancel_pending:
                while self._queue:
                    pending.append(heapq.heappop(self._queue)[-1])
            self._condition.notify_all()
        for future in pending:
            future.cancel()
        if wait:
            for thread in self._workers:
                thread.join(timeout=30.0)

    def __enter__(self) -> "TaskPool":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.shutdown(wait=True)
