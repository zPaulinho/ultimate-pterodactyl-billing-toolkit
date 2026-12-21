"""Windows controller environment detector (Windows 10/11)."""

from __future__ import annotations

import ctypes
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


def classify_windows_edition(version: str, release: str) -> str:
    """Identify Windows 10 vs Windows 11 using NT build number (>= 22000 -> Windows 11)."""
    parts = version.split(".")
    if len(parts) >= 3:
        try:
            build = int(parts[2])
            if build >= 22000:
                return f"Windows 11 (Build {build})"
            return f"Windows {release or '10'} (Build {build})"
        except ValueError:
            pass
    return f"Windows {release}".strip()


def check_windows_admin() -> bool:
    """Check Windows administrator privileges safely without failing on non-Windows."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:
        return False


class WindowsPlatformDetector(PlatformDetector):
    """Detects Windows 10/11 controller capabilities, WSL2, OpenSSH, and Docker Desktop."""

    def detect(self) -> ControllerEnvironment:
        raw_version = platform.version()
        os_label = classify_windows_edition(raw_version, platform.release())
        arch = normalize_architecture(platform.machine())
        has_ssh = (
            shutil.which("ssh") is not None
            or Path(r"C:\Windows\System32\OpenSSH\ssh.exe").exists()
        )
        has_powershell = (
            shutil.which("pwsh") is not None or shutil.which("powershell") is not None
        )
        has_wt = shutil.which("wt") is not None
        has_wsl2 = self._detect_wsl2()
        has_docker_desktop = (
            shutil.which("docker") is not None
            or Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            .joinpath("Docker", "Docker", "Docker Desktop.exe")
            .exists()
        )

        notes = [
            "Windows controller detected; native Pterodactyl/Wings/Paymenter production hosting is unsupported on Windows.",
            "Use Remote Linux Server via SSH for production deployments.",
        ]
        if has_wsl2:
            notes.append("WSL2 detected (optional dev/testing environment only; not a production substitute).")
        if not has_ssh:
            notes.append("OpenSSH Client binary not found in PATH; built-in Paramiko SSH transport remains available.")

        return ControllerEnvironment(
            os_family="windows",
            os_name="Windows",
            os_version=os_label,
            architecture=arch,
            python_version=self.base_python_version(),
            is_admin=check_windows_admin(),
            has_openssh=has_ssh,
            has_docker_desktop=has_docker_desktop,
            has_docker_engine=False,
            has_docker_compose=check_docker_compose_cli(),
            has_wsl2=has_wsl2,
            has_powershell=has_powershell,
            has_windows_terminal=has_wt,
            can_host_production_locally=False,
            notes=notes,
        )

    @staticmethod
    def _detect_wsl2() -> bool:
        if shutil.which("wsl") is None:
            return False
        code, stdout, _ = run_local_probe(["wsl", "--status"])
        if code == 0:
            return True
        code_list, list_out, _ = run_local_probe(["wsl", "-l", "-q"])
        return code_list == 0 and bool(list_out.strip())
