"""Tests for Generation 4 Module G — Mail Integration (BillionMail).

Tests SMTP configuration, deliverability checking, email templates,
and mail monitoring using mock executors.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mail import (
    DeliverabilityReport,
    DeliverabilityStatus,
    EmailTemplate,
    MailEncryption,
    MailManager,
    MailQueueStats,
    MailMonitoringReport,
    SMTPConfig,
    SMTPTestResult,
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
        raise AssertionError("Mail manager must never write files")

    def file_exists(self, remote_path: str) -> bool:
        return False

    def target_label(self) -> str:
        return "mail-server"


def test_smtp_config() -> None:
    cfg = SMTPConfig(
        host="smtp.example.com",
        port=587,
        encryption=MailEncryption.tls,
        username="user",
        password="secret",
        from_address="noreply@example.com",
        from_name="Paymenter",
    )
    assert cfg.host == "smtp.example.com"
    assert cfg.port == 587
    assert cfg.encryption == MailEncryption.tls
    assert cfg.username == "user"
    assert cfg.password == "secret"
    assert cfg.from_address == "noreply@example.com"
    assert cfg.from_name == "Paymenter"


def test_mail_manager_configure_smtp() -> None:
    mgr = MailManager(None)
    cfg = mgr.configure_smtp(
        host="smtp.example.com",
        port=587,
        encryption=MailEncryption.tls,
        username="user",
        password="secret",
    )
    assert cfg.host == "smtp.example.com"
    assert cfg.port == 587
    assert mgr._smtp_config is cfg


def test_smtp_test_success() -> None:
    exec_ = _MockExecutor({})
    mgr = MailManager(exec_)
    cfg = mgr.configure_smtp(
        host="smtp.example.com",
        port=587,
        encryption=MailEncryption.tls,
    )
    # Mock socket connection to succeed
    import socket as _socket_module
    import ssl as _ssl_module
    original_create_connection = _socket_module.create_connection
    original_socket_connect = _socket_module.socket.connect
    original_create_default_context = _ssl_module.create_default_context

    class FakeSocket:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def settimeout(self, t):
            pass
        def close(self):
            pass

    def fake_create_connection(address, timeout=None):
        return FakeSocket()
    def fake_connect(self, address):
        pass
    def fake_create_default_context():
        class FakeContext:
            def wrap_socket(self, sock, server_hostname=None):
                return sock
        return FakeContext()

    _socket_module.create_connection = fake_create_connection
    _socket_module.socket.connect = fake_connect
    _ssl_module.create_default_context = fake_create_default_context
    try:
        result = mgr.test_smtp(cfg)
    finally:
        _socket_module.create_connection = original_create_connection
        _socket_module.socket.connect = original_socket_connect
        _ssl_module.create_default_context = original_create_default_context
    assert result.host == "smtp.example.com"
    assert result.port == 587
    assert result.ok is True


def test_smtp_test_no_config() -> None:
    exec_ = _MockExecutor({})
    mgr = MailManager(exec_)
    result = mgr.test_smtp()
    assert result.ok is False
    assert result.error == "No SMTP configuration"


def test_dns_record_generation() -> None:
    mgr = MailManager(None)
    records = mgr.generate_dns_records(
        domain="example.com",
        selector="default",
        mail_server="mail.example.com",
    )
    record_types = {r.record_type for r in records}
    assert "SPF" in record_types
    assert "DKIM" in record_types
    assert "DMARC" in record_types
    assert "MTA-STS" in record_types
    assert "TLS-RPT" in record_types
    # Check SPF value
    spf_records = [r for r in records if r.record_type == "SPF"]
    assert len(spf_records) == 1
    assert "v=spf1" in spf_records[0].value
    assert "include:mail.example.com" in spf_records[0].value


def test_deliverability_check_spf() -> None:
    exec_ = _MockExecutor(
        {
            "dig +short TXT example.com 2>/dev/null | grep spf": 'v=spf1 mx ~all',
            "dig +short TXT _dmarc.example.com 2>/dev/null | grep dmarc": "v=DMARC1; p=quarantine",
            "dig +short TXT default._domainkey.example.com 2>/dev/null | grep dkim": "v=DKIM1; k=rsa; p=PUBLIC_KEY",
            "dig +short -x example.com 2>/dev/null": "mail.example.com",
        }
    )
    mgr = MailManager(exec_)
    report = mgr.check_deliverability("example.com")
    assert report.domain == "example.com"
    assert report.spf is True
    assert report.dmarc is True
    assert report.dkim is True
    assert report.ptr is True
    # Core checks pass; MTA-STS and TLS-RPT are optional
    assert report.overall_status in (DeliverabilityStatus.good, DeliverabilityStatus.warning)


def test_deliverability_check_missing_spf() -> None:
    exec_ = _MockExecutor(
        {
            "dig +short TXT example.com 2>/dev/null | grep spf": "",
            "dig +short TXT _dmarc.example.com 2>/dev/null | grep dmarc": "",
            "dig +short TXT default._domainkey.example.com 2>/dev/null | grep dkim": "",
            "dig +short -x example.com 2>/dev/null": "",
        }
    )
    mgr = MailManager(exec_)
    report = mgr.check_deliverability("example.com")
    assert report.spf is False
    assert report.dmarc is False
    assert report.dkim is False
    assert report.ptr is False
    assert report.overall_status == DeliverabilityStatus.poor
    assert len(report.recommendations) >= 4


def test_email_template_render() -> None:
    template = EmailTemplate(
        template_id="welcome",
        name="Welcome Email",
        subject="Welcome {name}!",
        html_body="<h1>Hello {name}</h1><p>Welcome to {site}</p>",
        text_body="Hello {name}\nWelcome to {site}",
        language="en",
        category="announcement",
        variables=["name", "site"],
    )
    subject, body = template.render({"name": "John", "site": "MySite"})
    assert subject == "Welcome John!"
    assert body == "<h1>Hello John</h1><p>Welcome to MySite</p>"


def test_email_template_render_missing_var() -> None:
    template = EmailTemplate(
        template_id="welcome",
        name="Welcome Email",
        subject="Hello {name}!",
        html_body="<h1>Hello {name}</h1>",
        language="en",
        variables=["name"],
    )
    subject, body = template.render({"name": "John"})
    assert subject == "Hello John!"
    assert body == "<h1>Hello John</h1>"


def test_email_send_result() -> None:
    from mail import EmailSendResult
    result = EmailSendResult(
        message_id="msg123",
        recipient="user@example.com",
        subject="Test",
        status="sent",
    )
    assert result.message_id == "msg123"
    assert result.recipient == "user@example.com"
    assert result.subject == "Test"
    assert result.status == "sent"


def test_mail_queue_stats() -> None:
    stats = MailQueueStats(
        queued=5,
        sent=100,
        failed=2,
        deferred=1,
    )
    assert stats.queued == 5
    assert stats.sent == 100
    assert stats.failed == 2
    assert stats.deferred == 1


def test_mail_monitoring_report() -> None:
    report = MailMonitoringReport(
        delivery_rate=98.5,
        bounce_rate=1.2,
        spam_rate=0.3,
        queue_stats=MailQueueStats(queued=3, sent=950, failed=5),
        reputation_score=85.0,
    )
    assert report.delivery_rate == 98.5
    assert report.bounce_rate == 1.2
    assert report.spam_rate == 0.3
    assert report.queue_stats.queued == 3
    assert report.reputation_score == 85.0


def test_mail_encryption_enum() -> None:
    assert MailEncryption.tls == "tls"
    assert MailEncryption.ssl == "ssl"
    assert MailEncryption.none == "none"


def test_mail_direction_enum() -> None:
    from mail import MailDirection
    assert MailDirection.inbound == "inbound"
    assert MailDirection.outbound == "outbound"


def test_deliverability_status_enum() -> None:
    assert DeliverabilityStatus.good == "good"
    assert DeliverabilityStatus.warning == "warning"
    assert DeliverabilityStatus.poor == "poor"
