"""Tests for Generation 4 Module B — Network & DDoS Protection.

Tests the NetworkAuditor and FirewallManager using mock executors (read-only,
no real hosts are touched).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from network import (
    FirewallBackend,
    FirewallChangePlan,
    FirewallManager,
    FirewallRule,
    NetworkAuditor,
    NetworkAuditResult,
    NetworkInterface,
    RateLimitManager,
    RuleAction,
)
from core.exceptions import ValidationError


class _MockExecutor:
    """Mock executor that returns canned probe output (read-only)."""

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
        raise AssertionError("Network auditor must never write files")

    def file_exists(self, remote_path: str) -> bool:
        return False

    def target_label(self) -> str:
        return "node-1"


def _ubuntu_network_outputs() -> dict[str, str]:
    return {
        # ip -o addr show
        "ip -o addr show": (
            "1: lo    inet 127.0.0.1/8 scope lo \\n\\valid_lft forever preferred_lft forever\n"
            "2: eth0    inet 192.168.1.10/24 brd 192.168.1.255 scope global eth0 \\nvalid_lft forever preferred_lft forever\n"
            "2: eth0    inet 8.8.8.8/24 brd 8.8.8.255 scope global eth0 \\nvalid_lft forever preferred_lft forever\n"
        ),
        # ss -tulnH
        "ss -tulnH": (
            "udp   UNCONN 0      0         0.0.0.0:25565       0.0.0.0:*\n"
            "tcp   LISTEN 0      128         0.0.0.0:8080        0.0.0.0:*\n"
            "tcp   LISTEN 0      128         0.0.0.0:2022        0.0.0.0:*\n"
            "tcp   LISTEN 0      128         0.0.0.0:3306        0.0.0.0:*\n"
        ),
        # df /proc/cmdline /timedatectl not needed for network audit
        "cat /proc/cmdline": "BOOT_IMAGE=/vmlinuz root=/dev/sda1\n",
        "timedatectl": "synchronized\n",
    }


def test_network_auditor_interfaces_and_public_ips() -> None:
    exec_ = _MockExecutor(_ubuntu_network_outputs())
    auditor = NetworkAuditor(exec_)
    result = auditor.audit()
    assert isinstance(result, NetworkAuditResult)
    # eth0 and lo should be detected
    names = [iface.name for iface in result.interfaces]
    assert "eth0" in names
    assert "lo" in names
    # Public IP 8.8.8.8/24 should be detected as network 8.8.8.0
    assert "8.8.8.0" in result.public_ips
    assert "192.168.1.0" not in result.public_ips


def test_network_auditor_listening_ports() -> None:
    exec_ = _MockExecutor(_ubuntu_network_outputs())
    auditor = NetworkAuditor(exec_)
    result = auditor.audit()
    assert 8080 in result.listening_ports
    assert 2022 in result.listening_ports
    assert 25565 in result.listening_ports
    assert 3306 in result.listening_ports


def test_network_auditor_exposed_databases() -> None:
    exec_ = _MockExecutor(_ubuntu_network_outputs())
    auditor = NetworkAuditor(exec_)
    result = auditor.audit()
    db_ports = [d["port"] for d in result.exposed_databases]
    assert 3306 in db_ports
    assert any(d["service"] == "MariaDB/MySQL" for d in result.exposed_databases)
    # Should have a risk about exposed databases
    assert any("exposed" in r.lower() for r in result.risks)


def test_network_auditor_risks() -> None:
    exec_ = _MockExecutor(_ubuntu_network_outputs())
    auditor = NetworkAuditor(exec_)
    result = auditor.audit()
    assert result.risk_count >= 1
    assert any("public" in r.lower() for r in result.risks)


def test_firewall_rule_rendering() -> None:
    rule = FirewallRule(
        chain="INPUT",
        action=RuleAction.accept,
        protocol="tcp",
        port=8080,
        source="10.0.0.0/8",
        comment="Wings API",
    )
    rendered = rule.to_nftables()
    assert "chain INPUT" in rendered
    assert "tcp" in rendered
    assert "dport 8080" in rendered
    assert "accept" in rendered
    assert "Wings API" in rendered


def test_firewall_change_plan_summary() -> None:
    rule = FirewallRule(chain="INPUT", action=RuleAction.drop, protocol="tcp", port=22)
    plan = FirewallChangePlan(
        rules_to_add=[rule],
        safety_timeout_seconds=120,
        auto_rollback=True,
    )
    summary = plan.summary()
    assert summary["rules_to_add"] == 1
    assert summary["safety_timeout_seconds"] == 120
    assert summary["auto_rollback"] is True


def test_firewall_manager_apply_requires_confirm() -> None:
    exec_ = _MockExecutor({})
    mgr = FirewallManager(exec_, backend=FirewallBackend.nftables)
    rule = FirewallRule(chain="INPUT", action=RuleAction.accept, protocol="tcp", port=8080)
    plan = mgr.plan_firewall_rules([rule], safety_timeout_seconds=60)

    # Without confirm -> not applied
    result = mgr.apply_firewall_rules(plan, confirm=False)
    assert result["applied"] is False
    assert "Confirmation required" in result["reason"]

    # With confirm -> applied
    result = mgr.apply_firewall_rules(plan, confirm=True)
    assert result["applied"] is True
    assert result["rules_applied"] == 1
    assert result["backend"] == "nftables"


def test_firewall_manager_rollback() -> None:
    exec_ = _MockExecutor({})
    mgr = FirewallManager(exec_)
    rule = FirewallRule(chain="INPUT", action=RuleAction.accept, protocol="tcp", port=8080)
    plan = mgr.plan_firewall_rules([rule])
    result = mgr.rollback(plan)
    assert result["rolled_back"] is True
    assert result["rules_removed"] == 1


def test_rate_limit_manager_preview() -> None:
    exec_ = _MockExecutor({})
    rlm = RateLimitManager(exec_)
    preview = rlm.plan_rate_limits(syn_per_second=200, max_connections_per_ip=30)
    assert preview["syn_per_second"] == 200
    assert preview["max_connections_per_ip"] == 30
    assert "sysctl_net_core_somaxconn" in preview


def test_network_interface_dataclass() -> None:
    iface = NetworkInterface(
        name="eth0",
        addresses=["203.0.113.10/24", "192.168.1.10/24"],
        mac="00:11:22:33:44:55",
        is_virtual=False,
        mtu=1500,
    )
    assert iface.name == "eth0"
    assert iface.is_virtual is False
    assert len(iface.addresses) == 2


def test_network_audit_result_serializable() -> None:
    import json

    exec_ = _MockExecutor(_ubuntu_network_outputs())
    auditor = NetworkAuditor(exec_)
    result = auditor.audit()
    d = {
        "interfaces": len(result.interfaces),
        "public_ips": result.public_ips,
        "listening_ports": result.listening_ports,
        "risk_count": result.risk_count,
    }
    json.dumps(d)  # must not raise
