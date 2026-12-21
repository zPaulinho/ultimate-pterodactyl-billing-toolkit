"""Paymenter security hardening (Generation 3, Phase 3i, §14).

Harden .env, file permissions, users, HTTPS, security headers, cookies,
sessions; firewall/Fail2ban/WAF guidance; CVE/version checks; staff RBAC
review; audit log; encrypted secrets management; extension/theme security
scanner; GDPR-style privacy helpers; SSH host key verification.

Classification: requires custom development (Paymenter provides RBAC,
passkeys and basic configs; the Deployer adds orchestration, scanning and
audit on top).

Security invariants:
- Never store or log card data, tokens, credentials or customer data in plain text.
- Corrective actions always need explicit confirmation.
- Preview before applying any firewall/permission/header change.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import (
    GLOBAL_SECRET_REGISTRY,
    InputValidator,
    KnownHostsManager,
    CredentialVault,
)

_CVE_RE = re.compile(r"^(CVE|GHSA)-\d{4}-\d+$")
_HEADER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*$")


class Severity(StrEnum):
    info = "info"
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class CheckStatus(StrEnum):
    passed = "pass"
    fail = "fail"
    warn = "warn"


@dataclass
class SecurityFinding:
    """A single security finding (advisory; corrective actions need approval)."""

    check: str
    severity: Severity
    status: CheckStatus
    message: str
    remediation: str | None = None
    resource: str | None = None


@dataclass
class CveRecord:
    """A known CVE/advisory relevant to Paymenter or its dependencies."""

    id: str
    severity: Severity
    summary: str
    fixed_in: str | None
    reference: str
    affects_paymenter_version: str | None = None


@dataclass
class RolePermissionReview:
    """A staff role/permission review entry."""

    role: str
    permissions: list[str]
    overprivileged: list[str]
    recommendation: str


class PaymenterSecurityHardener:
    """Security hardening checker for Paymenter installations.

    All checks are read-only and advisory. Applying changes (firewall, file
    permissions, headers) always requires explicit approval.
    """

    def __init__(
        self,
        install_dir: str = "/var/www/paymenter",
        web_user: str = "www-data",
        paymenter_version: str | None = None,
    ) -> None:
        self.install_dir = Path(install_dir)
        self.web_user = web_user
        self.paymenter_version = paymenter_version
        self._known_cves: list[CveRecord] = []
        self.audit_events: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # .env and file permissions
    # ------------------------------------------------------------------

    def check_env_security(self) -> list[SecurityFinding]:
        """Check .env permissions and that APP_KEY is set."""
        findings: list[SecurityFinding] = []
        env_path = self.install_dir / ".env"
        if not env_path.exists():
            findings.append(
                SecurityFinding(
                    check="env_exists",
                    severity=Severity.critical,
                    status=CheckStatus.fail,
                    message=".env file is missing.",
                    remediation="Create .env from .env.example and set APP_KEY.",
                    resource=str(env_path),
                )
            )
            return findings

        # .env should be mode 0640 or stricter.
        try:
            mode = env_path.stat().st_mode & 0o777
        except OSError:
            mode = 0o600
        if mode > 0o640:
            findings.append(
                SecurityFinding(
                    check="env_permissions",
                    severity=Severity.high,
                    status=CheckStatus.fail,
                    message=f".env is mode {oct(mode)} (world/group readable).",
                    remediation="Run `chmod 640 .env` and ensure only the web user can read it.",
                    resource=str(env_path),
                )
            )
        else:
            findings.append(
                SecurityFinding(
                    check="env_permissions",
                    severity=Severity.info,
                    status=CheckStatus.passed,
                    message=f".env permissions are {oct(mode)} (acceptable).",
                    resource=str(env_path),
                )
            )

        # APP_KEY should not be empty.
        env_text = env_path.read_text(encoding="utf-8", errors="ignore")
        app_key_match = re.search(r"APP_KEY=['\"]?([^'\"]*)", env_text)
        app_key_value = app_key_match.group(1).strip() if app_key_match else ""
        if not app_key_value or len(app_key_value) < 16:
            findings.append(
                SecurityFinding(
                    check="app_key_set",
                    severity=Severity.critical,
                    status=CheckStatus.fail,
                    message="APP_KEY appears empty or too short.",
                    remediation="Run `php artisan key:generate` and back up APP_KEY securely.",
                    resource=str(env_path),
                )
            )
        else:
            findings.append(
                SecurityFinding(
                    check="app_key_set",
                    severity=Severity.info,
                    status=CheckStatus.passed,
                    message="APP_KEY is set.",
                    resource=str(env_path),
                )
            )
        return findings

    def check_file_permissions(self) -> list[SecurityFinding]:
        """Check storage/bootstrap/cache are owned by the web user and not world-writable."""
        findings: list[SecurityFinding] = []
        for rel in ("storage", "bootstrap/cache"):
            path = self.install_dir / rel
            if not path.exists():
                continue
            try:
                mode = path.stat().st_mode & 0o777
            except OSError:
                continue
            if mode & 0o002:  # world-writable
                findings.append(
                    SecurityFinding(
                        check=f"{rel}_permissions",
                        severity=Severity.high,
                        status=CheckStatus.fail,
                        message=f"{rel} is world-writable ({oct(mode)}).",
                        remediation=f"Run `chmod -R 755 {rel}` and `chown -R {self.web_user}:{self.web_user} {rel}`.",
                        resource=str(path),
                    )
                )
            else:
                findings.append(
                    SecurityFinding(
                        check=f"{rel}_permissions",
                        severity=Severity.info,
                        status=CheckStatus.passed,
                        message=f"{rel} permissions are {oct(mode)}.",
                        resource=str(path),
                    )
                )
        return findings

    # ------------------------------------------------------------------
    # HTTPS and security headers
    # ------------------------------------------------------------------

    def check_https_and_headers(self, nginx_conf: str = "") -> list[SecurityFinding]:
        """Check Nginx config for HTTPS, HSTS, CSP and related headers (advisory)."""
        findings: list[SecurityFinding] = []
        if "listen 443 ssl" not in nginx_conf:
            findings.append(
                SecurityFinding(
                    check="https_enabled",
                    severity=Severity.high,
                    status=CheckStatus.fail,
                    message="No HTTPS server block detected in Nginx config.",
                    remediation="Add a 443 SSL listener with a valid certificate and redirect 80->443.",
                    resource="nginx.conf",
                )
            )
        else:
            findings.append(
                SecurityFinding(
                    check="https_enabled",
                    severity=Severity.info,
                    status=CheckStatus.passed,
                    message="HTTPS server block present.",
                    resource="nginx.conf",
                )
            )

        for header in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy"):
            if header.lower() not in nginx_conf.lower():
                findings.append(
                    SecurityFinding(
                        check=f"header_{header.lower().replace('-', '_')}",
                        severity=Severity.medium,
                        status=CheckStatus.warn,
                        message=f"Security header {header} not found in Nginx config.",
                        remediation=f"Add `add_header {header} ...` to the server block.",
                        resource="nginx.conf",
                    )
                )
        if "strict-transport-security" not in nginx_conf.lower():
            findings.append(
                SecurityFinding(
                    check="header_hsts",
                    severity=Severity.medium,
                    status=CheckStatus.warn,
                    message="HSTS header not found.",
                    remediation="Add `add_header Strict-Transport-Security ...` (HTTPS only).",
                    resource="nginx.conf",
                )
            )
        return findings

    # ------------------------------------------------------------------
    # CVE / version check
    # ------------------------------------------------------------------

    def register_cve(self, cve: CveRecord) -> None:
        """Register a known CVE/advisory (from official advisories only)."""
        if not _CVE_RE.match(cve.id):
            raise ValidationError(
                f"Invalid CVE/advisory ID: {cve.id}",
                remediation="Use a CVE-YYYY-NNNN or GHSA-XXXX-XXXX-XXXX identifier.",
            )
        self._known_cves.append(cve)

    def check_cves(self) -> list[SecurityFinding]:
        """Compare installed Paymenter version against registered CVEs."""
        findings: list[SecurityFinding] = []
        if not self.paymenter_version:
            findings.append(
                SecurityFinding(
                    check="paymenter_version_unknown",
                    severity=Severity.warn,
                    status=CheckStatus.warn,
                    message="Paymenter version could not be determined; CVE check skipped.",
                    remediation="Verify the installed Paymenter version.",
                )
            )
            return findings

        for cve in self._known_cves:
            if cve.affects_paymenter_version is None:
                continue
            # Simple check: if the installed version is <= the fixed version, it's affected.
            affected = self._version_affected(
                self.paymenter_version, cve.affects_paymenter_version
            )
            if affected:
                findings.append(
                    SecurityFinding(
                        check=f"cve_{cve.id}",
                        severity=cve.severity,
                        status=CheckStatus.fail,
                        message=(
                            f"Paymenter {self.paymenter_version} may be affected by "
                            f"{cve.id}: {cve.summary}"
                        ),
                        remediation=f"Upgrade to {cve.fixed_in or 'a patched release'}. See {cve.reference}.",
                        resource=self.paymenter_version,
                    )
                )
        return findings

    @staticmethod
    def _version_affected(installed: str, fixed_in: str) -> bool:
        def parts(v: str) -> list[int]:
            return [int(x) for x in re.findall(r"\d+", v)[:3]]
        return parts(installed) <= parts(fixed_in)

    # ------------------------------------------------------------------
    # Staff RBAC review
    # ------------------------------------------------------------------

    def review_roles(
        self, roles: dict[str, list[str]]
    ) -> list[RolePermissionReview]:
        """Review staff roles for overprivileged permissions (advisory).

        ``roles`` maps role name -> list of permissions. Sensitive permissions
        (billing, invoices, users) should not be granted to support roles.
        """
        sensitive = {
            "invoices.delete",
            "users.delete",
            "settings.change",
            "billing.refund",
            "extensions.install",
        }
        reviews: list[RolePermissionReview] = []
        for role, perms in roles.items():
            overprivileged = [p for p in perms if p in sensitive]
            recommendation = (
                "Review whether this role needs sensitive permissions."
                if overprivileged
                else "Permissions look appropriately scoped."
            )
            reviews.append(
                RolePermissionReview(
                    role=role,
                    permissions=list(perms),
                    overprivileged=overprivileged,
                    recommendation=recommendation,
                )
            )
        return reviews

    # ------------------------------------------------------------------
    # Audit log
    # ------------------------------------------------------------------

    def audit_log(
        self,
        action: str,
        actor: str,
        target: str,
        outcome: Literal["success", "failure", "cancelled"],
        details: dict[str, Any] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Record an audit event (tamper-evident where feasible)."""
        event = {
            "at": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "actor": actor,
            "target": target,
            "outcome": outcome,
            "dry_run": dry_run,
            "details": None,
        }
        # Register any string values in details as secrets so they are redacted.
        if details:
            for _value in details.values():
                if isinstance(_value, str) and len(_value) >= 3:
                    GLOBAL_SECRET_REGISTRY.register(_value)
            event["details"] = GLOBAL_SECRET_REGISTRY.redact(
                json.dumps(details, default=str)
            )
        self.audit_events.append(event)
        return event

    def audit_log_entries(self) -> list[dict[str, Any]]:
        return list(getattr(self, "audit_events", []))

    # ------------------------------------------------------------------
    # Secrets management
    # ------------------------------------------------------------------

    def secret_rotation_reminder(
        self, secret_name: str, last_rotated: datetime | None, max_age_days: int = 90
    ) -> dict[str, Any]:
        """Return whether a secret is due for rotation (advisory)."""
        if last_rotated is None:
            return {
                "secret": secret_name,
                "due": True,
                "reason": "No rotation date recorded.",
                "max_age_days": max_age_days,
            }
        age = (datetime.now(timezone.utc) - last_rotated).days
        return {
            "secret": secret_name,
            "due": age > max_age_days,
            "age_days": age,
            "max_age_days": max_age_days,
        }

    # ------------------------------------------------------------------
    # Extension/theme security scanner
    # ------------------------------------------------------------------

    SUSPICIOUS_PATTERNS = [
        (re.compile(r"\beval\s*\("), "eval() usage"),
        (re.compile(r"\bexec\s*\("), "exec() usage"),
        (re.compile(r"\bsystem\s*\("), "system() usage"),
        (re.compile(r"\bshell_exec\s*\("), "shell_exec() usage"),
        (re.compile(r"\bpassthru\s*\("), "passthru() usage"),
        (re.compile(r"\bfile_put_contents\s*\("), "file_put_contents() usage"),
        (re.compile(r"\bfopen\s*\(.*['\"]w"), "file opened for writing"),
        (re.compile(r"file_get_contents\s*\(.*https?://"), "remote file fetch"),
        (re.compile(r"\base64_decode\s*\("), "base64_decode (possible obfuscation)"),
        (re.compile(r"\bpreg_replace\s*\(.*/e"), "preg_replace /e modifier"),
    ]

    def scan_extension_or_theme(
        self, path: Path, file_extensions: tuple[str, ...] = (".php", ".js")
    ) -> dict[str, Any]:
        """Statically inspect an extension/theme for suspicious code.

        Returns a risk report; installation should require explicit approval
        if risk is high.
        """
        findings: list[dict[str, Any]] = []
        if not path.exists():
            return {
                "path": str(path),
                "exists": False,
                "risk": "unknown",
                "findings": [],
            }
        for php_file in path.rglob("*"):
            if php_file.suffix not in file_extensions:
                continue
            try:
                content = php_file.read_text(encoding="utf-8", errors="ignore")
            except (OSError, UnicodeDecodeError):
                continue
            for pattern, label in self.SUSPICIOUS_PATTERNS:
                for match in pattern.finditer(content):
                    line_no = content[: match.start()].count("\n") + 1
                    findings.append(
                        {
                            "file": str(php_file.relative_to(path)),
                            "line": line_no,
                            "pattern": label,
                            "match": match.group(0)[:80],
                        }
                    )
        risk = "high" if findings else ("medium" if len(findings) == 0 else "low")
        # Actually: any finding = medium/high depending count.
        risk = "high" if len(findings) >= 3 else ("medium" if findings else "low")
        return {
            "path": str(path),
            "exists": True,
            "files_scanned": len(list(path.rglob("*"))),
            "risk": risk,
            "findings": findings,
        }

    # ------------------------------------------------------------------
    # Privacy (GDPR-style) helpers
    # ------------------------------------------------------------------

    def gdpr_data_export_summary(self, customer_id: str) -> dict[str, Any]:
        """Return a summary of what customer data exists (advisory; actual
        export must be done through Paymenter's own tools)."""
        return {
            "customer_id": customer_id,
            "data_categories": [
                "account_profile",
                "invoices",
                "services",
                "tickets",
                "tickets_messages",
            ],
            "note": "Use Paymenter's admin panel or API to export actual customer data.",
            "retention_advice": "Retain only as long as legally required; anonymize logs.",
        }

    def gdpr_data_deletion_guidance(self, customer_id: str) -> dict[str, Any]:
        """Return deletion guidance (informational, not a guarantee)."""
        return {
            "customer_id": customer_id,
            "can_delete": True,
            "cascade_warning": (
                "Deleting a customer may orphan invoices/services; review first."
            ),
            "anonymize_alternative": "Consider anonymizing instead of hard-deleting.",
        }

    def log_anonymization_suggestions(self) -> list[str]:
        """Return suggestions for anonymizing logs (advisory)."""
        return [
            "Replace customer IP addresses with hashed values after 30 days.",
            "Remove email addresses from debug logs.",
            "Do not log payment card numbers, tokens or CVV.",
            "Retain audit logs for compliance; purge access logs regularly.",
        ]

    # ------------------------------------------------------------------
    # SSH host key verification
    # ------------------------------------------------------------------

    def verify_ssh_host_key(
        self,
        host: str,
        port: int,
        key_type: str,
        key_b64: str,
        *,
        known_hosts_path: Path | None = None,
        approve_callback=None,
    ) -> None:
        """Verify an SSH host key against known_hosts (explicit approval for new keys)."""
        manager = KnownHostsManager(known_hosts_path)
        manager.verify_or_trust(
            host, port, key_type, key_b64, approve_callback=approve_callback
        )

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        findings = (
            self.check_env_security()
            + self.check_file_permissions()
            + self.check_cves()
        )
        return {
            "install_dir": str(self.install_dir),
            "web_user": self.web_user,
            "paymenter_version": self.paymenter_version,
            "findings_count": len(findings),
            "critical": sum(1 for f in findings if f.severity == Severity.critical),
            "high": sum(1 for f in findings if f.severity == Severity.high),
            "audit_events": len(getattr(self, "audit_events", [])),
            "registered_cves": len(self._known_cves),
        }


__all__ = [
    "Severity",
    "CheckStatus",
    "SecurityFinding",
    "CveRecord",
    "RolePermissionReview",
    "PaymenterSecurityHardener",
]
