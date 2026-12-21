#!/usr/bin/env python3
"""Build the native Rust engine and install it where the Python bridge finds it.

Usage (from anywhere):
    python scripts/build_rust_engine.py                 # release build
    python scripts/build_rust_engine.py --profile debug
    python scripts/build_rust_engine.py --maturin       # build a wheel instead

Default output: engine/rust-core/target/python/hosting_deployer_rust.abi3.so
(macOS/Linux) or hosting_deployer_rust.pyd (Windows). The Python bridge
(performance/rust_bridge.py) automatically imports from that directory.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = REPO_ROOT / "engine" / "rust-core"
BINDINGS_DIR = WORKSPACE / "python-bindings"
PACKAGE = "hosting_deployer_rust"

LIB_NAMES = {
    "darwin": f"lib{PACKAGE}.dylib",
    "linux": f"lib{PACKAGE}.so",
    "win32": f"{PACKAGE}.dll",
}
DEST_NAMES = {
    "darwin": f"{PACKAGE}.abi3.so",
    "linux": f"{PACKAGE}.abi3.so",
    "win32": f"{PACKAGE}.pyd",
}


def _run(cmd: list[str], *, cwd: Path = REPO_ROOT) -> None:
    print(f"+ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def build_native(profile: str) -> Path:
    args = ["cargo", "build", "-p", PACKAGE]
    if profile == "release":
        args.append("--release")
    _run(args, cwd=WORKSPACE)

    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", WORKSPACE / "target"))
    if not target_dir.is_absolute():
        target_dir = (REPO_ROOT / target_dir).resolve()
    profile_dir = target_dir / ("release" if profile == "release" else "debug")

    platform_key = sys.platform if sys.platform in LIB_NAMES else (
        "win32" if sys.platform.startswith("win") else "linux"
    )
    source = profile_dir / LIB_NAMES[platform_key]
    if not source.is_file():
        raise FileNotFoundError(f"Built library not found: {source}")

    destination_dir = target_dir / "python"
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / DEST_NAMES[platform_key]
    shutil.copy2(source, destination)
    print(f"Installed native engine: {destination}")
    return destination


def build_wheel(profile: str) -> None:
    maturin = shutil.which("maturin")
    if maturin is None:
        raise RuntimeError(
            "maturin is not installed. Install with `pip install maturin` "
            "(or `pip install -e '.[rust]'`) or use the default cargo build."
        )
    out_dir = WORKSPACE / "target" / "wheels"
    out_dir.mkdir(parents=True, exist_ok=True)
    args = [
        maturin,
        "build",
        "--manifest-path",
        str(BINDINGS_DIR / "Cargo.toml"),
        "--out",
        str(out_dir),
    ]
    if profile == "release":
        args.append("--release")
    _run(args, cwd=REPO_ROOT)
    print(f"Wheels written to: {out_dir}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--profile",
        choices=("release", "debug"),
        default="release",
        help="Cargo build profile (default: release)",
    )
    parser.add_argument(
        "--maturin",
        action="store_true",
        help="Build a Python wheel with maturin instead of copying the dylib",
    )
    args = parser.parse_args(argv)
    try:
        if args.maturin:
            build_wheel(args.profile)
        else:
            build_native(args.profile)
    except (subprocess.CalledProcessError, FileNotFoundError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
