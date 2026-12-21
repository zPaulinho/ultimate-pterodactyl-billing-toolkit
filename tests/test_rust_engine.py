"""Tests for the Rust performance engine, native bindings, packaging and benchmarks."""

from __future__ import annotations

import json
import os
import platform
import time
import tomllib
from pathlib import Path

import pytest

from core.scanner import SystemScanReport, SystemScanner, scan_report_from_rust_payload
from deployment.base import CommandExecutor, CommandResult
from deployment.local import LocalExecutor
from performance.benchmarks import scanner_benchmark
from performance.rust_bridge import (
    RUST_AVAILABLE,
    get_rust_module,
    rust_info,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

_MINIMAL_PROBE = """===OS_RELEASE===
NAME="TestOS"
VERSION_ID="1.0"
ID=testos
PRETTY_NAME="TestOS 1.0"
===KERNEL_ARCH===
6.8.0-test
x86_64
===CPU===
Test CPU Model
4
===MEMINFO===
MemTotal:       8388608 kB
MemFree:        2097152 kB
MemAvailable:   4194304 kB
===DISK===
/dev/sda1 ext4 107374182400 53687091200 53687091200 50% /
===NET_IFACES===
eth0 10.0.0.5/24
===DNS===
nameserver 1.1.1.1
===VIRT===
kvm
===CMDLINE===
BOOT_IMAGE=/vmlinuz root=/dev/sda1
===VERSIONS===
Docker version 27.3.1, build abc
===PHP_MODS===
curl
PDO
===EXISTING===
PTERO_PANEL=0
WINGS=0
PAYMENTER=0
===SERVICES===
ssh.service
===PORTS===
0.0.0.0:22
===PRIVS===
0
"""


class _DummyExecutor(CommandExecutor):
    def __init__(self, stdout: str = _MINIMAL_PROBE, *, is_local: bool = False) -> None:
        self._stdout = stdout
        self.is_local = is_local
        self.calls = 0

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        self.calls += 1
        assert read_only is True
        assert stdin_data is not None
        return CommandResult(command=list(args), exit_code=0, stdout=self._stdout, stderr="")

    def read_file(self, remote_path: str) -> str:
        return ""

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        raise AssertionError("Scanner must never write files")

    def file_exists(self, remote_path: str) -> bool:
        return False

    def target_label(self) -> str:
        return "dummy-target"


FULL_RUST_PAYLOAD = {
    "target_label": "node-1",
    "os_id": "ubuntu",
    "os_name": "Ubuntu",
    "os_version": "24.04",
    "os_pretty": "Ubuntu 24.04 LTS",
    "kernel_version": "6.8.0-45-generic",
    "architecture": "amd64",
    "cpu_model": "AMD EPYC 7763",
    "cpu_cores": 8,
    "ram_total_mb": 16000,
    "ram_available_mb": 12000,
    "storage_total_gb": 200.5,
    "storage_available_gb": 180.25,
    "root_filesystem": "ext4",
    "network_interfaces": {"eth0": ["10.0.0.5"], "lo": ["127.0.0.1", "::1"]},
    "dns_servers": ["1.1.1.1"],
    "virtualization": "kvm",
    "swap_accounting_enabled": True,
    "docker_version": "27.3.1",
    "docker_compose_version": "2.29.7",
    "mariadb_version": "11.4.2",
    "mysql_version": None,
    "redis_version": "7.0.15",
    "nginx_version": "1.24.0",
    "php_version": "8.3.12",
    "php_modules": ["PDO", "curl", "pdo", "Core"],
    "existing_pterodactyl": True,
    "existing_pterodactyl_v2": False,
    "existing_wings": True,
    "existing_paymenter": False,
    "running_services": ["ssh.service", "docker.service"],
    "listening_ports": [3306, 22, 22, 70000, "bad"],
    "has_ssh_service": True,
    "has_admin_privileges": True,
}


# ---------------------------------------------------------------------------
# Pure-Python: Rust payload -> Generation 1 model, backend selection
# ---------------------------------------------------------------------------


def test_rust_payload_maps_to_generation1_model() -> None:
    report = scan_report_from_rust_payload(FULL_RUST_PAYLOAD, "fallback")
    assert isinstance(report, SystemScanReport)
    assert report.target_label == "node-1"
    assert report.os_id == "ubuntu"
    assert report.os_pretty == "Ubuntu 24.04 LTS"
    assert report.kernel_version == "6.8.0-45-generic"
    assert report.architecture == "amd64"
    assert report.cpu_cores == 8
    assert report.ram_total_mb == 16000
    assert report.storage_available_gb == pytest.approx(180.25)
    assert report.network_interfaces == {"eth0": ["10.0.0.5"], "lo": ["127.0.0.1", "::1"]}
    assert report.dns_servers == ["1.1.1.1"]
    assert report.virtualization == "kvm"
    assert report.swap_accounting_enabled is True
    assert report.docker_version == "27.3.1"
    assert report.mariadb_version == "11.4.2"
    assert report.mysql_version is None
    assert report.php_version == "8.3.12"
    # Rust's php_modules are normalised to the Python php_extensions contract.
    assert report.php_extensions == ["core", "curl", "pdo"]
    # Rust's existing_pterodactyl maps to existing_pterodactyl_panel.
    assert report.existing_pterodactyl_panel is True
    assert report.existing_wings is True
    assert report.existing_paymenter is False
    assert report.listening_ports == [22, 3306]
    assert report.running_services == ["ssh.service", "docker.service"]
    assert report.has_ssh_service is True
    assert report.has_admin_privileges is True


def test_rust_payload_defaults_are_safe_and_accept_php_extensions_alias() -> None:
    report = scan_report_from_rust_payload(
        {"php_extensions": ["GD", "intl"], "network_interfaces": "bad", "listening_ports": None},
        "target-x",
    )
    assert report.target_label == "target-x"
    assert report.os_id == "unknown"
    assert report.cpu_cores == 0
    assert report.php_extensions == ["gd", "intl"]
    assert report.network_interfaces == {}
    assert report.listening_ports == []
    assert report.swap_accounting_enabled is None
    assert report.existing_pterodactyl_panel is False

    with pytest.raises(TypeError):
        scan_report_from_rust_payload([], "target-x")


def test_scanner_rejects_invalid_backend_and_remote_rust() -> None:
    executor = _DummyExecutor()
    with pytest.raises(ValueError):
        SystemScanner(executor, backend="invalid")  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="local targets"):
        SystemScanner(executor, backend="rust").scan()
    assert executor.calls == 0


