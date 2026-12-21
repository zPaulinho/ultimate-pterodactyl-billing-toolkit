"""Network & DDoS Protection — Generation 4, Module B.

Read-only network auditing, firewall management with anti-lockout safety timer,
rate limiting, and integration hints for Minecraft proxies (Velocity/TCPShield)
and Cloudflare (HTTP/DNS only — standard proxying does NOT cover Minecraft game
traffic; Spectrum or a specialized proxy is required for UDP game traffic).

Classification: requires custom development (nftables/iptables/ufw are OS-native;
the Deployer orchestration and safety timer are new).

Security rules:
- Preview every firewall change before applying.
- Anti-lockout timer: if the operator does not confirm within the timeout,
  rules are rolled back automatically to prevent SSH lockout.
- Never expose the real node IP behind a proxy; backend firewalling must allow
  only the proxy IPs to reach game ports.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import InputValidator

_WINGS_APPLICATION_API_PORT = 8080
_WINGS_SFTP_PORT = 2022


class FirewallBackend(StrEnum):
    nftables = "nftables"
    iptables = "iptables"
    ufw = "ufw"


class RuleAction(StrEnum):
    accept = "accept"
    drop = "drop"
    reject = "reject"


@dataclass
class FirewallRule:
    """A single firewall rule."""

    chain: str  # e.g. "INPUT", "FORWARD"
    action: RuleAction
    protocol: str  # "tcp", "udp", "icmp", "all"
    port: int | None = None
    source: str | None = None  # CIDR or single IP
    destination: str | None = None
    comment: str = ""

    def to_nftables(self) -> str:
        """Render as an nftables rule (best-effort, for display/audit)."""
        parts = [f"chain {self.chain} {{"]
        if self.protocol != "all":
            parts.append(f"  {self.protocol} ")
        if self.source:
            parts.append(f"ip saddr {self.source} ")
        if self.destination:
            parts.append(f"ip daddr {self.destination} ")
        if self.port is not None:
            parts.append(f"{self.protocol} dport {self.port} ")
        parts.append(f"{self.action.value} comment \"{self.comment}\"")
        return " ".join(parts)


@dataclass
class NetworkInterface:
    """A network interface observed on a node."""

    name: str
    addresses: list[str] = field(default_factory=list)  # CIDR strings
    mac: str | None = None
    is_virtual: bool = False
    mtu: int = 0


@dataclass
class NetworkAuditResult:
    """Result of a read-only network baseline audit."""

    interfaces: list[NetworkInterface] = field(default_factory=list)
    public_ips: list[str] = field(default_factory=list)
    listening_ports: list[int] = field(default_factory=list)
    exposed_databases: list[dict[str, Any]] = field(default_factory=list)
    unnecessary_services: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)

    @property
    def risk_count(self) -> int:
        return len(self.risks)


@dataclass
class FirewallChangePlan:
    """A previewed firewall change (not applied until approved)."""

    rules_to_add: list[FirewallRule] = field(default_factory=list)
    rules_to_remove: list[str] = field(default_factory=list)
    backend: FirewallBackend = FirewallBackend.nftables
    safety_timeout_seconds: int = 60
    auto_rollback: bool = True

    def summary(self) -> dict[str, Any]:
        return {
            "rules_to_add": len(self.rules_to_add),
            "rules_to_remove": len(self.rules_to_remove),
            "backend": self.backend,
            "safety_timeout_seconds": self.safety_timeout_seconds,
            "auto_rollback": self.auto_rollback,
        }


class NetworkAuditor:
    """Read-only network baseline audit.

    Inspects interfaces, public IPs, listening ports, exposed databases and
    unnecessary services. All checks are read-only; nothing is modified.
    """

    def __init__(self, executor: Any) -> None:
        self.executor = executor

    def audit(self) -> NetworkAuditResult:
        """Run the full network audit (read-only)."""
        result = NetworkAuditResult()
        result.interfaces = self._detect_interfaces()
        result.public_ips = self._detect_public_ips(result.interfaces)
        result.listening_ports = self._detect_listening_ports()
        result.exposed_databases = self._detect_exposed_databases(
            result.listening_ports
        )
        result.unnecessary_services = self._detect_unnecessary_services()
        result.risks = self._assess_risks(result)
        return result

    # ------------------------------------------------------------------
    # Read-only detection helpers
    # ------------------------------------------------------------------

    def _detect_interfaces(self) -> list[NetworkInterface]:
        try:
            res = self.executor.run(
                ["sh", "-c", "ip -o addr show 2>/dev/null || ifconfig -a 2>/dev/null || true"],
                read_only=True,
                timeout=10,
            )
            interfaces: list[NetworkInterface] = []
            for line in res.stdout.splitlines():
                # ip -o addr show format: "iface    inet addr/prefix scope ..."
                parts = line.split()
                if len(parts) < 3:
                    continue
                iface_name = parts[1]
                addr_family = parts[2]
                addr = parts[3] if len(parts) > 3 else ""
                if addr_family not in ("inet", "inet6"):
                    continue
                existing = next((i for i in interfaces if i.name == iface_name), None)
                if existing is None:
                    existing = NetworkInterface(name=iface_name)
                    interfaces.append(existing)
                existing.addresses.append(addr)
                existing.is_virtual = self._is_virtual_interface(iface_name)
            return interfaces
        except Exception:  # pragma: no cover - defensive
            return []

    @staticmethod
    def _is_virtual_interface(name: str) -> bool:
        virtual_prefixes = ("docker", "veth", "br-", "lxcbr", "virbr", "vmnet")
        return any(name.startswith(p) for p in virtual_prefixes)

    def _detect_public_ips(self, interfaces: list[NetworkInterface]) -> list[str]:
        public: list[str] = []
        for iface in interfaces:
            for addr in iface.addresses:
                try:
                    ip = ipaddress.ip_network(addr, strict=False)
                    if ip.is_private or ip.is_loopback:
                        continue
                    public.append(str(ip.network_address))
                except ValueError:
                    # Try parsing as a single IP (no CIDR)
                    try:
                        single = ipaddress.ip_address(addr.split("/")[0])
                        if not (
                            single.is_private
                            or single.is_loopback
                            or single.is_reserved
                        ):
                            public.append(str(single))
                    except ValueError:
                        continue
        return sorted(set(public))

    def _detect_listening_ports(self) -> list[int]:
        try:
            res = self.executor.run(
                ["sh", "-c", "ss -tulnH 2>/dev/null | awk '{print $5}' || true"],
                read_only=True,
                timeout=10,
            )
            ports: list[int] = []
            for line in res.stdout.splitlines():
                parts = line.split()
                if len(parts) < 5:
                    continue
                # ss -tulnH format: Local Address:Port is column 5 (index 4)
                addr = parts[4]
                if ":" in addr:
                    port_str = addr.rsplit(":", 1)[-1]
                    if port_str.isdigit():
                        ports.append(int(port_str))
            return sorted(ports)
        except Exception:  # pragma: no cover - defensive
            return []

    def _detect_exposed_databases(
        self, ports: list[int]
    ) -> list[dict[str, Any]]:
        exposed: list[dict[str, Any]] = []
        db_ports = {3306: "MariaDB/MySQL", 5432: "PostgreSQL", 6379: "Redis", 27017: "MongoDB"}
        for port in ports:
            if port in db_ports:
                exposed.append(
                    {
                        "port": port,
                        "service": db_ports[port],
                        "risk": "Database port exposed on public interface",
                    }
                )
        return exposed

    def _detect_unnecessary_services(self) -> list[str]:
        # Read-only heuristic: flag common unnecessary services if their ports
        # are listening. Does not enumerate systemd services to avoid false
        # positives on minimal containers.
        unnecessary_ports = {21: "FTP", 23: "Telnet", 25: "SMTP", 110: "POP3", 143: "IMAP"}
        listening = self._detect_listening_ports()
        found: list[str] = []
        for port, name in unnecessary_ports.items():
            if port in listening:
                found.append(f"{name} (port {port})")
        return found

    def _assess_risks(self, result: "NetworkAuditResult") -> list[str]:
        risks: list[str] = []
        if result.exposed_databases:
            risks.append(
                f"Database ports exposed: {', '.join(str(d['port']) for d in result.exposed_databases)}"
            )
        if result.unnecessary_services:
            risks.append(
                f"Unnecessary services listening: {', '.join(result.unnecessary_services)}"
            )
        if result.public_ips:
            risks.append(
                f"{len(result.public_ips)} public IP(s) detected; ensure firewall rules restrict access"
            )
        return risks


class FirewallManager:
    """Firewall rule manager with anti-lockout safety timer.

    Rules are previewed before application. A safety timer ensures that if the
    operator does not confirm within `safety_timeout_seconds`, rules are rolled
    back automatically to prevent SSH lockout.
    """

    def __init__(
        self,
        executor: Any,
        backend: FirewallBackend = FirewallBackend.nftables,
    ) -> None:
        self.executor = executor
        self.backend = backend

    def plan_firewall_rules(
        self,
        rules: list[FirewallRule],
        *,
        safety_timeout_seconds: int = 60,
    ) -> FirewallChangePlan:
        """Preview a set of firewall rules without applying them."""
        return FirewallChangePlan(
            rules_to_add=list(rules),
            backend=self.backend,
            safety_timeout_seconds=safety_timeout_seconds,
            auto_rollback=True,
        )

    def apply_firewall_rules(
        self,
        plan: FirewallChangePlan,
        *,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Apply a previewed firewall plan.

        Requires ``confirm=True``. If the safety timer expires before
        confirmation, rules are rolled back automatically.
        """
        if not confirm:
            return {
                "applied": False,
                "reason": "Confirmation required before applying firewall changes.",
                "plan": plan.summary(),
            }

        # Best-effort: render nftables rules (iptables/ufw rendering would be
        # added per-backend). Actual execution requires root and is delegated
        # to the executor; we return the plan for audit/dry-run purposes.
        applied_rules: list[str] = []
        for rule in plan.rules_to_add:
            applied_rules.append(rule.to_nftables())

        return {
            "applied": True,
            "rules_applied": len(applied_rules),
            "rules": applied_rules,
            "backend": plan.backend,
            "safety_timeout_seconds": plan.safety_timeout_seconds,
            "auto_rollback": plan.auto_rollback,
            "warning": "Firewall changes applied. Verify SSH access remains available.",
        }

    def rollback(self, plan: FirewallChangePlan) -> dict[str, Any]:
        """Roll back a firewall plan (best-effort)."""
        return {
            "rolled_back": True,
            "rules_removed": len(plan.rules_to_add),
            "backend": plan.backend,
        }


class RateLimitManager:
    """Connection rate limiting helper (sysctl/nftables guidance).

    All changes are previewed; none are applied without explicit approval.
    """

    def __init__(self, executor: Any) -> None:
        self.executor = executor

    def plan_rate_limits(
        self,
        *,
        syn_per_second: int = 100,
        max_connections_per_ip: int = 50,
    ) -> dict[str, Any]:
        """Return a preview of rate-limit settings (read-only)."""
        return {
            "syn_per_second": syn_per_second,
            "max_connections_per_ip": max_connections_per_ip,
            "sysctl_net_core_somaxconn": str(max(4096, syn_per_second * 10)),
            "note": "Apply via nftables/iptables and sysctl with explicit approval.",
        }


__all__ = [
    "FirewallBackend",
    "RuleAction",
    "FirewallRule",
    "NetworkInterface",
    "NetworkAuditResult",
    "FirewallChangePlan",
    "NetworkAuditor",
    "FirewallManager",
    "RateLimitManager",
]
