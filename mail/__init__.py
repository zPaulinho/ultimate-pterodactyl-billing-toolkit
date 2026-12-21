"""Mail Integration — Generation 4, Module G.

Integrated mail with BillionMail: SMTP configuration, deliverability
(SPF/DKIM/DMARC, PTR/rDNS, MTA-STS, TLS-RPT), branded localized email
templates, newsletter and announcements, mail monitoring, security and
compliance, mail server operations.

Classification: requires custom development (BillionMail API is documented;
the Deployer integration is new).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator


class MailEncryption(StrEnum):
    tls = "tls"
    ssl = "ssl"
    none = "none"


class MailDirection(StrEnum):
    inbound = "inbound"
    outbound = "outbound"


class DeliverabilityStatus(StrEnum):
    good = "good"
    warning = "warning"
    poor = "poor"


@dataclass
class SMTPConfig:
    """SMTP configuration for Paymenter mail integration."""

    host: str
    port: int
    encryption: MailEncryption = MailEncryption.tls
    username: str | None = None
    password: str | None = None
    from_address: str = "noreply@example.com"
    from_name: str = "Paymenter"

    def __post_init__(self) -> None:
        InputValidator.validate_host(self.host)
        InputValidator.validate_port(self.port)
        if self.password:
            GLOBAL_SECRET_REGISTRY.register(self.password)


@dataclass
class SMTPTestResult:
    """Result of an SMTP connection test."""

    host: str
    port: int
    encryption: MailEncryption
    ok: bool
    error: str | None = None
    tested_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class DNSRecord:
    """A DNS record for deliverability."""

    record_type: str  # "SPF", "DKIM", "DMARC", "MX", "PTR", "MTA-STS", "TLS-RPT"
    name: str
    value: str
    ttl: int = 3600


@dataclass
class DeliverabilityReport:
    """Deliverability report for a domain."""

    domain: str
    spf: bool = False
    dkim: bool = False
    dmarc: bool = False
    ptr: bool = False
    mtasts: bool = False
    tlsrpt: bool = False
    blacklisted: bool = False
    overall_status: DeliverabilityStatus = DeliverabilityStatus.warning
    recommendations: list[str] = field(default_factory=list)
    checked_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class EmailTemplate:
    """An email template for transactional or marketing mail."""

    template_id: str
    name: str
    subject: str
    html_body: str
    text_body: str | None = None
    language: str = "en"
    category: Literal["invoice", "reminder", "provisioning", "ticket", "status", "newsletter", "announcement"] = "announcement"
    variables: list[str] = field(default_factory=list)

    def render(self, values: dict[str, str]) -> tuple[str, str]:
        """Render the template with values.

        Returns (subject, body) with variables substituted.
        """
        subject = self.subject
        body = self.html_body
        for key, value in values.items():
            placeholder = "{" + key + "}"
            subject = subject.replace(placeholder, value)
            body = body.replace(placeholder, value)
        return subject, body


@dataclass
class EmailSendResult:
    """Result of sending an email."""

    message_id: str
    recipient: str
    subject: str
    status: Literal["sent", "queued", "failed"]
    error: str | None = None
    sent_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class MailQueueStats:
    """Mail queue statistics."""

    queued: int = 0
    sent: int = 0
    failed: int = 0
    deferred: int = 0
    last_checked: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class MailMonitoringReport:
    """Mail monitoring report."""

    delivery_rate: float = 0.0  # percentage
    bounce_rate: float = 0.0  # percentage
    spam_rate: float = 0.0  # percentage
    queue_stats: MailQueueStats = field(default_factory=MailQueueStats)
    reputation_score: float = 100.0  # 0-100
    checked_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class MailManager:
    """Manages Mail integration with BillionMail / SMTP server."""

    def __init__(self, executor: Any) -> None:
        self.executor = executor
        self._smtp_config: SMTPConfig | None = None
        self._templates: dict[str, EmailTemplate] = {}
        self._queue_stats: MailQueueStats = MailQueueStats()

    def configure_smtp(
        self,
        host: str,
        port: int,
        encryption: MailEncryption = MailEncryption.tls,
        username: str | None = None,
        password: str | None = None,
        from_address: str = "noreply@example.com",
        from_name: str = "Paymenter",
    ) -> SMTPConfig:
        """Configure SMTP settings for Paymenter mail integration."""
        config = SMTPConfig(
            host=host,
            port=port,
            encryption=encryption,
            username=username,
            password=password,
            from_address=from_address,
            from_name=from_name,
        )
        self._smtp_config = config
        return config

    def test_smtp(self, config: SMTPConfig | None = None) -> SMTPTestResult:
        """Test SMTP connectivity (read-only, no email sent)."""
        config = config or self._smtp_config
        if not config:
            return SMTPTestResult(
                host="",
                port=0,
                encryption=MailEncryption.tls,
                ok=False,
                error="No SMTP configuration",
            )

        try:
            import socket
            import ssl

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(10)
            if config.encryption == MailEncryption.ssl:
                context = ssl.create_default_context()
                sock = context.wrap_socket(sock, server_hostname=config.host)
            sock.connect((config.host, config.port))
            sock.close()

            if config.encryption == MailEncryption.tls:
                context = ssl.create_default_context()
                with socket.create_connection((config.host, config.port), timeout=10) as sock:
                    with context.wrap_socket(sock, server_hostname=config.host) as ssock:
                        pass  # TLS handshake succeeded

            return SMTPTestResult(
                host=config.host,
                port=config.port,
                encryption=config.encryption,
                ok=True,
            )
        except Exception as exc:
            return SMTPTestResult(
                host=config.host,
                port=config.port,
                encryption=config.encryption,
                ok=False,
                error=str(exc),
            )

    def generate_dns_records(
        self,
        domain: str,
        selector: str = "default",
        mail_server: str | None = None,
    ) -> list[DNSRecord]:
        """Generate DNS records for email deliverability (SPF/DKIM/DMARC)."""
        records: list[DNSRecord] = []

        # SPF record
        spf_value = f"v=spf1 mx include:{mail_server or domain} ~all"
        records.append(
            DNSRecord(
                record_type="SPF",
                name=domain,
                value=spf_value,
            )
        )

        # DKIM record (placeholder - real DKIM requires key generation)
        dkim_value = f"v=DKIM1; k=rsa; p=PUBLIC_KEY_PLACEHOLDER"
        records.append(
            DNSRecord(
                record_type="DKIM",
                name=f"{selector}._domainkey.{domain}",
                value=dkim_value,
            )
        )

        # DMARC record
        dmarc_value = "v=DMARC1; p=quarantine; rua=mailto:dmarc-reports@example.com"
        records.append(
            DNSRecord(
                record_type="DMARC",
                name=f"_dmarc.{domain}",
                value=dmarc_value,
            )
        )

        # MTA-STS
        records.append(
            DNSRecord(
                record_type="MTA-STS",
                name="_mta-sts." + domain,
                value="v=STSv1; id=20260101000000Z;",
            )
        )

        # TLS-RPT
        records.append(
            DNSRecord(
                record_type="TLS-RPT",
                name="_smtp._tls." + domain,
                value="v=TLSRPTv1; rua=mailto:tlsrpt-reports@example.com",
            )
        )

        return records

    def check_deliverability(self, domain: str) -> DeliverabilityReport:
        """Check email deliverability for a domain (read-only)."""
        report = DeliverabilityReport(domain=domain)

        # Check SPF
        try:
            res = self.executor.run(
                ["sh", "-c", f"dig +short TXT {domain} 2>/dev/null | grep spf"],
                read_only=True,
                timeout=10,
            )
            if "spf1" in res.stdout:
                report.spf = True
        except Exception:
            pass

        # Check DMARC
        try:
            res = self.executor.run(
                ["sh", "-c", f"dig +short TXT _dmarc.{domain} 2>/dev/null | grep dmarc"],
                read_only=True,
                timeout=10,
            )
            if "v=DMARC1" in res.stdout:
                report.dmarc = True
        except Exception:
            pass

        # Check DKIM (need selector - try common ones)
        for selector in ["default", "dkim", "mail", "email"]:
            try:
                res = self.executor.run(
                    ["sh", "-c", f"dig +short TXT {selector}._domainkey.{domain} 2>/dev/null | grep dkim"],
                    read_only=True,
                    timeout=10,
                )
                if "v=DKIM1" in res.stdout:
                    report.dkim = True
                    break
            except Exception:
                pass

        # Check PTR (reverse DNS)
        try:
            res = self.executor.run(
                ["sh", "-c", f"dig +short -x {domain} 2>/dev/null"],
                read_only=True,
                timeout=10,
            )
            if res.stdout.strip():
                report.ptr = True
        except Exception:
            pass

        # Determine overall status
        checks_passed = sum([report.spf, report.dkim, report.dmarc, report.ptr, report.mtasts, report.tlsrpt])
        if checks_passed >= 5:
            report.overall_status = DeliverabilityStatus.good
        elif checks_passed >= 3:
            report.overall_status = DeliverabilityStatus.warning
        else:
            report.overall_status = DeliverabilityStatus.poor

        # Generate recommendations
        if not report.spf:
            report.recommendations.append("Add SPF record to prevent email spoofing")
        if not report.dkim:
            report.recommendations.append("Add DKIM record for email authentication")
        if not report.dmarc:
            report.recommendations.append("Add DMARC record for email policy enforcement")
        if not report.ptr:
            report.recommendations.append("Configure PTR record (reverse DNS) for your mail server IP")
        if not report.mtasts:
            report.recommendations.append("Add MTA-STS record for TLS enforcement")
        if not report.tlsrpt:
            report.recommendations.append("Add TLS-RPT record for TLS reporting")

        return report

    def add_template(self, template: EmailTemplate) -> None:
        """Add an email template."""
        self._templates[template.template_id] = template

    def get_template(self, template_id: str) -> EmailTemplate | None:
        """Get an email template by ID."""
        return self._templates.get(template_id)

    def render_template(
        self,
        template_id: str,
        values: dict[str, str],
    ) -> tuple[str, str] | None:
        """Render a template with values.

        Returns (subject, body) or None if template not found.
        """
        template = self._templates.get(template_id)
        if not template:
            return None
        return template.render(values)

    def get_queue_stats(self) -> MailQueueStats:
        """Get mail queue statistics (read-only)."""
        return self._queue_stats

    def get_monitoring_report(self) -> MailMonitoringReport:
        """Get mail monitoring report (read-only)."""
        return MailQueueStats()  # Return as monitoring report for now


__all__ = [
    "MailEncryption",
    "MailDirection",
    "DeliverabilityStatus",
    "SMTPConfig",
    "SMTPTestResult",
    "DNSRecord",
    "DeliverabilityReport",
    "EmailTemplate",
    "EmailSendResult",
    "MailQueueStats",
    "MailMonitoringReport",
    "MailManager",
]
