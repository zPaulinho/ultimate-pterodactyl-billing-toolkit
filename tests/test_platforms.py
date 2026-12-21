"""Tests for cross-platform controller detection (Linux, macOS, Windows)."""

from __future__ import annotations

from pathlib import Path

from platforms import detect_controller
from platforms.linux.detector import LinuxPlatformDetector
from platforms.macos.detector import MacOSPlatformDetector, parse_sw_vers
from platforms.windows.detector import WindowsPlatformDetector, classify_windows_edition


def test_linux_controller_detection(tmp_path: Path, monkeypatch) -> None:
    os_release = tmp_path / "os-release"
    os_release.write_text('NAME="Ubuntu"\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04 LTS"\n', encoding="utf-8")

    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    monkeypatch.setattr("shutil.which", lambda cmd: f"/usr/bin/{cmd}" if cmd in {"ssh", "docker"} else None)
    monkeypatch.setattr("platforms.linux.detector.run_local_probe", lambda args: (0, "ok", ""))
    monkeypatch.setattr("platforms.linux.detector.check_docker_compose_cli", lambda: True)

    env = LinuxPlatformDetector(os_release_path=os_release).detect()
    assert env.os_family == "linux"
    assert env.os_name == "Ubuntu"
    assert env.os_version == "24.04"
    assert env.architecture == "amd64"
    assert env.has_openssh is True
    assert env.has_docker_engine is True
    assert env.has_docker_compose is True
    assert env.can_host_production_locally is True


def test_macos_intel_and_apple_silicon_detection(monkeypatch) -> None:
    sw_out = "ProductName:\t\tmacOS\nProductVersion:\t\t15.2\nBuildVersion:\t\t24C101\n"
    assert parse_sw_vers(sw_out) == ("macOS", "15.2")

    monkeypatch.setattr("platform.machine", lambda: "arm64")
    monkeypatch.setattr("platforms.macos.detector.run_local_probe", lambda args: (0, sw_out, ""))
    monkeypatch.setattr("shutil.which", lambda cmd: f"/opt/homebrew/bin/{cmd}" if cmd in {"brew", "ssh"} else None)
    monkeypatch.setattr("platforms.macos.detector.check_docker_compose_cli", lambda: False)

    env = MacOSPlatformDetector().detect()
    assert env.os_family == "macos"
    assert env.architecture == "arm64"
    assert env.has_homebrew is True
    assert env.can_host_production_locally is False

    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    env_intel = MacOSPlatformDetector().detect()
    assert env_intel.architecture == "amd64"


def test_windows_10_11_controller_detection(monkeypatch) -> None:
    assert classify_windows_edition("10.0.22631", "11") == "Windows 11 (Build 22631)"
    assert classify_windows_edition("10.0.19045", "10") == "Windows 10 (Build 19045)"

    monkeypatch.setattr("platform.version", lambda: "10.0.22631")
    monkeypatch.setattr("platform.release", lambda: "11")
    monkeypatch.setattr("platform.machine", lambda: "AMD64")
    monkeypatch.setattr("platforms.windows.detector.check_windows_admin", lambda: True)
    monkeypatch.setattr(
        "shutil.which",
        lambda cmd: f"C:\\bin\\{cmd}.exe" if cmd in {"ssh", "pwsh", "wt", "wsl", "docker"} else None,
    )
    monkeypatch.setattr("platforms.windows.detector.run_local_probe", lambda args: (0, "WSL version: 2.0", ""))
    monkeypatch.setattr("platforms.windows.detector.check_docker_compose_cli", lambda: True)

    env = WindowsPlatformDetector().detect()
    assert env.os_family == "windows"
    assert "Windows 11" in env.os_version
    assert env.architecture == "amd64"
    assert env.is_admin is True
    assert env.has_openssh is True
    assert env.has_wsl2 is True
    assert env.has_powershell is True
    assert env.has_windows_terminal is True
    assert env.can_host_production_locally is False


def test_detect_controller_unknown_os() -> None:
    env = detect_controller("FreeBSD")
    assert env.os_family == "unknown"
    assert env.can_host_production_locally is False
