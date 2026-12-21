"""Base models and utilities for cross-platform controller detection."""

from __future__ import annotations

import platform
import shutil
import subprocess
from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel, Field


class ControllerEnvironment(BaseModel):
    """Describes the machine executing HostingDeployer (the controller)."""

    os_family: Literal["linux", "macos", "windows", "unknown"]
    os_name: str
    os_version: str
    architecture: str
    python_version: str
    is_admin: bool = False
    has_openssh: bool = False
    has_docker_desktop: bool = False
    has_docker_engine: bool = False
    has_docker_compose: bool = False
    has_homebrew: bool = False
    has_wsl2: bool = False
    has_powershell: bool = False
    has_windows_terminal: bool = False
    can_host_production_locally: bool = False
    notes: list[str] = Field(default_factory=list)


def normalize_architecture(machine: str) -> str:
    """Normalize platform.machine() values into consistent architecture names."""
    value = machine.strip().lower()
    mapping = {
        "x86_64": "amd64",
        "amd64": "amd64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }
    return mapping.get(value, value or "unknown")


def run_local_probe(args: list[str], timeout: int = 5) -> tuple[int, str, str]:
    """Run a non-mutating local probe command without shell interpolation."""
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        return completed.returncode, completed.stdout.strip(), completed.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", str(exc)


def check_docker_compose_cli() -> bool:
    """Check whether Docker Compose v2 plugin (`docker compose`) is available."""
    if not shutil.which("docker"):
        return False
    code, _, _ = run_local_probe(["docker", "compose", "version"])
    return code == 0


class PlatformDetector(ABC):
    """Interface for controller platform detectors."""

    @abstractmethod
    def detect(self) -> ControllerEnvironment:
        """Inspect the local controller environment without modifying anything."""

    @staticmethod
    def base_python_version() -> str:
        return platform.python_version()
