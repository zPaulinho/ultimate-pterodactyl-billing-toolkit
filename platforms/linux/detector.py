"""Linux controller environment detector."""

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


def parse_os_release(content: str) -> dict[str, str]:
    """Parse /etc/os-release key=value pairs safely."""
    parsed: dict[str, str] = {}
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        parsed[key.strip()] = value.strip().strip('"').strip("'")
    return parsed


class LinuxPlatformDetector(PlatformDetector):
    """Detects Linux controller capabilities and Docker Engine availability."""

    def __init__(self, os_release_path: Path | None = None) -> None:
        self.os_release_path = os_release_path or Path("/etc/os-release")

    def detect(self) -> ControllerEnvironment:
        info = self._read_os_release()
        os_name = info.get("NAME", "Linux")
        os_version = info.get("VERSION_ID", platform.release())
        arch = normalize_architecture(platform.machine())
        is_admin = hasattr(os, "geteuid") and os.geteuid() == 0
        has_ssh = shutil.which("ssh") is not None
        has_docker = shutil.which("docker") is not None
        has_docker_desktop = Path("/opt/docker-desktop").exists()
        has_docker_engine = has_docker and not has_docker_desktop

        if has_docker_engine:
            code, _, _ = run_local_probe(["docker", "info"])
            has_docker_engine = code == 0

        notes = [
            "Linux controller detected; both local and remote SSH deployments are available."
        ]
        if not is_admin:
            notes.append("Running as standard user; local installation requires sudo privileges.")

        return ControllerEnvironment(
            os_family="linux",
            os_name=os_name,
            os_version=os_version,
            architecture=arch,
            python_version=self.base_python_version(),
            is_admin=is_admin,
            has_openssh=has_ssh,
            has_docker_desktop=has_docker_desktop,
            has_docker_engine=has_docker_engine,
            has_docker_compose=check_docker_compose_cli(),
            can_host_production_locally=True,
            notes=notes,
        )

    def _read_os_release(self) -> dict[str, str]:
        if self.os_release_path.exists():
            return parse_os_release(self.os_release_path.read_text(encoding="utf-8", errors="ignore"))
        return {}
