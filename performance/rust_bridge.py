"""Optional bridge to the native Rust performance engine.

The Python package is fully usable without the native module; callers can
check :data:`RUST_AVAILABLE` or call :func:`get_rust_module` and fall back to
the pure-Python implementations when it is ``None``.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_NATIVE_SEARCH_PATHS = (
    _REPO_ROOT / "engine" / "rust-core" / "target" / "python",
    _REPO_ROOT / "engine" / "rust-core" / "target" / "release",
    _REPO_ROOT / "engine" / "rust-core" / "target" / "debug",
)

_module: Any | None = None
_load_attempted = False


@dataclass(frozen=True)
class RustInfo:
    """Summary of the native extension availability."""

    available: bool
    version: str | None
    path: str | None
    classes: tuple[str, ...]


def _candidate_paths() -> list[Path]:
    paths: list[Path] = []
    for base in _NATIVE_SEARCH_PATHS:
        if not base.is_dir():
            continue
        for pattern in ("hosting_deployer_rust*.so", "hosting_deployer_rust*.dylib", "hosting_deployer_rust*.pyd"):
            paths.extend(sorted(base.glob(pattern)))
    return paths


def get_rust_module() -> Any | None:
    """Import and cache the native ``hosting_deployer_rust`` module if present."""
    global _module, _load_attempted
    if _load_attempted:
        return _module
    _load_attempted = True

    # 1. Try the normal import path (e.g. installed wheel / PYTHONPATH).
    try:
        import hosting_deployer_rust  # type: ignore

        _module = hosting_deployer_rust
        return _module
    except Exception:
        pass

    # 2. Try vendored cargo target directories.
    for candidate in _candidate_paths():
        # Extension modules must be named with a module-importable suffix.
        directory = candidate.parent
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
        try:
            import hosting_deployer_rust  # type: ignore

            _module = hosting_deployer_rust
            logger.debug("Loaded native extension from %s", candidate)
            return _module
        except Exception as exc:  # pragma: no cover - depends on local build
            logger.debug("Could not import native extension %s: %s", candidate, exc)
    return None


def rust_info() -> RustInfo:
    module = get_rust_module()
    if module is None:
        return RustInfo(False, None, None, ())
    classes = tuple(name for name in dir(module) if name.startswith("Py"))
    return RustInfo(
        available=True,
        version=getattr(module, "__version__", None),
        path=getattr(module, "__file__", None),
        classes=classes,
    )


RUST_AVAILABLE: bool = get_rust_module() is not None