def test_scanner_env_opt_in_and_python_default(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = _DummyExecutor()
    monkeypatch.delenv("HOSTING_DEPLOYER_RUST_SCANNER", raising=False)
    scanner = SystemScanner(executor)
    assert scanner.backend == "python"
    report = scanner.scan()
    assert report.os_id == "testos"
    assert report.cpu_cores == 4
    assert report.architecture == "amd64"
    assert executor.calls == 1


def test_scanner_env_variable_selects_auto_or_rust(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = _DummyExecutor()
    monkeypatch.setenv("HOSTING_DEPLOYER_RUST_SCANNER", "1")
    assert SystemScanner(executor).backend == "auto"
    monkeypatch.setenv("HOSTING_DEPLOYER_RUST_SCANNER", "rust")
    assert SystemScanner(executor).backend == "rust"
    monkeypatch.setenv("HOSTING_DEPLOYER_RUST_SCANNER", "off")
    assert SystemScanner(executor).backend == "python"


def test_rust_scanner_unavailable_raises_or_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = _DummyExecutor(is_local=True)
    monkeypatch.setattr("performance.rust_bridge.get_rust_module", lambda: None)

    with pytest.raises(RuntimeError, match="not built"):
        SystemScanner(executor, backend="rust").scan()
    assert executor.calls == 0

    # auto mode warns and uses the read-only Python probe instead.
    report = SystemScanner(executor, backend="auto").scan()
    assert report.os_id == "testos"
    assert executor.calls == 1


# ---------------------------------------------------------------------------
# Packaging / CI metadata (always available)
# ---------------------------------------------------------------------------


def test_maturin_configuration_and_rust_extra_exist() -> None:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        root_data = tomllib.load(handle)
    extras = root_data["project"]["optional-dependencies"]
    assert "rust" in extras
    assert any(dep.startswith("maturin") for dep in extras["rust"])

    bindings_pyproject = REPO_ROOT / "engine" / "rust-core" / "python-bindings" / "pyproject.toml"
    with bindings_pyproject.open("rb") as handle:
        bindings_data = tomllib.load(handle)
    assert bindings_data["build-system"]["build-backend"] == "maturin"
    assert bindings_data["tool"]["maturin"]["module-name"] == "hosting_deployer_rust"

    workflow = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert workflow.is_file()
    assert "cargo audit" in workflow.read_text(encoding="utf-8")

    assert (REPO_ROOT / "scripts" / "build_rust_engine.py").is_file()
    assert (REPO_ROOT / "scripts" / "qa_rust.py").is_file()


# ---------------------------------------------------------------------------
# Benchmarks (pure-Python always; Rust path when available)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(platform.system() == "Windows", reason="Python probe script requires a POSIX shell")
def test_benchmark_python_scanner() -> None:
    result = scanner_benchmark.benchmark_python_scanner(iterations=1)
    assert result.name == "python_system_scanner"
    assert result.iterations == 1
    assert result.mean_ms >= 0.0
    assert result.total_seconds >= 0.0


def test_benchmark_cli_prints_json(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    calls: dict[str, object] = {}

    def fake_benchmarks(iterations: int, target_label: str) -> dict[str, object]:
        calls["iterations"] = iterations
        calls["target_label"] = target_label
        return {"python": {"name": "python_system_scanner"}, "rust": None, "speedup": None}

    monkeypatch.setattr(scanner_benchmark, "benchmark_scanners", fake_benchmarks)
    assert scanner_benchmark.main(["--iterations", "2", "--target", "edge"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["python"]["name"] == "python_system_scanner"
    assert calls == {"iterations": 2, "target_label": "edge"}


@pytest.mark.skipif(
    not RUST_AVAILABLE or platform.system() == "Windows",
    reason="native engine plus POSIX Python probe required",
)
def test_benchmark_scanners_compares_python_and_rust() -> None:
    result = scanner_benchmark.benchmark_scanners(iterations=1)
    assert result["python"]["name"] == "python_system_scanner"
    assert result["rust"] is not None
    assert result["rust"]["name"] == "rust_system_scanner"
    assert result["speedup"] is not None and result["speedup"] > 0
    assert result["parity_note"] == scanner_benchmark.PYTHON_RUST_PARITY_NOTE
    assert result["platform"] == platform.system()


# ---------------------------------------------------------------------------
# Native engine tests
# ---------------------------------------------------------------------------


pytestmark_native = pytest.mark.skipif(
    not RUST_AVAILABLE, reason="native Rust engine is not built"
)


@pytestmark_native
class TestNativeScanner:
    def test_rust_bridge_reports_available_module(self) -> None:
        info = rust_info()
        assert info.available is True
        assert info.version
        assert info.path
        for class_name in (
            "PyScannerRunner",
            "PyHardwareDetector",
            "PyTaskPool",
            "PyStepScheduler",
            "PyConcurrencyLimiter",
            "PyResourceMonitor",
            "PyProbeCache",
            "PyAsyncCache",
            "PyBottleneck",
        ):
            assert class_name in info.classes

    def test_scanner_populates_core_fields_cross_platform(self) -> None:
        module = get_rust_module()
        runner = module.PyScannerRunner(4, 300)
        report = runner.scan("local")
        payload = json.loads(report.to_json())

        assert payload["target_label"] == "local"
        assert payload["os_id"] not in ("", "unknown")
        assert payload["os_name"]
        assert payload["os_pretty"]
        assert payload["kernel_version"]
        assert payload["architecture"] in ("amd64", "arm64", "386", "riscv64")
        assert payload["cpu_model"]
        assert payload["cpu_cores"] >= 1
        assert payload["ram_total_mb"] > 0
        assert payload["ram_available_mb"] > 0
        assert payload["storage_total_gb"] > 0
        assert payload["storage_available_gb"] > 0
        assert payload["root_filesystem"]
        assert isinstance(payload["network_interfaces"], dict)
        assert payload["network_interfaces"]
        assert isinstance(payload["dns_servers"], list)
        assert isinstance(payload["swap_accounting_enabled"], (bool, type(None)))
        assert isinstance(payload["has_ssh_service"], bool)
        assert isinstance(payload["has_admin_privileges"], bool)
        assert report.existing_pterodactyl_panel == report.existing_pterodactyl
        assert isinstance(report.php_extensions, list)
        assert report.php_extensions == sorted(set(report.php_extensions))
        assert report.probe_timestamp

        # Converted Python model stays valid and preserves the core values.
        model = scan_report_from_rust_payload(payload, "fallback")
        assert model.os_id == payload["os_id"]
        assert model.cpu_cores == payload["cpu_cores"]
        assert model.ram_total_mb == payload["ram_total_mb"]
        assert model.storage_total_gb == pytest.approx(payload["storage_total_gb"])
        assert model.php_extensions == sorted(
            {item.lower() for item in payload["php_modules"] if item}
        )

    def test_scanner_cache_entries_stats_and_clear(self) -> None:
        module = get_rust_module()
        runner = module.PyScannerRunner(4, 300)
        assert runner.cache_entries() == 0
        first = runner.scan("local")
        entries, max_entries = runner.cache_stats()
        assert entries > 0
        assert entries == runner.cache_entries()
        assert max_entries == 1000

        second = runner.scan("local")
        assert second.cpu_cores == first.cpu_cores
        assert second.ram_total_mb == first.ram_total_mb
        runner.clear_cache()
        assert runner.cache_entries() == 0

    def test_local_system_scanner_uses_rust_backend(self) -> None:
        for backend in ("rust", "auto"):
            report = SystemScanner(LocalExecutor(), backend=backend).scan()
            assert report.target_label == "local"
            assert report.os_id not in ("", "unknown")
            assert report.cpu_cores >= 1
            assert report.ram_total_mb > 0
            assert report.storage_total_gb > 0


@pytestmark_native
class TestNativeHardware:
    def test_hardware_detector_gathers_real_data(self) -> None:
        module = get_rust_module()
        detector = module.PyHardwareDetector()
        report = detector.detect()
        data = json.loads(report.to_json())
        cpu = data["cpu"]
        memory = data["memory"]
        storage = data["storage"]
        network = data["network"]

        assert cpu["model"] and cpu["model"] != "Unknown"
        assert cpu["vendor"]
        assert cpu["cores"] >= 1
        assert cpu["threads"] >= cpu["cores"]
        assert cpu["architecture"] in ("amd64", "arm64", "386", "riscv64")
        assert cpu["frequency_mhz"] >= 0
        assert cpu["max_frequency_mhz"] >= cpu["frequency_mhz"]
        assert cpu["cache_l1_kb"] >= 0
        assert cpu["cache_l2_kb"] >= 0
        assert cpu["cache_l3_kb"] >= 0
        assert isinstance(cpu["features"], list)

        system = platform.system()
        if system == "Darwin":
            # sysctl exposes real cache sizes and feature flags on macOS.
            assert cpu["cache_l1_kb"] > 0
            assert cpu["cache_l2_kb"] > 0
        if system == "Linux" and Path("/sys/devices/system/cpu/cpu0/cache").is_dir():
            assert cpu["cache_l1_kb"] > 0
        if system == "Linux" and Path("/proc/cpuinfo").is_file():
            assert cpu["features"]
        if system == "Darwin" and platform.machine().lower() in ("x86_64", "amd64"):
            assert cpu["features"]

        # Python-visible getters mirror the serialized report.
        assert report.cpu_model == cpu["model"]
        assert report.cpu_cache_l1_kb == cpu["cache_l1_kb"]
        assert report.cpu_features == cpu["features"]

        assert memory["total_bytes"] > 0
        assert memory["available_bytes"] > 0
        assert memory["available_bytes"] <= memory["total_bytes"]
        assert report.memory_total_gb > 0

        assert storage, "at least one storage device should be detected"
        allowed_types = {"ssd", "hdd", "nvme", "emmc", "sd", "unknown"}
        assert all(device["device_type"] in allowed_types for device in storage)
        assert any(device["total_bytes"] > 0 for device in storage)
        assert any(device["available_bytes"] > 0 for device in storage)

        assert network, "at least one network interface should be detected"
        if system != "Windows":
            # Address/MTU probes currently rely on `ip`/`ifconfig` (Linux/macOS).
            assert any(
                iface["ipv4_addresses"] or iface["ipv6_addresses"] for iface in network
            ), "network addresses should be populated"
            assert any(iface["mtu"] > 0 for iface in network)

        assert isinstance(data["virtualization"]["is_virtual"], bool)
        assert isinstance(data["virtualization"]["kvm_supported"], bool)
        assert data["sensors"] is None or isinstance(data["sensors"], dict)
        assert report.sensors_available is (data["sensors"] is not None)

        caps = detector.analyze_capabilities()
        assert 0 <= caps.score <= 100
        assert isinstance(caps.docker_suitable, bool)
        assert isinstance(caps.recommended_workloads, list)
        assert isinstance(caps.warnings, list)

    def test_hardware_adapter_uses_rust_profile_and_root_storage(self) -> None:
        from performance.optimizer.hardware_adapter import HardwareAdapter

        adapter = HardwareAdapter.from_rust()
        profile = adapter.profile
        assert profile.source == "rust"
        assert profile.cpu_cores >= 1
        assert profile.cpu_threads >= profile.cpu_cores
        assert profile.cpu_model
        assert profile.memory_total_mb > 0
        assert profile.memory_available_mb > 0
        assert profile.storage_type in ("nvme", "ssd", "hdd", "unknown")
        assert profile.storage_available_gb > 0
        assert adapter.recommended_max_concurrent_steps() >= 1
        assert adapter.io_concurrency() >= 1
        assert adapter.cache_profile().max_entries_per_namespace >= 250
        assert adapter.storage_mb() > 0
        summary = adapter.summary()
        assert summary["source"] == "rust"

        detected = HardwareAdapter.detect(prefer_rust=True)
        assert detected.profile.source == "rust"

        fallback = HardwareAdapter.from_system()
        assert fallback.profile.source == "system"
        assert fallback.profile.cpu_cores >= 1


@pytestmark_native
class TestNativeConcurrency:
    def test_task_pool_spawn_shutdown_and_wrapper(self) -> None:
        module = get_rust_module()
        seen: list[str] = []
        pool = module.PyTaskPool(2, 2)
        assert pool.worker_count() == 2
        pool.spawn(lambda: seen.append("ran"), "high")
        deadline = time.time() + 3.0
        while not seen and time.time() < deadline:
            time.sleep(0.02)
        assert seen == ["ran"]
        assert pool.is_shutdown() is False
        pool.shutdown()
        assert pool.is_shutdown() is True
        pool.shutdown()  # idempotent
        with pytest.raises(RuntimeError):
            pool.spawn(lambda: None, "normal")

        from performance.concurrency.native import NativeTaskPool

        wrapper = NativeTaskPool(worker_count=1, max_concurrent=1)
        done: list[int] = []
        wrapper.submit(lambda: done.append(1))
        deadline = time.time() + 3.0
        while not done and time.time() < deadline:
            time.sleep(0.02)
        assert done == [1]
        assert wrapper.worker_count == 1
        wrapper.shutdown()
        assert wrapper.is_shutdown is True

    def test_concurrency_limiter_permits_and_quota(self) -> None:
        module = get_rust_module()
        limiter = module.PyConcurrencyLimiter(2, 80.0, 2048, 2)
        assert limiter.get_quotas() == (80.0, 2048, 51200, 2, 10000)

        first = limiter.acquire("io")
        assert first is not None
        second = limiter.try_acquire("io")
        assert second is not None
        assert limiter.try_acquire("io") is None

        second.release()
        third = limiter.try_acquire("io")
        assert third is not None
        third.release()
        first.release()

        limiter.check_quota(10.0, 128, 128, 1)
        with pytest.raises(RuntimeError):
            limiter.check_quota(90.0, 0, 0, 1)
        with pytest.raises(RuntimeError):
            limiter.check_quota(0.0, 4096, 0, 1)

    def test_probe_cache_and_async_cache_lifecycle(self, tmp_path: Path) -> None:
        module = get_rust_module()
        cache_file = str(tmp_path / "probe-cache.json")
        probe_cache = module.PyProbeCache(8, 60, 0, cache_file)
        assert probe_cache.stats() == (0, 8)
        probe_cache.insert("cpu", "cached-output", 60)
        assert probe_cache.get("cpu") == "cached-output"
        assert probe_cache.stats() == (1, 8)
        probe_cache.persist_cache()

        reloaded = module.PyProbeCache(8, 60, 0, cache_file)
        reloaded.load_cache()
        assert reloaded.get("cpu") == "cached-output"

        probe_cache.insert("expired", "stale", 0)
        assert probe_cache.get("expired") is None
        probe_cache.invalidate("cpu")
        assert probe_cache.get("cpu") is None
        probe_cache.insert("x", "y", 60)
        probe_cache.clear()
        assert probe_cache.stats()[0] == 0

        async_cache = module.PyAsyncCache(4, 60, 0, None)
        assert async_cache.is_empty() is True
        async_cache.insert("k", "v", 60)
        assert async_cache.get("k") == "v"
        assert async_cache.len() == 1
        assert async_cache.stats() == (1, 4)
        async_cache.insert("old", "v", 0)
        assert async_cache.get("old") is None
        assert async_cache.remove("k") == "v"
        assert async_cache.is_empty() is True
        async_cache.insert("a", "b", 60)
        async_cache.clear()
        assert async_cache.len() == 0

    def test_step_scheduler_runs_dag_in_order(self) -> None:
        module = get_rust_module()
        scheduler = module.PyStepScheduler(2, 4.0, 4096, 10240, 1000)
        scheduler.add_step("prepare", "Prepare", [], "normal", 1.0, 100, 10, 1)
        scheduler.add_step("install", "Install", ["prepare"], "high", 1.0, 100, 10, 1)
        scheduler.finalize()

        visited: list[str] = []

        def executor(step_id: str, step_name: str) -> str:
            visited.append(step_id)
            return f"{step_id}:{step_name}"

        first = scheduler.execute_next(executor)
        assert first == ("prepare", True, "prepare:Prepare")
        second = scheduler.execute_next(executor)
        assert second == ("install", True, "install:Install")
        assert scheduler.execute_next(executor) is None
        assert visited == ["prepare", "install"]
        assert scheduler.is_complete() is True
        assert scheduler.has_failures() is False
        total, pending, running, completed, failed = scheduler.status()
        assert (total, pending, running, completed, failed) == (2, 0, 0, 2, 0)

        with pytest.raises(RuntimeError):
            scheduler.add_step("prepare", "Duplicate", [], "normal", 0.0, 0, 0, 0)

    def test_resource_monitor_snapshots_and_bottlenecks(self) -> None:
        module = get_rust_module()
        monitor = module.PyResourceMonitor(50, 20, 80.0, 85.0)
        assert monitor.is_running() is False
        monitor.start()
        assert monitor.is_running() is True

        deadline = time.time() + 3.0
        snapshot = None
        while snapshot is None and time.time() < deadline:
            time.sleep(0.05)
            snapshot = monitor.get_latest()
        assert snapshot is not None
        assert snapshot.memory_total_mb > 0
        assert snapshot.memory_used_mb > 0
        assert 0.0 <= snapshot.cpu_percent <= 100.0
        assert snapshot.open_files >= 0
        assert len(snapshot.load_average) == 3
        assert monitor.get_history()
        assert json.loads(snapshot.to_json())["memory_total_mb"] == snapshot.memory_total_mb

        bottleneck = monitor.get_latest_bottleneck()
        assert bottleneck is not None
        assert 0 <= bottleneck.overall_score <= 100
        assert bottleneck.bottleneck_count == len(bottleneck.bottlenecks)
        for item in bottleneck.bottlenecks:
            assert item.resource
            assert item.severity in ("info", "warning", "critical")
            assert item.threshold >= 0
            assert item.description
            assert item.recommendation
        assert monitor.get_bottlenecks()
        assert json.loads(bottleneck.to_json())["overall_score"] == bottleneck.overall_score

        monitor.stop()
        assert monitor.is_running() is False
        assert monitor.get_latest() is None

        from performance.concurrency.native import NativeResourceMonitor

        wrapper = NativeResourceMonitor(sample_interval_ms=50, history_size=10)
        assert wrapper.is_running is False
        wrapper.start()
        assert wrapper.is_running is True
        deadline = time.time() + 3.0
        latest = None
        while latest is None and time.time() < deadline:
            time.sleep(0.05)
            latest = wrapper.latest()
        assert latest is not None
        assert latest.memory_total_mb > 0
        assert latest.open_files >= 0
        wrapper.stop()
        assert wrapper.is_running is False


# ---------------------------------------------------------------------------
# Python <-> Rust scanner parity
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not RUST_AVAILABLE or platform.system() == "Windows",
    reason="requires the native engine and a POSIX host probe",
)
def test_python_and_rust_scanners_agree_on_cross_platform_fields() -> None:
    python_report = SystemScanner(LocalExecutor()).scan()
    rust_report = SystemScanner(LocalExecutor(), backend="rust").scan()

    assert python_report.target_label == rust_report.target_label == "local"
    assert rust_report.kernel_version == python_report.kernel_version
    assert rust_report.architecture == python_report.architecture
    assert rust_report.dns_servers == python_report.dns_servers

    # Rust fills native inventory fields that POSIX/Linux-only probes cannot
    # populate on macOS; both reports must still satisfy the same model.
    assert rust_report.os_id not in ("", "unknown")
    assert rust_report.cpu_cores >= 1
    assert rust_report.ram_total_mb > 0
    assert rust_report.storage_total_gb > 0
    assert rust_report.network_interfaces
    assert isinstance(python_report, SystemScanReport)
    assert isinstance(rust_report, SystemScanReport)


@pytest.mark.skipif(
    not RUST_AVAILABLE or platform.system() != "Linux",
    reason="Linux field parity is validated on Linux runners",
)
def test_python_and_rust_scanners_agree_on_linux_inventory() -> None:
    python_report = SystemScanner(LocalExecutor()).scan()
    rust_report = SystemScanner(LocalExecutor(), backend="rust").scan()

    assert python_report.os_id == rust_report.os_id
    assert python_report.kernel_version == rust_report.kernel_version
    assert python_report.architecture == rust_report.architecture

    # Rounding differences between `/proc/meminfo` and sysinfo are tolerated.
    assert rust_report.ram_total_mb > 0
    assert abs(rust_report.ram_total_mb - python_report.ram_total_mb) <= max(
        128, int(python_report.ram_total_mb * 0.05)
    )
    if python_report.storage_total_gb > 0:
        assert rust_report.storage_total_gb == pytest.approx(
            python_report.storage_total_gb, rel=0.10
        )
    if python_report.php_extensions:
        assert set(rust_report.php_extensions) & set(python_report.php_extensions)
