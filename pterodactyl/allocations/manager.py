"""Allocations manager: port range expansion, conflict detection, and firewall status."""

from __future__ import annotations

from core.exceptions import ValidationError
from core.scanner import SystemScanReport
from core.security import InputValidator
from deployment.base import CommandExecutor
from pterodactyl.api import BasePterodactylApiClient


def expand_port_specs(specs: list[str]) -> list[int]:
    """Expand port strings (e.g. ['25565', '25566-25570']) into sorted unique port numbers."""
    ports: set[int] = set()
    for raw in specs:
        token = raw.strip()
        if "-" in token:
            parts = token.split("-", 1)
            start = InputValidator.validate_port(parts[0])
            end = InputValidator.validate_port(parts[1])
            if end < start:
                raise ValidationError(f"Invalid port range '{token}': end < start.")
            if end - start > 1000:
                raise ValidationError(f"Port range '{token}' exceeds 1000 ports per batch.")
            ports.update(range(start, end + 1))
        else:
            ports.add(InputValidator.validate_port(token))
    return sorted(ports)


class AllocationManager:
    """Validates ports, inspects firewall state, and registers Node allocations."""

    def __init__(
        self,
        executor: CommandExecutor,
        api_client: BasePterodactylApiClient,
    ) -> None:
        self.executor = executor
        self.api_client = api_client

    def detect_conflicts(
        self,
        *,
        node_id: int,
        ip: str,
        port_specs: list[str],
        scan_report: SystemScanReport | None = None,
    ) -> dict[str, list[int]]:
        """Identify OS listening-port conflicts and duplicate Panel allocations."""
        requested = expand_port_specs(port_specs)
        os_conflicts: list[int] = []
        if scan_report is not None:
            listening = set(scan_report.listening_ports)
            os_conflicts = [p for p in requested if p in listening]

        existing_allocs = self.api_client.list_allocations(node_id)
        existing_ports = {
            int(item["attributes"]["port"])
            for item in existing_allocs
            if item.get("attributes", {}).get("ip") == ip
        }
        panel_conflicts = [p for p in requested if p in existing_ports]
        return {"os_listening": os_conflicts, "panel_existing": panel_conflicts}

    def check_firewall_status(self) -> str:
        """Read-only inspection of UFW / firewalld state without altering rules."""
        ufw_res = self.executor.run(["ufw", "status"], sudo=True, read_only=True, check=False)
        if ufw_res.ok and ufw_res.stdout.strip():
            return f"ufw: {ufw_res.stdout.splitlines()[0]}"
        fw_res = self.executor.run(["firewall-cmd", "--state"], sudo=True, read_only=True, check=False)
        if fw_res.ok and fw_res.stdout.strip():
            return f"firewalld: {fw_res.stdout.strip()}"
        return "No active ufw or firewalld detected"

    def create_allocations(
        self,
        *,
        node_id: int,
        ip: str,
        port_specs: list[str],
        scan_report: SystemScanReport | None = None,
        allow_os_listening: bool = False,
    ) -> dict[str, object]:
        """Validate IP/ports and register allocations via Panel API."""
        safe_ip = InputValidator.validate_host(ip)
        conflicts = self.detect_conflicts(
            node_id=node_id,
            ip=safe_ip,
            port_specs=port_specs,
            scan_report=scan_report,
        )
        if conflicts["panel_existing"]:
            raise ValidationError(
                f"Ports already allocated in Panel for {safe_ip}: {conflicts['panel_existing']}"
            )
        if conflicts["os_listening"] and not allow_os_listening:
            raise ValidationError(
                f"Ports currently bound by OS services: {conflicts['os_listening']}",
                remediation="Choose free ports or stop conflicting services first.",
            )
        return self.api_client.create_allocations(node_id, safe_ip, port_specs)
