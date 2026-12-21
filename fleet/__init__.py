"""Fleet Manager — Generation 4, Module A: Node & Wings management.

Read-only checks and guided install/update for Pterodactyl Wings nodes.
All mutating operations require explicit approval and provide rollback.

Classification: requires custom development (Pterodactyl Wings install is
documented by Pterodactyl; the Deployer orchestration is new).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import InputValidator


class NodeStatus(StrEnum):
    online = "online"
    offline = "offline"
    degraded = "degraded"
    unknown = "unknown"
    maintenance = "maintenance"


class VirtType(StrEnum):
    none = "none"
    kvm = "kvm"
    vmware = "vmware"
    xen = "xen"
    microsoft = "microsoft"
    amazon = "amazon"
    qemu = "qemu"
    openvz = "openvz"
    virtuozzo = "virtuozzo"
    lxc = "lxc"
    unknown = "unknown"


@dataclass
class NodeRequirements:
    """Result of a node requirements check (read-only, advisory)."""

    checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    all_pass: bool = True

    @property
    def failures(self) -> list[str]:
        return [name for name, c in self.checks.items() if c.get("status") == "fail"]

    @property
    def warnings(self) -> list[str]:
        return [name for name, c in self.checks.items() if c.get("status") == "warn"]


@dataclass
class NodeInfo:
    """Discovered information about a Wings node."""

    node_id: str
    hostname: str
    ssh_host: str
    ssh_port: int = 22
    os: str = ""
    os_version: str = ""
    architecture: str = ""
    virtualization: VirtType = VirtType.unknown
    docker_available: bool = False
    docker_version: str | None = None
    docker_version_raw: str | None = None
    cpu_cores: int = 0
    ram_total_mb: int = 0
    ram_available_mb: int = 0
    disk_total_gb: float = 0.0
    disk_available_gb: float = 0.0
    swap_enabled: bool = False
    docker_ports: list[int] = field(default_factory=list)
    status: NodeStatus = NodeStatus.unknown
    last_heartbeat: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class NodeRequirementsResult:
    """Result of checking a node against Wings requirements."""

    node_id: str
    all_pass: bool
    checks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def failures(self) -> list[dict[str, Any]]:
        return [c for c in self.checks if c.get("status") == "fail"]

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return [c for c in self.checks if c.get("status") == "warn"]


class NodeRequirementsChecker:
    """Read-only node requirements checker for Wings deployment.

    Reuses the Generation 2 system scanner (sysinfo + direct probes) where
    available, and supplements with Wings-specific checks (Docker, ports,
    swap accounting, virtualization).
    """

    def __init__(self, executor: Any) -> None:
        self.executor = executor

    def check_node(self, node_id: str = "localhost") -> NodeRequirementsResult:
        """Run a read-only requirements check against a node.

        Does not modify anything on the target.
        """
        checks: list[dict[str, Any]] = []

        # OS check
        os_ok = self._check_os(node_id)
        checks.append(os_ok)

        # Architecture check
        arch_ok = self._check_architecture()
        checks.append(arch_ok)

        # Virtualization check (KVM or bare metal required)
        virt_ok = self._check_virtualization()
        checks.append(virt_ok)

        # Docker check
        docker_ok = self._check_docker()
        checks.append(docker_ok)

        # Memory check
        mem_ok = self._check_memory()
        checks.append(mem_ok)

        # Disk check
        disk_ok = self._check_disk()
        checks.append(disk_ok)

        # Swap accounting check (kernel >= 6.1 or swapaccount=1)
        swap_ok = self._check_swap_accounting()
        checks.append(swap_ok)

        # Ports check (8080 API, 2022 SFTP not already bound)
        ports_ok = self._check_ports()
        checks.append(ports_ok)

        # Time sync check
        time_ok = self._check_time_sync()
        checks.append(time_ok)

        all_pass = all(c.get("status") != "fail" for c in checks)

        return NodeRequirementsResult(
            node_id=node_id,
            all_pass=all_pass,
            checks=checks,
        )

    # ------------------------------------------------------------------
    # Individual check helpers (read-only)
    # ------------------------------------------------------------------

    def _check_os(self, node_id: str) -> dict[str, Any]:
        # Reuse scanner data when available; otherwise best-effort probe.
        try:
            from core.scanner import parse_probe_output

            res = self.executor.run(
                ["sh", "-s"],
                stdin_data=(
                    "echo '===OS_RELEASE==='; cat /etc/os-release 2>/dev/null || true;"
                    "echo '===KERNEL_ARCH==='; uname -r; uname -m"
                ),
                read_only=True,
                timeout=10,
            )
            report = parse_probe_output(res.stdout, node_id)
            os_id = report.os_id
            os_ver = report.os_version
            supported = os_id in ("ubuntu", "debian") and os_ver.split(".")[0] in (
                "22",
                "24",
                "11",
                "12",
                "13",
            )
            return {
                "name": "Operating System",
                "status": "pass" if supported else "fail",
                "message": f"{report.os_pretty} ({report.os_version})",
                "remediation": (
                    "Use Ubuntu 22.04/24.04 or Debian 11/12/13 for Wings."
                    if not supported
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Operating System",
                "status": "warn",
                "message": f"Could not determine OS: {exc}",
                "remediation=" if False else "remediation": "Verify OS manually.",
            }

    def _check_architecture(self) -> dict[str, Any]:
        try:
            from core.scanner import parse_probe_output

            res = self.executor.run(
                ["sh", "-c", "uname -m"],
                read_only=True,
                timeout=10,
            )
            arch = res.stdout.strip().lower()
            supported = arch in ("x86_64", "amd64", "aarch64", "arm64")
            return {
                "name": "Architecture",
                "status": "pass" if supported else "fail",
                "message": f"Architecture: {arch}",
                "remediation": (
                    "Wings requires x86_64/amd64 or aarch64/arm64."
                    if not supported
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Architecture",
                "status": "warn",
                "message": f"Could not determine architecture: {exc}",
                "remediation": "Verify architecture manually.",
            }

    def _check_virtualization(self) -> dict[str, Any]:
        try:
            from core.scanner import parse_probe_output

            res = self.executor.run(
                ["sh", "-c", "systemd-detect-virt 2>/dev/null || echo unknown"],
                read_only=True,
                timeout=10,
            )
            virt = res.stdout.strip().lower()
            unsupported = {"openvz", "virtuozzo", "lxc"}
            supported = virt not in unsupported
            return {
                "name": "Virtualization",
                "status": "pass" if supported else "fail",
                "message": f"Virtualization: {virt}",
                "remediation": (
                    "Wings requires KVM or bare metal; OpenVZ/Virtuozzo/LXC "
                    "commonly fail without nested virtualization features."
                    if not supported
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Virtualization",
                "status": "warn",
                "message": f"Could not detect virtualization: {exc}",
                "remediation": "Verify virtualization manually.",
            }

    def _check_docker(self) -> dict[str, Any]:
        try:
            res = self.executor.run(
                ["sh", "-c", "docker --version 2>/dev/null || echo DOCKER:NONE"],
                read_only=True,
                timeout=10,
            )
            output = res.stdout.strip()
            available = "DOCKER:NONE" not in output
            version = output.replace("Docker version ", "").strip() if available else None
            return {
                "name": "Docker",
                "status": "pass" if available else "warn",
                "message": (
                    f"Docker {version} available" if available else "Docker not installed"
                ),
                "remediation": (
                    "Install Docker Engine and Compose v2 before deploying Wings."
                    if not available
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Docker",
                "status": "warn",
                "message": f"Could not check Docker: {exc}",
                "remediation": "Verify Docker manually.",
            }

    def _check_memory(self) -> dict[str, Any]:
        try:
            from core.scanner import parse_probe_output

            res = self.executor.run(
                ["sh", "-s"],
                stdin_data="echo '===MEMINFO==='; cat /proc/meminfo 2>/dev/null || true",
                read_only=True,
                timeout=10,
            )
            report = parse_probe_output(res.stdout, "node")
            total_mb = report.ram_total_mb
            ok = total_mb >= 1024
            return {
                "name": "Memory",
                "status": "pass" if ok else "fail",
                "message": f"{total_mb} MB RAM total",
                "remediation": (
                    "Wings requires at least 1024 MB RAM."
                    if not ok
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Memory",
                "status": "warn",
                "message": f"Could not read memory: {exc}",
                "remediation": "Verify memory manually.",
            }

    def _check_disk(self) -> dict[str, Any]:
        try:
            from core.scanner import parse_probe_output

            res = self.executor.run(
                ["sh", "-c", "df -B1 -T / 2>/dev/null | tail -n1"],
                read_only=True,
                timeout=10,
            )
            report = parse_probe_output(res.stdout, "node")
            avail_gb = report.storage_available_gb
            ok = avail_gb >= 10
            return {
                "name": "Storage",
                "status": "pass" if ok else "fail",
                "message": f"{avail_gb:.1f} GB available",
                "remediation": (
                    "Wings requires at least 10 GB free disk space."
                    if not ok
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Storage",
                "status": "warn",
                "message": f"Could not check disk: {exc}",
                "remediation": "Verify disk space manually.",
            }

    def _check_swap_accounting(self) -> dict[str, Any]:
        try:
            from core.scanner import parse_probe_output

            res = self.executor.run(
                ["sh", "-s"],
                stdin_data="echo '===CMDLINE==='; cat /proc/cmdline 2>/dev/null || true",
                read_only=True,
                timeout=10,
            )
            report = parse_probe_output(res.stdout, "node")
            swap = report.swap_accounting_enabled
            if swap is None:
                status = "warn"
                message = "Swap accounting status unknown"
                remediation = "Verify swapaccount=1 in kernel cmdline (kernel >= 6.1 enables by default)."
            else:
                status = "pass" if swap else "warn"
                message = f"Swap accounting: {'enabled' if swap else 'disabled'}"
                remediation = (
                    "Add swapaccount=1 to kernel cmdline for Wings memory accounting."
                    if not swap
                    else None
                )
            return {
                "name": "Swap Accounting",
                "status": status,
                "message": message,
                "remediation": remediation,
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Swap Accounting",
                "status": "warn",
                "message": f"Could not check swap accounting: {exc}",
                "remediation": "Verify swap accounting manually.",
            }

    def _check_ports(self) -> dict[str, Any]:
        try:
            from core.scanner import parse_probe_output

            res = self.executor.run(
                ["sh", "-s"],
                stdin_data="echo '===PORTS==='; ss -tulnH 2>/dev/null | awk '{print $5}' || true",
                read_only=True,
                timeout=10,
            )
            report = parse_probe_output(res.stdout, "node")
            ports = report.listening_ports
            conflicts = [p for p in (8080, 2022) if p in ports]
            ok = len(conflicts) == 0
            return {
                "name": "Ports",
                "status": "pass" if ok else "warn",
                "message": (
                    f"Ports 8080/2022 free"
                    if ok
                    else f"Ports already in use: {conflicts}"
                ),
                "remediation": (
                    "Free ports 8080 (Wings API) and 2022 (SFTP) before installing Wings."
                    if not ok
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Ports",
                "status": "warn",
                "message": f"Could not check ports: {exc}",
                "remediation": "Verify ports manually.",
            }

    def _check_time_sync(self) -> dict[str, Any]:
        try:
            res = self.executor.run(
                ["sh", "-c", "timedatectl 2>/dev/null | grep -q synchronized && echo synced || echo unsynced"],
                read_only=True,
                timeout=10,
            )
            output = res.stdout.strip()
            synced = "synced" in output
            return {
                "name": "Time Sync",
                "status": "pass" if synced else "warn",
                "message": f"Time synchronization: {'synchronized' if synced else 'not synchronized'}",
                "remediation": (
                    "Enable NTP/time sync for accurate node timestamps."
                    if not synced
                    else None
                ),
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "name": "Time Sync",
                "status": "warn",
                "message": f"Could not check time sync: {exc}",
                "remediation": "Verify time sync manually.",
            }


__all__ = [
    "NodeStatus",
    "VirtType",
    "NodeRequirements",
    "NodeInfo",
    "NodeRequirementsResult",
    "NodeRequirementsChecker",
]
