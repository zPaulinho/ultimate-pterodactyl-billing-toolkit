"""Tests for Generation 4 Module A — Node & Wings Fleet Manager.

Tests the NodeRequirementsChecker using a mock executor (read-only, no real
hosts are touched).
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from fleet import NodeInfo, NodeRequirementsChecker, NodeRequirementsResult, NodeStatus, VirtType
from core.exceptions import ValidationError


class _MockExecutor:
    """Mock executor that returns canned probe output (read-only).

    Matches commands by looking for distinctive substrings in the full command
    string, so each checker probe returns the right canned output.
    """

    def __init__(self, outputs: dict[str, str]) -> None:
        self.outputs = outputs
        self.commands: list[list[str]] = []

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        from deployment.base import CommandResult

        joined = " ".join(cmd)
        if stdin_data:
            joined += "\n" + stdin_data
        for marker, output in self.outputs.items():
            if marker in joined:
                return CommandResult(command=cmd, exit_code=0, stdout=output, stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return ""

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        raise AssertionError("Node checker must never write files")

    def file_exists(self, remote_path: str) -> bool:
        return False

    def target_label(self) -> str:
        return "node-1"


def _ubuntu_24_outputs() -> dict[str, str]:
    return {
        # OS check: command contains "cat /etc/os-release"
        "cat /etc/os-release": (
            "===OS_RELEASE===\n"
            'NAME="Ubuntu"\n'
            'VERSION_ID="24.04"\n'
            'ID=ubuntu\n'
            'PRETTY_NAME="Ubuntu 24.04 LTS"\n'
            "===KERNEL_ARCH===\n"
            "6.8.0-45-generic\n"
            "x86_64\n"
        ),
        # Arch check: command contains "uname -m"
        "uname -m": "x86_64\n",
        # Virt check: command contains "systemd-detect-virt"
        "systemd-detect-virt": "kvm\n",
        # Docker check: command contains "docker --version"
        "docker --version": "Docker version 27.3.1, build c92787c\n",
        # Memory check: command contains "cat /proc/meminfo"
        "cat /proc/meminfo": (
            "===MEMINFO===\n"
            "MemTotal:       8388608 kB\n"
            "MemAvailable:   4194304 kB\n"
        ),
        # Disk check: command contains "df -B1"
        "df -B1": (
            "===DISK===\n"
            "/dev/sda1 ext4 107374182400 53687091200 53687091200 50% /\n"
        ),
        # Swap check: command contains "cat /proc/cmdline"
        "cat /proc/cmdline": (
            "===CMDLINE===\n"
            "BOOT_IMAGE=/vmlinuz root=/dev/sda1 swapaccount=1\n"
        ),
        # Ports check: command contains "ss -tulnH"
        "ss -tulnH": "",
        # Time check: command contains "timedatectl"
        "timedatectl": "synchronized\n",
    }


def _debian_low_ram_outputs() -> dict[str, str]:
    return {
        "cat /etc/os-release": (
            "===OS_RELEASE===\n"
            'NAME="Debian GNU/Linux"\n'
            'VERSION_ID="11"\n'
            'ID=debian\n'
            'PRETTY_NAME="Debian GNU/Linux 11 (bullseye)"\n'
            "===KERNEL_ARCH===\n"
            "5.10.0-21-amd64\n"
            "x86_64\n"
        ),
        "uname -m": "x86_64\n",
        "systemd-detect-virt": "kvm\n",
        "docker --version": "Docker version 27.3.1, build c92787c\n",
        "cat /proc/meminfo": (
            "===MEMINFO===\n"
            "MemTotal:        512000 kB\n"
            "MemAvailable:    200000 kB\n"
        ),
        "df -B1": (
            "/dev/sda1 ext4 107374182400 53687091200 53687091200 50% /\n"
        ),
        "cat /proc/cmdline": "BOOT_IMAGE=/vmlinuz root=/dev/sda1\n",
        "ss -tulnH": "",
        "timedatectl": "synchronized\n",
    }


def _windows_outputs() -> dict[str, str]:
    return {
        "cat /etc/os-release": (
            "===OS_RELEASE===\n"
            'NAME="Windows"\n'
            'VERSION_ID="11"\n'
            'ID=windows\n'
            'PRETTY_NAME="Windows 11"\n'
            "===KERNEL_ARCH===\n"
            "10.0.22621\n"
            "AMD64\n"
        ),
        "uname -m": "AMD64\n",
        "systemd-detect-virt": "none\n",
        "docker --version": "Docker version 27.3.1, build c92787c\n",
        "cat /proc/meminfo": (
            "===MEMINFO===\n"
            "MemTotal:       16777216 kB\n"
            "MemAvailable:   8000000 kB\n"
        ),
        "df -B1": (
            "/dev/sda1 ext4 536870912000 400000000000 400000000000 25% /\n"
        ),
        "cat /proc/cmdline": "",
        "ss -tulnH": "",
        "timedatectl": "synchronized\n",
    }


def test_check_node_all_pass() -> None:
    exec_ = _MockExecutor(_ubuntu_24_outputs())
    checker = NodeRequirementsChecker(exec_)
    result = checker.check_node("node-1")
    assert isinstance(result, NodeRequirementsResult)
    assert result.node_id == "node-1"
    # Ubuntu 24.04, x86_64, 8GB RAM, swapaccount=1, ports free -> all pass
    assert result.all_pass is True
    assert len(result.failures) == 0


def test_check_node_low_ram_fails() -> None:
    exec_ = _MockExecutor(_debian_low_ram_outputs())
    checker = NodeRequirementsChecker(exec_)
    result = checker.check_node("node-2")
    assert result.all_pass is False
    memory_fail = [c for c in result.checks if c["name"] == "Memory"]
    assert len(memory_fail) == 1
    assert memory_fail[0]["status"] == "fail"


def test_check_node_unsupported_os_fails() -> None:
    exec_ = _MockExecutor(_windows_outputs())
    checker = NodeRequirementsChecker(exec_)
    result = checker.check_node("node-3")
    os_fail = [c for c in result.checks if c["name"] == "Operating System"]
    assert len(os_fail) == 1
    assert os_fail[0]["status"] == "fail"


def test_node_info_dataclass() -> None:
    info = NodeInfo(
        node_id="node-1",
        hostname="node1.example.com",
        ssh_host="203.0.113.10",
        ssh_port=22,
        os="Ubuntu",
        os_version="24.04",
        architecture="amd64",
        virtualization=VirtType.kvm,
        docker_available=True,
        docker_version="27.3.1",
        cpu_cores=8,
        ram_total_mb=16384,
        ram_available_mb=8192,
        disk_total_gb=500.0,
        disk_available_gb=400.0,
        swap_enabled=True,
        docker_ports=[8080, 2022],
        status=NodeStatus.online,
    )
    assert info.node_id == "node-1"
    assert info.virtualization == VirtType.kvm
    assert info.status == NodeStatus.online


def test_node_status_and_virt_enums() -> None:
    assert NodeStatus.online == "online"
    assert NodeStatus.offline == "offline"
    assert NodeStatus.maintenance == "maintenance"
    assert NodeStatus.degraded == "degraded"
    assert NodeStatus.unknown == "unknown"
    assert VirtType.kvm == "kvm"
    assert VirtType.openvz == "openvz"
    assert VirtType.unknown == "unknown"


def test_requirements_result_failures_and_warnings() -> None:
    result = NodeRequirementsResult(
        node_id="n",
        all_pass=False,
        checks=[
            {"name": "Memory", "status": "fail", "message": "low RAM"},
            {"name": "Docker", "status": "warn", "message": "not installed"},
            {"name": "OS", "status": "pass", "message": "Ubuntu 24.04"},
        ],
    )
    assert len(result.failures) == 1
    assert result.failures[0]["name"] == "Memory"
    assert len(result.warnings) == 1
    assert result.warnings[0]["name"] == "Docker"


def test_executor_never_writes() -> None:
    exec_ = _MockExecutor(_ubuntu_24_outputs())
    checker = NodeRequirementsChecker(exec_)
    checker.check_node("node-1")
    assert exec_.commands  # commands were run (read-only)


def test_node_info_is_dataclass() -> None:
    from dataclasses import is_dataclass

    assert is_dataclass(NodeInfo)
    assert is_dataclass(NodeRequirementsResult)
