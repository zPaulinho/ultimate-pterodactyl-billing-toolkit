"""macOS controller environment detector (Intel & Apple Silicon)."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path

from platforms.base import (
    ControllerEnvironment,
    PlatformDetector,
    check_docker_compose_cli,
    normalize_architecture,
    run_local_probe,
)


def parse_sw_vers(output: str) -> tuple[str, str]:
    """Parse `sw_vers` output into (product_name, product_version)."""
    name = "macOS"
    version = ""
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        k = key.strip().lower()
        v = value.strip()
        if k == "productname":
            name = v
        elif k == "productversion":
            version = v
    return name, version


class MacOSPlatformDetector(PlatformDetector):
    """Detects macOS controller capabilities (Intel & Apple Silicon)."""

    def detect(self) -> ControllerEnvironment:
        code, stdout, _ = run_local_probe(["sw_vers"])
        os_name, os_version = parse_sw_vers(stdout) if code == 0 else ("macOS", platform.mac_ver()[0])
        arch = normalize_architecture(platform.machine())
        is_admin = hasattr(os, "geteuid") and os.geteuid() == 0
        has_homebrew = shutil.which("brew") is not None
        has_ssh = shutil.which("ssh") is not None
        has_docker_desktop = Path("/Applications/Docker.app").exists()

        notes = [
            "macOS controller detected; native Pterodactyl/Wings/Paymenter production hosting is unsupported on macOS.",
            "Use Remote Linux Server via SSH for production deployments. Docker Desktop is for local dev/testing only.",
        ]
        if arch == "arm64":
            notes.append("Apple Silicon (arm64) detected; Docker Desktop uses Hypervisor.framework Linux VM.")

        return ControllerEnvironment(
            os_family="macos",
            os_name=os_name,
            os_version=os_version or platform.mac_ver()[0],
            architecture=arch,
            python_version=self.base_python_version(),
            is_admin=is_admin,
            has_openssh=has_ssh,
            has_docker_desktop=has_docker_desktop,
            has_docker_engine=False,
            has_docker_compose=check_docker_compose_cli(),
            has_homebrew=has_homebrew,
            can_host_production_locally=False,
            notes=notes,
        )
