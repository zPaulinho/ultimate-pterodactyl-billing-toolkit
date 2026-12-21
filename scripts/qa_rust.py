#!/usr/bin/env python3
"""Local QA pipeline for the Rust engine and Python test suite.

Runs the same Rust checks as CI, rebuilds the native extension and executes
pytest (including the native engine tests when the extension loads).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = REPO_ROOT / "engine" / "rust-core"
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_rust_engine.py"


def _run(cmd: list[str], *, cwd: Path) -> None:
    print(f"\n$ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--pytest-args",
        nargs=argparse.REMAINDER,
        default=["tests/", "-q"],
        help="Arguments passed to pytest (default: tests/ -q)",
    )
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Do not rebuild the native extension before running pytest",
    )
    args = parser.parse_args(argv)

    try:
        _run(["cargo", "fmt", "--all", "--", "--check"], cwd=WORKSPACE)
        _run(
            ["cargo", "clippy", "--workspace", "--all-targets", "--", "-D", "warnings"],
            cwd=WORKSPACE,
        )
        _run(["cargo", "test", "--workspace", "--all-targets"], cwd=WORKSPACE)
        if shutil.which("cargo-audit"):
            _run(["cargo", "audit"], cwd=WORKSPACE)
        else:
            print("\ncargo-audit is not installed; skipping dependency advisory scan.")
        if not args.skip_build:
            _run([sys.executable, str(BUILD_SCRIPT), "--profile", "release"], cwd=REPO_ROOT)
        pytest_args = args.pytest_args or ["tests/", "-q"]
        _run([sys.executable, "-m", "pytest", *pytest_args], cwd=REPO_ROOT)
    except subprocess.CalledProcessError as exc:
        print(f"\nQA failed with exit code {exc.returncode}", file=sys.stderr)
        return exc.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
