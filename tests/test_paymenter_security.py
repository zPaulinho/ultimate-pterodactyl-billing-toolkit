"""Tests for Paymenter security hardening (Generation 3, Phase 3i, §14).

Covers env/file permission checks, HTTPS headers, CVE version checks,
RBAC review, audit log, secret rotation, extension/theme scanner, GDPR
helpers and SSH host key verification. All advisory/read-only.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from paymenter.security import (
    CveRecord,
    CheckStatus,
    PaymenterSecurityHardener,
    RolePermissionReview,
    SecurityFinding,
    Severity,
)
from core.exceptions import ValidationError


def test_env_security_missing_file() -> None:
    h = PaymenterSecurityHardener(install_dir="/tmp/nonexistent-paymenter-xyz")
    findings = h.check_env_security()
    assert len(findings) == 1
    assert findings[0].severity == Severity.critical
    assert findings[0].status == CheckStatus.fail


def test_env_security_permissions_and_app_key(tmp_path: Path) -> None:
    install_dir = tmp_path / "paymenter"
    install_dir.mkdir()
    env = install_dir / ".env"
    env.write_text("APP_KEY='base64:abcdefghijklmnop'\nAPP_DEBUG=false\n", encoding="utf-8")
    env.chmod(0o640)
    h = PaymenterSecurityHardener(install_dir=str(install_dir))
    findings = h.check_env_security()
    perms = [f for f in findings if f.check == "env_permissions"]
    key = [f for f in findings if f.check == "app_key_set"]
    assert len(perms) == 1 and perms[0].status.value == "pass"
    assert len(key) == 1 and key[0].status.value == "pass"


def test_env_security_world_writable_and_no_key(tmp_path: Path) -> None:
    install_dir = tmp_path / "paymenter2"
    install_dir.mkdir()
    env = install_dir / ".env"
    env.write_text("APP_DEBUG=false\n", encoding="utf-8")
    env.chmod(0o666)
    h = PaymenterSecurityHardener(install_dir=str(install_dir))
    findings = h.check_env_security()
    perms = [f for f in findings if f.check == "env_permissions"]
    key = [f for f in findings if f.check == "app_key_set"]
    assert perms[0].severity == Severity.high
    assert key[0].severity == Severity.critical


def test_https_and_headers_checks() -> None:
    h = PaymenterSecurityHardener()
    # No HTTPS, no headers.
    conf = "server { listen 80; server_name example.com; }"
    findings = h.check_https_and_headers(conf)
    checks = {f.check: f for f in findings}
    assert checks["https_enabled"].severity == Severity.high
    assert checks["header_x_content_type_options"].status.value == "warn"
    assert checks["header_x_frame_options"].status.value == "warn"
    assert checks["header_referrer_policy"].status.value == "warn"
    assert checks["header_hsts"].severity == Severity.medium

    # With HTTPS and headers.
    conf2 = conf + "\nlisten 443 ssl;\nadd_header X-Content-Type-Options nosniff;\nadd_header X-Frame-Options DENY;\nadd_header Referrer-Policy same-origin;\nadd_header Strict-Transport-Security \"max-age=31536000\";"
    findings2 = h.check_https_and_headers(conf2)
    checks2 = {f.check: f for f in findings2}
    assert checks2["https_enabled"].status.value == "pass"
    assert all(f.status.value == "pass" for f in findings2 if f.check.startswith("header_"))


def test_cve_check_detects_affected_version() -> None:
    h = PaymenterSecurityHardener(paymenter_version="v1.5.6")
    h.register_cve(
        CveRecord(
            id="CVE-2026-103026",
            severity=Severity.high,
            summary="Livewire arbitrary method invocation.",
            fixed_in="1.5.7",
            reference="https://example.com/advisory",
            affects_paymenter_version="1.5.6",
        )
    )
    findings = h.check_cves()
    assert len(findings) == 1
    assert findings[0].check == "cve_CVE-2026-103026"
    assert findings[0].severity == Severity.high
    assert "1.5.7" in findings[0].remediation

    # Patched version should not be flagged.
    h2 = PaymenterSecurityHardener(paymenter_version="v1.6.1")
    h2.register_cve(
        CveRecord(
            id="CVE-2026-103026",
            severity=Severity.high,
            summary="Livewire arbitrary method invocation.",
            fixed_in="1.5.7",
            reference="https://example.com/advisory",
            affects_paymenter_version="1.5.6",
        )
    )
    assert h2.check_cves() == []


def test_cve_invalid_id_rejected() -> None:
    h = PaymenterSecurityHardener()
    with pytest.raises(ValidationError):
        h.register_cve(
            CveRecord(
                id="NOT-A-CVE",
                severity=Severity.medium,
                summary="x",
                fixed_in=None,
                reference="https://example.com",
            )
        )


def test_role_permission_review() -> None:
    h = PaymenterSecurityHardener()
    reviews = h.review_roles(
        {
            "admin": ["invoices.delete", "users.delete", "tickets.view"],
            "support": ["tickets.view", "tickets.create"],
            "viewer": ["invoices.view"],
        }
    )
    roles = {r.role: r for r in reviews}
    assert roles["admin"].overprivileged == ["invoices.delete", "users.delete"]
    assert roles["support"].overprivileged == []
    assert roles["viewer"].overprivileged == []
    assert "Review whether" in roles["admin"].recommendation


def test_audit_log_records_and_redacts() -> None:
    h = PaymenterSecurityHardener()
    h.audit_log(
        action="install",
        actor="admin",
        target="paymenter",
        outcome="success",
        details={"db_password": "hunter2", "api_key": "ptla_secret123"},
    )
    entries = h.audit_log_entries()
    assert len(entries) == 1
    assert entries[0]["action"] == "install"
    assert entries[0]["outcome"] == "success"
    assert "hunter2" not in entries[0]["details"]
    assert "ptla_secret123" not in entries[0]["details"]


def test_secret_rotation_reminder() -> None:
    h = PaymenterSecurityHardener()
    never = h.secret_rotation_reminder("APP_KEY", None)
    assert never["due"] is True

    old = h.secret_rotation_reminder(
        "DB_PASSWORD", datetime.now(timezone.utc) - timedelta(days=100)
    )
    assert old["due"] is True
    assert old["age_days"] == 100

    fresh = h.secret_rotation_reminder(
        "SMTP_PASSWORD", datetime.now(timezone.utc) - timedelta(days=5)
    )
    assert fresh["due"] is False


def test_extension_theme_scanner_suspicious_patterns(tmp_path: Path) -> None:
    h = PaymenterSecurityHardener()
    ext_dir = tmp_path / "ext"
    ext_dir.mkdir()
    (ext_dir / "good.php").write_text("<?php echo 'hello'; ?>\n", encoding="utf-8")
    (ext_dir / "bad.php").write_text(
        "<?php eval($_GET['cmd']); system('id'); ?>\n", encoding="utf-8"
    )
    report = h.scan_extension_or_theme(ext_dir, file_extensions=(".php",))
    assert report["exists"] is True
    assert report["risk"] in ("medium", "high")
    patterns = {f["pattern"] for f in report["findings"]}
    assert "eval() usage" in patterns
    assert "system() usage" in patterns

    # Empty dir -> low risk.
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    report2 = h.scan_extension_or_theme(empty_dir)
    assert report2["risk"] == "low"

    # Non-existent path.
    report3 = h.scan_extension_or_theme(tmp_path / "does_not_exist")
    assert report3["exists"] is False


def test_gdpr_helpers() -> None:
    h = PaymenterSecurityHardener()
    export = h.gdpr_data_export_summary("cust-1")
    assert export["customer_id"] == "cust-1"
    assert len(export["data_categories"]) >= 3

    deletion = h.gdpr_data_deletion_guidance("cust-1")
    assert deletion["can_delete"] is True
    assert "cascade_warning" in deletion

    suggestions = h.log_anonymization_suggestions()
    assert len(suggestions) >= 3
    assert any("IP" in s for s in suggestions)


def test_ssh_host_key_verification(tmp_path: Path) -> None:
    h = PaymenterSecurityHardener()
    kh_path = tmp_path / "known_hosts"
    # New key with approve_callback -> recorded.
    h.verify_ssh_host_key(
        "example.com",
        22,
        "ssh-rsa",
        "c2VydmVyLWtleS0x",
        known_hosts_path=kh_path,
        approve_callback=lambda host, port, ktype, fp: True,
    )
    assert kh_path.exists()
    # Same key again -> OK (no callback needed).
    h.verify_ssh_host_key(
        "example.com",
        22,
        "ssh-rsa",
        "c2VydmVyLWtleS0x",
        known_hosts_path=kh_path,
    )
    # Different key without callback -> raises.
    with pytest.raises(Exception):
        h.verify_ssh_host_key(
            "example.com",
            22,
            "ssh-rsa",
            "c2VydmVyLWtleS0y",
            known_hosts_path=kh_path,
        )


def test_summary_shape() -> None:
    h = PaymenterSecurityHardener(
        install_dir="/tmp/nonexistent-paymenter", paymenter_version="v1.6.1"
    )
    s = h.summary()
    assert s["install_dir"] == "/tmp/nonexistent-paymenter"
    assert s["web_user"] == "www-data"
    assert s["paymenter_version"] == "v1.6.1"
    assert "findings_count" in s
    assert "critical" in s
    assert "high" in s
    assert "audit_events" in s
    assert "registered_cves" in s


def test_severity_and_checkstatus_values() -> None:
    assert Severity.critical == "critical"
    assert Severity.high == "high"
    assert CheckStatus.passed == "pass"
    assert CheckStatus.fail == "fail"
    assert CheckStatus.warn == "warn"
