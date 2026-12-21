"""Tests for Generation 2 Phase 3 — Performance Optimizer."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from performance import (
    RUST_AVAILABLE,
    BaselineStore,
    BenchmarkResult,
    BenchmarkRunner,
    BottleneckDetector,
    BottleneckSeverity,
    BottleneckThresholds,
    CacheManager,
    CacheProfile,
    ConcurrencyLimiter,
    DependencyCache,
    HardwareAdapter,
    InstallationProfiler,
    PerformanceOptimizer,
    ProbeCache,
    QuotaExceededError,
    ResourceCost,
    ResourceMonitor,
    ResourceQuota,
    ResourceSnapshot,
    ResourceUsage,
    SchedulerCycleError,
    SchedulerError,
    Step,
    StepScheduler,
    StepStatus,
    TaskPool,
    TaskPriority,
    TTLCache,
    run_steps,
)
from performance.concurrency import PoolClosedError
from performance.concurrency.native import (
    NativeConcurrencyLimiter,
    NativeResourceMonitor,
    NativeStepScheduler,
    NativeTaskPool,
    NativeUnavailableError,
    measure_native_scan,
)
from performance.rust_bridge import RustInfo, rust_info


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
class TestTTLCache:
    def test_set_get_and_expiry_with_fake_clock(self):
        now = [100.0]
        cache = TTLCache(max_entries=4, default_ttl_seconds=10, clock=lambda: now[0])
        cache.set("k", "v")
        assert cache.get("k") == "v"
        assert cache.contains("k")
        now[0] = 109.9
        assert cache.get("k") == "v"
        now[0] = 110.0
        assert cache.get("k") is None
        stats = cache.stats()
        assert stats.expirations == 1
        assert stats.misses == 1
        assert stats.hits == 2

    def test_zero_ttl_expires_immediately(self):
        now = [0.0]
        cache = TTLCache(clock=lambda: now[0])
        cache.set("k", 1, ttl_seconds=0)
        assert cache.get("k") is None
        assert not cache.contains("k")

    def test_lru_eviction_keeps_recently_used(self):
        cache = TTLCache(max_entries=2, default_ttl_seconds=60)
        cache.set("a", 1)
        cache.set("b", 2)
        assert cache.get("a") == 1  # move a to MRU; b is LRU
        cache.set("c", 3)
        assert cache.get("a") == 1
        assert cache.get("b") is None
        assert cache.get("c") == 3
        stats = cache.stats()
        assert stats.evictions == 1
        assert stats.size == 2
        assert stats.hit_rate == pytest.approx(3 / 4)

    def test_get_or_set_only_calls_factory_once(self):
        cache = TTLCache()
        calls = []

        def factory():
            calls.append(1)
            return {"x": 1}

        assert cache.get_or_set("k", factory) == {"x": 1}
        assert cache.get_or_set("k", factory) == {"x": 1}
        assert len(calls) == 1

    def test_delete_clear_purge_and_resize(self):
        now = [0.0]
        cache = TTLCache(max_entries=3, clock=lambda: now[0])
        cache.set("a", 1, ttl_seconds=5)
        cache.set("b", 2, ttl_seconds=50)
        cache.set("c", 3, ttl_seconds=50)
        assert cache.delete("a") is True
        assert cache.delete("missing") is False
        now[0] = 10.0
        cache.set("expired", 9, ttl_seconds=1)
        now[0] = 12.0
        assert cache.purge_expired() == 1
        cache.set("d", 4)
        cache.resize(2)
        assert cache.stats().size == 2
        cache.clear()
        assert cache.stats().size == 0
        with pytest.raises(ValueError):
            cache.resize(0)

    def test_validation_errors(self):
        with pytest.raises(ValueError):
            TTLCache(max_entries=0)
        with pytest.raises(ValueError):
            TTLCache(default_ttl_seconds=-1)
        cache = TTLCache()
        with pytest.raises(ValueError):
            cache.set("k", "v", ttl_seconds=-5)

    def test_save_and_load_roundtrip_permissions(self, tmp_path: Path):
        path = tmp_path / "cache.json"
        cache = TTLCache(max_entries=5, default_ttl_seconds=60)
        cache.set("a", {"nested": [1, 2]})
        cache.set("b", 42)
        cache.save(path)
        assert path.exists()
        assert oct(path.stat().st_mode & 0o777) == "0o600"
        assert not list(tmp_path.glob(".*.tmp"))

        loaded = TTLCache(max_entries=5)
        assert loaded.load(path) == 2
        assert loaded.get("a") == {"nested": [1, 2]}
        assert loaded.get("b") == 42
        assert loaded.load(tmp_path / "missing.json") == 0

        bad = tmp_path / "bad.json"
        bad.write_text('{"version": 99}', encoding="utf-8")
        with pytest.raises(ValueError):
            loaded.load(bad)

    def test_load_payload_skips_malformed_entries(self):
        cache = TTLCache()
        loaded = cache.load_payload(
            {
                "version": 1,
                "entries": [
                    {"key": "ok", "value": 1, "ttl": 60},
                    {"value": "no-key", "ttl": 60},
                    {"key": "bad-ttl", "value": 2, "ttl": -5},
                    "not-a-dict",
                ],
            }
        )
        assert loaded == 1
        assert cache.get("ok") == 1


class TestCacheManager:
    def test_namespaces_are_isolated(self):
        manager = CacheManager(max_entries=10, default_ttl_seconds=30)
        manager.set("probes", "a", 1)
        manager.set("deps", "a", 2)
        assert manager.get("probes", "a") == 1
        assert manager.get("deps", "a") == 2
        assert manager.namespaces() == ["deps", "probes"]
        assert manager.delete("probes", "a") is True
        assert manager.delete("missing", "a") is False
        assert set(manager.stats()) == {"deps", "probes"}
        manager.clear("probes")
        assert manager.get("probes", "a") is None
        manager.clear()
        assert manager.get("deps", "a") is None
        with pytest.raises(ValueError):
            manager.cache("  ")

    def test_apply_hardware_profile_resizes_existing_caches(self):
        manager = CacheManager(max_entries=100)
        cache = manager.cache("ns")
        for i in range(10):
            cache.set(str(i), i)
        manager.apply_hardware_profile(CacheProfile(max_entries_per_namespace=3, default_ttl_seconds=120.0))
        assert cache.stats().max_entries == 3
        assert cache.stats().size == 3
        assert manager.cache("new").stats().max_entries == 3
        assert manager.cache("new").default_ttl_seconds == 120.0

    def test_probe_cache(self):
        cache = ProbeCache(max_entries=4, ttl_seconds=60)

        class Report:
            target_label = "  My-Host "

        report = Report()
        cache.put(report)
        assert cache.get("my-host") is report
        assert cache.get("other") is None
        assert cache.invalidate("MY-HOST") is True
        assert cache.get("my-host") is None
        cache.clear()
        assert cache.stats().size == 0
        with pytest.raises(ValueError):
            cache.get("")
        with pytest.raises(ValueError):
            cache.put(object())

    def test_dependency_cache_and_invalidation(self):
        cache = DependencyCache(max_entries=10)
        cache.put("apt", "nginx", {"version": "1.24"})
        cache.put("apt", "redis", {"version": "7.4"})
        cache.put("dnf", "nginx", {"version": "1.26"})
        assert cache.get("APT", "NGINX") == {"version": "1.24"}
        assert cache.invalidate(package="nginx") == 2
        assert cache.get("apt", "nginx") is None
        assert cache.get("dnf", "nginx") is None
        assert cache.get("apt", "redis") is not None
        assert cache.invalidate(manager="apt") == 1
        assert cache.get("apt", "redis") is None
        with pytest.raises(ValueError):
            cache.put("", "x", 1)


# ---------------------------------------------------------------------------
# TaskPool
# ---------------------------------------------------------------------------
class TestTaskPool:
    def test_priority_ordering_with_single_worker(self):
        pool = TaskPool(worker_count=1, max_concurrent=1)
        gate = threading.Event()
        started = threading.Event()
        order: list[str] = []
        lock = threading.Lock()

        def blocker():
            started.set()
            gate.wait(2.0)
            with lock:
                order.append("blocker")

        def make(name):
            def run():
                with lock:
                    order.append(name)
            return run

        f_block = pool.submit(blocker, priority=TaskPriority.NORMAL)
        assert started.wait(1.0)
        f_low = pool.submit(make("low"), priority=TaskPriority.LOW)
        f_crit = pool.submit(make("critical"), priority=TaskPriority.CRITICAL)
        f_normal = pool.submit(make("normal"), priority=TaskPriority.NORMAL)
        gate.set()
        for future in (f_block, f_low, f_crit, f_normal):
            future.result(timeout=2.0)
        pool.shutdown()
        assert order == ["blocker", "critical", "normal", "low"]

    def test_exception_is_propagated_and_counted(self):
        with TaskPool(2, 2) as pool:
            future = pool.submit(lambda: 1 / 0)
            with pytest.raises(ZeroDivisionError):
                future.result(timeout=2.0)
            assert pool.stats().failed == 1
            assert pool.submit(lambda: "ok").result(timeout=2.0) == "ok"
            assert pool.stats().completed == 1

    def test_max_concurrent_is_enforced(self):
        lock = threading.Lock()
        active = 0
        peak = 0

        def work():
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.03)
            with lock:
                active -= 1

        with TaskPool(worker_count=6, max_concurrent=2) as pool:
            futures = [pool.submit(work) for _ in range(8)]
            for future in futures:
                future.result(timeout=5.0)
            assert pool.stats().completed == 8
        assert peak <= 2

    def test_map_preserves_order_and_shutdown_rejects(self):
        pool = TaskPool(3)
        assert pool.map(lambda x: x * x, [1, 2, 3, 4]) == [1, 4, 9, 16]
        assert pool.available_permits >= 0
        pool.shutdown()
        with pytest.raises(PoolClosedError):
            pool.submit(lambda: None)
        with pytest.raises(ValueError):
            TaskPool(0)
        with pytest.raises(ValueError):
            TaskPool(1, 0)
        with pytest.raises(TypeError):
            TaskPool(1).submit("not-callable")
        with pytest.raises(ValueError):
            TaskPool(1).submit(lambda: None, priority=99)


# ---------------------------------------------------------------------------
# StepScheduler
# ---------------------------------------------------------------------------
class TestStepScheduler:
    def test_runs_dependencies_before_dependents(self):
        events: list[str] = []
        lock = threading.Lock()

        def note(name, value=None):
            def action():
                with lock:
                    events.append(name)
                return value
            return action

        scheduler = StepScheduler(max_concurrent=4)
        scheduler.add_step(step_id="a", name="A", action=note("a", 1))
        scheduler.add_step(step_id="b", name="B", action=note("b", 2))
        scheduler.add_step(step_id="c", name="C", action=note("c", 3), dependencies=["a", "b"])
        scheduler.add_step(step_id="d", name="D", action=note("d"), dependencies=["c"])
        report = scheduler.run()
        assert report.all_succeeded
        assert report.results["a"].output == 1
        assert events.index("c") > events.index("a")
        assert events.index("c") > events.index("b")
        assert events.index("d") > events.index("c")
        assert report.failed == []
        assert report.total_duration_seconds >= 0

    def test_independent_steps_run_in_parallel(self):
        barrier = threading.Barrier(2)

        def wait_peer():
            barrier.wait(timeout=3.0)
            return "ok"

        steps = [
            Step("a", "A", wait_peer),
            Step("b", "B", wait_peer),
        ]
        report = run_steps(steps, max_concurrent=2)
        assert report.all_succeeded, report.failed

    def test_cycle_detection_and_validation(self):
        scheduler = StepScheduler()
        scheduler.add_step(step_id="a", name="A", action=lambda: None, dependencies=["b"])
        scheduler.add_step(step_id="b", name="B", action=lambda: None, dependencies=["a"])
        with pytest.raises(SchedulerCycleError):
            scheduler.run()

        scheduler = StepScheduler()
        scheduler.add_step(step_id="a", name="A", action=lambda: None, dependencies=["missing"])
        with pytest.raises(SchedulerError):
            scheduler.validate()

        scheduler = StepScheduler()
        scheduler.add_step(step_id="a", name="A", action=lambda: None, dependencies=["a"])
        with pytest.raises(SchedulerError):
            scheduler.validate()

        scheduler = StepScheduler()
        scheduler.add_step(step_id="a", name="A", action=lambda: None)
        with pytest.raises(SchedulerError):
            scheduler.add_step(step_id="a", name="A2", action=lambda: None)

        with pytest.raises(SchedulerError):
            Step("", "empty", lambda: None)
        with pytest.raises(TypeError):
            Step("a", "A", "not-callable")  # type: ignore[arg-type]
        with pytest.raises(SchedulerError):
            Step("a", "A", lambda: None, max_retries=-1)

    def test_retries_until_success(self):
        attempts = {"n": 0}

        def flaky():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise RuntimeError("transient")
            return "recovered"

        scheduler = StepScheduler()
        scheduler.add_step(Step("x", "Flaky", flaky, max_retries=2))
        report = scheduler.run()
        assert report.all_succeeded
        result = report.results["x"]
        assert result.attempts == 3
        assert result.output == "recovered"

    def test_permanent_failure_skips_dependents_but_allows_independent(self):
        def boom():
            raise ValueError("bad")

        scheduler = StepScheduler(max_concurrent=2)
        scheduler.add_step(Step("fail", "Fail", boom, priority=TaskPriority.CRITICAL))
        scheduler.add_step(Step("child", "Child", lambda: "never", dependencies=["fail"]))
        scheduler.add_step(Step("free", "Free", lambda: "ran", priority=TaskPriority.LOW))
        report = scheduler.run()
        assert report.results["fail"].status is StepStatus.FAILED
        assert "ValueError: bad" in (report.results["fail"].error or "")
        assert report.results["child"].status is StepStatus.SKIPPED
        assert report.results["free"].status is StepStatus.SUCCEEDED
        assert report.failed == ["fail"]

    def test_fail_fast_skips_pending_steps(self):
        def boom():
            raise RuntimeError("stop")

        scheduler = StepScheduler(max_concurrent=1)
        scheduler.add_step(Step("first", "First", boom, priority=TaskPriority.CRITICAL))
        scheduler.add_step(Step("second", "Second", lambda: "not run", priority=TaskPriority.LOW))
        report = scheduler.run(fail_fast=True)
        assert report.results["first"].status is StepStatus.FAILED
        assert report.results["second"].status is StepStatus.SKIPPED
        assert report.results["second"].error == "Skipped after failure (fail_fast)"

    def test_cancel_before_run_cancels_all(self):
        scheduler = StepScheduler()
        scheduler.add_step(Step("a", "A", lambda: 1))
        scheduler.add_step(Step("b", "B", lambda: 2))
        scheduler.cancel()
        report = scheduler.run()
        assert report.cancelled
        assert {r.status for r in report.results.values()} == {StepStatus.CANCELLED}

    def test_resource_limits(self):
        limits = ResourceCost(cpu_cores=1.0, memory_mb=1024, disk_mb=100, network_mbps=100)
        scheduler = StepScheduler(max_concurrent=2, resource_limits=limits)
        scheduler.add_step(Step("too_big", "Too big", lambda: None, resource_cost=ResourceCost(cpu_cores=2.0)))
        with pytest.raises(SchedulerError):
            scheduler.validate()

        scheduler = StepScheduler(max_concurrent=2, resource_limits=limits)
        scheduler.add_step(Step("a", "A", lambda: "a", resource_cost=ResourceCost(cpu_cores=0.6, memory_mb=256)))
        scheduler.add_step(Step("b", "B", lambda: "b", resource_cost=ResourceCost(cpu_cores=0.6, memory_mb=256)))
        report = scheduler.run()
        assert report.all_succeeded

        cost = ResourceCost(cpu_cores=0.5, memory_mb=10)
        assert cost.fits_within(limits)
        assert not ResourceCost(cpu_cores=2.5).fits_within(limits)
        combined = ResourceCost(cpu_cores=0.5, memory_mb=100) + ResourceCost(cpu_cores=0.25, memory_mb=50)
        assert combined.cpu_cores == 0.75 and combined.memory_mb == 150
        remaining = combined - ResourceCost(cpu_cores=10.0)
        assert remaining.cpu_cores == 0.0

    def test_callbacks_and_empty_scheduler(self):
        seen_start: list[str] = []
        seen_complete: list[str] = []
        scheduler = StepScheduler(max_concurrent=1)
        scheduler.add_step(Step("a", "A", lambda: 5))
        report = scheduler.run(
            on_step_start=lambda s: seen_start.append(s.step_id),
            on_step_complete=lambda r: seen_complete.append(r.step_id),
        )
        assert seen_start == ["a"]
        assert seen_complete == ["a"]
        assert report.results["a"].duration_seconds >= 0
        assert scheduler.step("a") is not None
        assert scheduler.step("missing") is None

        empty = StepScheduler().run()
        assert empty.results == {}
        assert not empty.all_succeeded


# ---------------------------------------------------------------------------
# ConcurrencyLimiter
# ---------------------------------------------------------------------------
class TestConcurrencyLimiter:
    def test_try_acquire_release_and_available(self):
        limiter = ConcurrencyLimiter(default_limit=2)
        assert limiter.try_acquire("db") is True
        assert limiter.try_acquire("db") is True
        assert limiter.try_acquire("db") is False
        assert limiter.usage.active_tasks == 2
        assert limiter.available("db") == 0
        limiter.release("db")
        assert limiter.usage.active_tasks == 1
        assert limiter.try_acquire("db") is True
        with pytest.raises(ValueError):
            limiter.release("unknown")
        with pytest.raises(ValueError):
            ConcurrencyLimiter(0)
        with pytest.raises(ValueError):
            limiter.try_acquire("")

    def test_acquire_timeout_and_context_manager(self):
        limiter = ConcurrencyLimiter(default_limit=1)
        assert limiter.acquire("x", timeout=0.01) is True
        assert limiter.acquire("x", timeout=0.01) is False
        limiter.release("x")
        with limiter.slot("x"):
            assert limiter.usage.active_tasks == 1
            assert limiter.acquire("x", timeout=0.01) is False
        assert limiter.usage.active_tasks == 0
        assert limiter.acquire("x", timeout=0.01) is True
        with pytest.raises(TimeoutError):
            with limiter.slot("x", timeout=0.01):
                pass
        limiter.release("x")
        assert limiter.usage.active_tasks == 0
        with pytest.raises(ValueError):
            with limiter.slot("", limit=1):
                pass

    def test_partitioned_slots_are_independent(self):
        limiter = ConcurrencyLimiter(default_limit=1)
        assert limiter.acquire("a") is True
        assert limiter.acquire("b") is True
        assert limiter.usage.active_tasks == 2
        limiter.release("a")
        limiter.release("b")
        assert limiter.usage.active_tasks == 0

    def test_quotas_and_validation(self):
        quota = ResourceQuota.for_system(8, 8192, 100_000)
        assert quota.max_concurrent_tasks == 4
        assert quota.max_memory_mb == int(8192 * 0.8)
        limiter = ConcurrencyLimiter(4, quotas=quota)
        limiter.check_quota(ResourceUsage(cpu_percent=10, memory_mb=100, disk_mb=100, active_tasks=1))
        with pytest.raises(QuotaExceededError):
            limiter.check_quota(ResourceUsage(cpu_percent=90))
        with pytest.raises(QuotaExceededError):
            limiter.check_quota(ResourceUsage(memory_mb=quota.max_memory_mb + 1))
        with pytest.raises(QuotaExceededError):
            limiter.check_quota(ResourceUsage(disk_mb=quota.max_disk_mb + 1))
        with pytest.raises(QuotaExceededError):
            limiter.check_quota(ResourceUsage(network_mbps=quota.max_network_mbps + 1))
        with pytest.raises(QuotaExceededError):
            limiter.check_quota(ResourceUsage(active_tasks=5))
        limiter.update_usage(ResourceUsage(cpu_percent=80.0))
        with pytest.raises(QuotaExceededError):
            limiter.check_quota(ResourceUsage(cpu_percent=1.0))
        limiter.set_quotas(ResourceQuota(max_cpu_percent=50.0))
        assert limiter.quotas.max_cpu_percent == 50.0


# ---------------------------------------------------------------------------
# Resource monitor & bottlenecks
# ---------------------------------------------------------------------------
class TestResourceMonitor:
    def test_injected_sampler_and_bounded_history(self):
        counter = {"n": 0}

        def sampler():
            counter["n"] += 1
            return ResourceSnapshot(timestamp=float(counter["n"]), cpu_percent=10.0, memory_total_mb=1000, memory_used_mb=250)

        monitor = ResourceMonitor(0.01, 3, sampler=sampler)
        assert monitor.backend == "custom"
        monitor.start()
        time.sleep(0.12)
        monitor.stop()
        history = monitor.history()
        assert 1 <= len(history) <= 3
        assert monitor.latest() is history[-1]
        assert history[-1].memory_percent == pytest.approx(25.0)
        monitor.clear()
        assert monitor.history() == []
        with pytest.raises(ValueError):
            ResourceMonitor(0, 1)
        with pytest.raises(ValueError):
            ResourceMonitor(1, 0)

    def test_sample_now_validates_sampler_output(self):
        monitor = ResourceMonitor(sampler=lambda: "bad")  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            monitor.sample_now()

    def test_fallback_backend(self):
        monitor = ResourceMonitor(0.05, 2, backend="unknown")
        assert monitor.backend == "fallback"
        snapshot = monitor.sample_now()
        assert isinstance(snapshot, ResourceSnapshot)
        assert snapshot.memory_total_mb >= 0
        assert monitor.latest() is snapshot

    def test_native_backend_when_available(self):
        if not RUST_AVAILABLE:
            pytest.skip("Rust extension not built")
        monitor = ResourceMonitor(0.1, 5)
        assert monitor.backend == "native"
        snapshot = monitor.sample_now()
        assert snapshot.memory_total_mb > 0
        assert snapshot.timestamp > 0
        with monitor:
            time.sleep(0.25)
            assert monitor.latest() is not None
        assert not monitor.running

    def test_snapshot_helpers(self):
        snap = ResourceSnapshot(timestamp=1.0, memory_used_mb=512, memory_total_mb=1024, swap_used_mb=25, swap_total_mb=100)
        assert snap.memory_percent == 50.0
        assert snap.swap_percent == 25.0
        assert ResourceSnapshot(timestamp=1.0).memory_percent == 0.0
        assert ResourceSnapshot(timestamp=1.0).swap_percent == 0.0
        assert snap.to_dict()["load_average"] == [0.0, 0.0, 0.0]


class TestBottleneckDetector:
    HEALTHY = ResourceSnapshot(
        timestamp=1.0,
        cpu_percent=10.0,
        memory_used_mb=1024,
        memory_total_mb=4096,
        load_average=(0.5, 0.5, 0.5),
    )

    def test_healthy_snapshot(self):
        detector = BottleneckDetector()
        report = detector.analyze(self.HEALTHY, cpu_cores=4)
        assert report.bottlenecks == []
        assert report.overall_score == 100
        assert report.is_healthy
        assert report.critical_count == 0

    def test_all_bottlenecks_detected(self):
        stressed = ResourceSnapshot(
            timestamp=2.0,
            cpu_percent=99.0,
            memory_used_mb=980,
            memory_total_mb=1000,
            swap_used_mb=900,
            swap_total_mb=1000,
            disk_read_mbps=600,
            disk_write_mbps=500,
            network_rx_mbps=900,
            network_tx_mbps=900,
            load_average=(20.0, 15.0, 10.0),
        )
        report = BottleneckDetector().analyze(stressed, cpu_cores=2)
        resources = {b.resource: b for b in report.bottlenecks}
        assert set(resources) == {"CPU", "Memory", "Swap", "Disk I/O", "Network", "Load Average"}
        assert resources["CPU"].severity is BottleneckSeverity.CRITICAL
        assert resources["Memory"].severity is BottleneckSeverity.CRITICAL
        assert report.critical_count == 4
        assert 0 <= report.overall_score < 100
        data = report.to_dict()
        assert data["bottlenecks"][0]["severity"] in {"critical", "warning", "info"}

    def test_thresholds_and_profiler_analysis(self):
        detector = BottleneckDetector(BottleneckThresholds(cpu_percent=50.0, load_per_core=100.0))
        snap = ResourceSnapshot(timestamp=1.0, cpu_percent=60.0, memory_total_mb=100, memory_used_mb=10, load_average=(0.0, 0.0, 0.0))
        report = detector.analyze(snap, cpu_cores=1)
        assert [b.resource for b in report.bottlenecks] == ["CPU"]
        assert report.bottlenecks[0].severity is BottleneckSeverity.WARNING

        profiler = InstallationProfiler()
        profiler.start()
        profiler.record("slow-step", 5.0, category="install")
        profiler.record("fast-step", 1.0, category="install")
        report = BottleneckDetector(BottleneckThresholds(load_per_core=100.0)).analyze(
            self.HEALTHY, cpu_cores=1, profiler_report=profiler.report()
        )
        assert any(b.resource == "Step:slow-step" for b in report.bottlenecks)
        assert report.bottlenecks[-1].severity is BottleneckSeverity.INFO

    def test_history(self):
        detector = BottleneckDetector()
        reports = detector.analyze_history([self.HEALTHY, self.HEALTHY], cpu_cores=2)
        assert len(reports) == 2
        assert all(r.overall_score == 100 for r in reports)


# ---------------------------------------------------------------------------
# Profiler
# ---------------------------------------------------------------------------
class TestInstallationProfiler:
    def test_track_record_and_report(self):
        profiler = InstallationProfiler()
        profiler.start()
        with profiler.track("download", category="network"):
            time.sleep(0.01)
        with profiler.track("install", category="system"):
            time.sleep(0.01)
        profiler.stop()
        report = profiler.report()
        assert len(report.steps) == 2
        assert report.total_seconds > 0
        assert set(report.categories) == {"network", "system"}
        assert report.categories["network"] > 0
        assert report.slowest is not None
        assert set(report.step_breakdown()) == {"download", "install"}
        assert ProfileReport_roundtrip(report)["total_seconds"] == report.total_seconds

    def test_recording_error_marks_unsuccessful(self):
        profiler = InstallationProfiler()
        with pytest.raises(RuntimeError):
            with profiler.track("bad"):
                raise RuntimeError("x")
        report = profiler.report()
        assert len(report.steps) == 1
        assert report.steps[0].success is False
        with pytest.raises(ValueError):
            profiler.record("neg", -1)
        profiler.reset()
        assert profiler.report().steps == []

    def test_compare_detects_regression(self):
        profiler = InstallationProfiler()
        profiler.start()
        profiler.record("a", 12.0)
        profiler.record("b", 2.0)
        baseline = {
            "total_seconds": 10.0,
            "steps": [
                {"name": "a", "duration_seconds": 8.0, "category": "general", "success": True},
                {"name": "b", "duration_seconds": 2.0, "category": "general", "success": True},
            ],
            "categories": {"general": 10.0},
        }
        comparison = profiler.compare(baseline)
        assert comparison.regressed is True
        assert comparison.total_delta_seconds == pytest.approx(4.0)
        assert comparison.total_delta_percent == pytest.approx(40.0)
        assert comparison.step_deltas["a"] == pytest.approx(4.0)
        assert comparison.step_deltas["b"] == pytest.approx(0.0)

        improved = profiler.compare({**baseline, "total_seconds": 50.0})
        assert improved.regressed is False
        assert improved.total_delta_percent < 0

        empty_baseline = profiler.compare({"total_seconds": 0.0, "steps": [], "categories": {}})
        assert empty_baseline.total_delta_percent == 100.0

    def test_profile_report_from_dict(self):
        from performance.optimizer.profiler import ProfileReport

        report = ProfileReport.from_dict(
            {"total_seconds": 1.5, "steps": [{"name": "a", "duration_seconds": 1.5}], "categories": {"general": 1.5}}
        )
        assert report.steps[0].category == "general"
        assert report.to_dict()["categories"] == {"general": 1.5}


def ProfileReport_roundtrip(report):
    from performance.optimizer.profiler import ProfileReport

    assert isinstance(report, ProfileReport)
    return ProfileReport.from_dict(report.to_dict()).to_dict()


# ---------------------------------------------------------------------------
# Hardware adapter & facade
# ---------------------------------------------------------------------------
class TestHardwareAdapter:
    def _adapter(self, **overrides):
        from performance.optimizer.hardware_adapter import HardwareProfile

        data = dict(
            cpu_cores=8,
            cpu_threads=16,
            cpu_model="Test CPU",
            memory_total_mb=16384,
            memory_available_mb=8192,
            storage_type="nvme",
            storage_available_gb=100.0,
            gpu_name=None,
            is_virtual=False,
            kvm_supported=True,
            source="test",
        )
        data.update(overrides)
        return HardwareAdapter(HardwareProfile(**data))

    def test_recommendations_by_hardware(self):
        adapter = self._adapter()
        assert adapter.recommended_max_concurrent_steps() == 4
        assert adapter.io_concurrency() == 8
        assert adapter.cache_profile().max_entries_per_namespace == 2000
        assert adapter.storage_mb() == 102_400
        assert self._adapter(cpu_cores=2).recommended_max_concurrent_steps() == 2
        assert self._adapter(storage_type="hdd").io_concurrency() == 2
        assert self._adapter(storage_type="ssd").io_concurrency() == 8
        assert self._adapter(memory_total_mb=2048, storage_available_gb=0).cache_profile().max_entries_per_namespace == 250
        assert self._adapter(memory_total_mb=4096).cache_profile().max_entries_per_namespace == 500
        assert self._adapter(memory_total_mb=8192).cache_profile().max_entries_per_namespace == 1000

    def test_from_system_and_detect(self):
        adapter = HardwareAdapter.from_system()
        assert adapter.profile.cpu_cores >= 1
        assert adapter.profile.source == "system"
        assert adapter.profile.cpu_threads >= adapter.profile.cpu_cores
        detected = HardwareAdapter.detect(prefer_rust=False)
        assert detected.profile.source == "system"
        summary = self._adapter().summary()
        assert summary["max_concurrent_steps"] == 4
        assert summary["cache_entries"] == 2000

    def test_from_rust_when_available(self):
        if not RUST_AVAILABLE:
            pytest.skip("Rust extension not built")
        adapter = HardwareAdapter.from_rust()
        assert adapter.profile.source == "rust"
        assert adapter.profile.cpu_cores >= 1
        assert adapter.profile.memory_total_mb > 0
        assert adapter.profile.storage_type in {"nvme", "ssd", "hdd", "unknown"}

    def test_performance_optimizer_facade(self):
        optimizer = PerformanceOptimizer(use_rust=False).initialize()
        assert optimizer.hardware.profile.source == "system"
        assert optimizer.cache_manager.cache("probes").stats().max_entries >= 250
        scheduler = optimizer.create_scheduler()
        assert scheduler.max_concurrent == optimizer.hardware.recommended_max_concurrent_steps()
        snapshot = optimizer.sample()
        assert isinstance(snapshot, ResourceSnapshot)
        summary = optimizer.summary()
        assert summary.latest_snapshot is not None
        assert 0 <= summary.score <= 100
        assert set(summary.hardware) >= {"cpu_cores", "max_concurrent_steps", "cache_entries"}
        optimizer.check_quota(ResourceUsage(cpu_percent=1.0, memory_mb=1, disk_mb=1, active_tasks=0))


# ---------------------------------------------------------------------------
# Benchmarks & baselines
# ---------------------------------------------------------------------------
class TestBenchmarks:
    def test_benchmark_runner_statistics(self):
        calls = {"n": 0}

        def work():
            calls["n"] += 1
            time.sleep(0.002)
            return "x"

        runner = BenchmarkRunner()
        result = runner.benchmark("sample", work, iterations=3, warmup=1, metadata={"k": "v"})
        assert calls["n"] == 4
        assert result.iterations == 3
        assert result.min_ms <= result.mean_ms <= result.max_ms
        assert result.stdev_ms >= 0
        assert result.metadata == {"k": "v"}
        assert result.to_dict()["name"] == "sample"
        assert BenchmarkResult.from_dict(result.to_dict()).mean_ms == result.mean_ms
        with pytest.raises(ValueError):
            runner.benchmark("x", work, iterations=0)
        with pytest.raises(ValueError):
            runner.benchmark("x", work, warmup=-1)
        with pytest.raises(TypeError):
            runner.benchmark("x", "nope")  # type: ignore[arg-type]

    def test_benchmark_comparison(self):
        runner = BenchmarkRunner()
        baseline = BenchmarkResult("bench", 5, 0.5, 100.0, 90.0, 110.0, 5.0, 1.0)
        faster = BenchmarkResult("bench", 5, 0.25, 50.0, 45.0, 55.0, 2.0, 2.0)
        slower = BenchmarkResult("bench", 5, 0.7, 140.0, 130.0, 150.0, 5.0, 3.0)
        comparison = runner.compare(faster, baseline)
        assert comparison.speedup == pytest.approx(2.0)
        assert comparison.regressed is False
        assert comparison.delta_percent == pytest.approx(-50.0)
        regression = runner.compare(slower, baseline)
        assert regression.regressed is True
        assert regression.delta_percent == pytest.approx(40.0)
        same = runner.compare(baseline, baseline)
        assert same.regressed is False
        assert runner.compare(Baseline_result_zero(1, 0.0), baseline).speedup == float("inf")
        assert runner.compare(faster, Baseline_result_zero(1, 0.0)).speedup == 0.0

    def test_baseline_store_roundtrip(self, tmp_path: Path):
        path = tmp_path / "baselines.json"
        store = BaselineStore(path)
        assert store.names() == []
        assert store.compare(BenchmarkResult("bench", 1, 0.1, 10.0, 10.0, 10.0, 0.0, 1.0)) is None

        baseline = BenchmarkResult("bench", 5, 0.5, 10.0, 9.0, 11.0, 1.0, 1.0, {"v": 1})
        store.record(baseline)
        assert path.exists()
        assert store.get("bench").metadata == {"v": 1}
        assert store.names() == ["bench"]
        reloaded = BaselineStore(path)
        assert reloaded.get("bench").mean_ms == 10.0

        regressed = BenchmarkResult("bench", 5, 0.8, 16.0, 15.0, 17.0, 1.0, 2.0)
        comparison = reloaded.compare(regressed, threshold_percent=10.0)
        assert comparison is not None and comparison.regressed is True

        # overwrite=False keeps existing entry
        reloaded.record(BenchmarkResult("bench", 5, 0.1, 1.0, 1.0, 1.0, 0.0, 3.0), overwrite=False)
        assert reloaded.get("bench").mean_ms == 10.0
        assert reloaded.remove("bench") is True
        assert reloaded.remove("bench") is False
        assert BaselineStore(tmp_path / "missing.json").names() == []

    def test_baseline_store_handles_corrupt_file(self, tmp_path: Path):
        path = tmp_path / "bad.json"
        path.write_text("{not json", encoding="utf-8")
        store = BaselineStore(path)
        assert store.names() == []
        path.write_text('{"version": 2}', encoding="utf-8")
        assert BaselineStore(path).names() == []
        snapshot = BaselineStore(path)
        snapshot.record(BenchmarkResult("ok", 1, 0.1, 5.0, 4.0, 6.0, 0.0, 1.0))
        assert "ok" in snapshot.snapshot()


def Baseline_result_zero(iterations, mean):
    return BenchmarkResult("bench", iterations, 0.0, mean, mean, mean, 0.0, 0.0)


# ---------------------------------------------------------------------------
# Rust bridge & native adapters
# ---------------------------------------------------------------------------
class TestRustBridgeAndNative:
    def test_rust_info_matches_import_state(self):
        info = rust_info()
        assert isinstance(info, RustInfo)
        assert info.available == RUST_AVAILABLE
        if RUST_AVAILABLE:
            assert info.version
            assert "PyScannerRunner" in info.classes

    def test_native_adapters_unavailable_path(self, monkeypatch):
        import performance.concurrency.native as native

        monkeypatch.setattr(native, "_module", lambda: (_ for _ in ()).throw(NativeUnavailableError("missing")))
        with pytest.raises(NativeUnavailableError):
            native.NativeTaskPool()
        with pytest.raises(NativeUnavailableError):
            native.NativeResourceMonitor()

    def test_native_task_pool(self):
        if not RUST_AVAILABLE:
            pytest.skip("Rust extension not built")
        pool = NativeTaskPool(2, 2)
        event = threading.Event()
        pool.submit(lambda: event.set(), "high")
        assert event.wait(3.0)
        assert pool.worker_count == 2
        assert pool.available_permits >= 0
        with pytest.raises(TypeError):
            pool.submit("nope")  # type: ignore[arg-type]

    def test_native_limiter(self):
        if not RUST_AVAILABLE:
            pytest.skip("Rust extension not built")
        limiter = NativeConcurrencyLimiter(1, max_cpu_percent=80.0, max_memory_mb=1024, max_concurrent_tasks=1)
        permit = limiter.try_acquire("x", 1)
        assert permit is not None
        assert limiter.try_acquire("x", 1) is None
        permit.release()
        assert limiter.try_acquire("x", 1) is not None
        assert len(limiter.quotas()) == 5
        with pytest.raises(RuntimeError):
            limiter.check_quota(cpu_percent=100.0)

    def test_native_monitor(self):
        if not RUST_AVAILABLE:
            pytest.skip("Rust extension not built")
        monitor = NativeResourceMonitor(sample_interval_ms=100, history_size=5)
        monitor.start()
        time.sleep(0.25)
        latest = monitor.latest()
        assert latest is not None
        assert latest.memory_total_mb > 0
        assert monitor.history()
        monitor.stop()

    def test_native_step_scheduler(self):
        if not RUST_AVAILABLE:
            pytest.skip("Rust extension not built")
        scheduler = NativeStepScheduler(2, {"cpu_cores": 4.0, "memory_mb": 4096, "disk_mb": 1024, "network_mbps": 1000})
        scheduler.add_step("a", "Step A")
        scheduler.add_step("b", "Step B", ["a"], "high")
        scheduler.finalize()
        assert scheduler.status() == {"total": 2, "pending": 1, "running": 0, "completed": 0, "failed": 0}
        first = scheduler.execute_next(lambda sid, name: f"done-{sid}")
        assert first == ("a", True, "done-a")
        second = scheduler.execute_next(lambda sid, name: f"done-{sid}")
        assert second == ("b", True, "done-b")
        assert scheduler.is_complete
        assert not scheduler.has_failures
        assert scheduler.execute_next(lambda sid, name: None) is None

    def test_measure_native_scan_defaults(self):
        if not RUST_AVAILABLE:
            pytest.skip("Rust extension not built")
        result = measure_native_scan("local")
        assert result["target_label"] == "local"
        assert result["elapsed_ms"] >= 0
        assert "probe_duration_ms" in result
