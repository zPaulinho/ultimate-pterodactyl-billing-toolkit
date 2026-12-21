"""Compare Python and Rust system scanner implementations.

The Rust scanner gathers core inventory (OS, kernel/arch, CPU, memory, disk,
network) natively on every platform via sysinfo/direct probes, while
command-derived optional fields (installed package versions, systemd services)
depend on which tools exist on the host. The Python scanner is the read-only
POSIX shell probe, which is designed for Linux targets, so field-by-field
parity is only expected for Linux hosts and the stable cross-platform fields.
"""

from __future__ import annotations

import argparse
import json
import platform
from typing import Any

from deployment.local import LocalExecutor
from performance.benchmarks.runner import BenchmarkResult, BenchmarkRunner
from performance.rust_bridge import get_rust_module

PYTHON_RUST_PARITY_NOTE = (
    "Core scanner fields are gathered natively on every platform; "
    "Linux-only probes (/etc/os-release, /proc, ip, systemd) and installed "
    "package versions depend on host tools. The Rust scanner only inspects "
    "the local host."
)


def benchmark_python_scanner(iterations: int = 1) -> BenchmarkResult:
    from core.scanner import SystemScanner

    scanner = SystemScanner(LocalExecutor())
    runner = BenchmarkRunner()
    return runner.benchmark("python_system_scanner", scanner.scan, iterations=iterations)


def benchmark_rust_scanner(iterations: int = 1, target_label: str = "local") -> BenchmarkResult | None:
    module = get_rust_module()
    if module is None:
        return None
    runner_obj = module.PyScannerRunner(4, 300)
    runner = BenchmarkRunner()
    return runner.benchmark(
        "rust_system_scanner",
        lambda: runner_obj.scan(target_label),
        iterations=iterations,
        metadata={"platform": platform.system(), "target_label": target_label},
    )


def benchmark_scanners(iterations: int = 1, target_label: str = "local") -> dict[str, Any]:
    """Run both scanners and report timings plus speedup if Rust is available."""
    python_result = benchmark_python_scanner(iterations)
    rust_result = benchmark_rust_scanner(iterations, target_label)
    speedup = None
    if rust_result is not None and rust_result.mean_ms > 0:
        speedup = python_result.mean_ms / rust_result.mean_ms
    return {
        "python": python_result.to_dict(),
        "rust": rust_result.to_dict() if rust_result is not None else None,
        "speedup": speedup,
        "parity_note": PYTHON_RUST_PARITY_NOTE,
        "platform": platform.system(),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: print a JSON benchmark report for Python vs Rust scanners."""
    parser = argparse.ArgumentParser(description="Benchmark Python vs Rust system scanners")
    parser.add_argument("--iterations", type=int, default=1, help="Measured iterations per scanner")
    parser.add_argument("--target", default="local", help="Target label used for the scans")
    args = parser.parse_args(argv)

    result = benchmark_scanners(iterations=max(1, args.iterations), target_label=args.target)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover - manual benchmark entry point
    raise SystemExit(main())
