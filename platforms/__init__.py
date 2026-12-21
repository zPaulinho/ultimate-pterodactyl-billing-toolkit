"""Cross-platform controller detection entry point."""

from __future__ import annotations

import platform

from platforms.base import ControllerEnvironment, normalize_architecture
from platforms.linux.detector import LinuxPlatformDetector
from platforms.macos.detector import MacOSPlatformDetector
from platforms.windows.detector import WindowsPlatformDetector


def detect_controller(system_name: str | None = None) -> ControllerEnvironment:
    """Detect the local controller OS and available tooling."""
    target_system = (system_name or platform.system()).strip().lower()
    detectors = {
        "linux": LinuxPlatformDetector,
        "darwin": MacOSPlatformDetector,
        "macos": MacOSPlatformDetector,
        "windows": WindowsPlatformDetector,
    }
    detector_cls = detectors.get(target_system)
    if detector_cls is None:
        return ControllerEnvironment(
            os_family="unknown",
            os_name=platform.system() or "Unknown",
            os_version=platform.release(),
            architecture=normalize_architecture(platform.machine()),
            python_version=platform.python_version(),
            can_host_production_locally=False,
            notes=["Unsupported controller OS; remote SSH deployment only."],
        )
    return detector_cls().detect()
