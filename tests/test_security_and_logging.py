"""Tests for security primitives, redaction, host-key verification, and audit logs."""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path

import pytest

from core.exceptions import HostKeyVerificationError, SecurityError, ValidationError
from core.logger import configure_logging
from core.security import (
    CredentialVault,
    InputValidator,
    KnownHostsManager,
    SecretRedactingFilter,
    SecretRegistry,
    compute_ssh_fingerprint,
)


def test_secret_redaction_and_logging_filter(tmp_path: Path) -> None:
    registry = SecretRegistry()
    registry.register("MySuperSecretPass123!")

    sample = (
        "Connecting with MySuperSecretPass123! "
        "Authorization: Bearer ptla_ABCDEFGHIJKLMN "
        "mysql://admin:DbPass99@10.0.0.5/db "
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc123\n-----END OPENSSH PRIVATE KEY-----"
    )
    redacted = registry.redact(sample)
    assert "MySuperSecretPass123!" not in redacted
    assert "ptla_ABCDEFGHIJKLMN" not in redacted
    assert "DbPass99" not in redacted
    assert "abc123" not in redacted

    logger, audit = configure_logging(tmp_path / "logs")
    # Ensure filter scrubs registered secrets in log file and JSONL audit log
    from core.security import GLOBAL_SECRET_REGISTRY

    GLOBAL_SECRET_REGISTRY.register("GlobalSecretXYZ")
    logger.info("Using token GlobalSecretXYZ for setup")
    audit.record(
        action="test.action",
        target="10.0.0.2",
        outcome="success",
        details={"token": "GlobalSecretXYZ"},
    )
    log_text = (tmp_path / "logs" / "deployer.log").read_text(encoding="utf-8")
    audit_text = (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8")
    assert "GlobalSecretXYZ" not in log_text
    assert "GlobalSecretXYZ" not in audit_text
    assert json.loads(audit_text.strip())["details"]["token"] == "***REDACTED***"

    # Also verify standalone SecretRedactingFilter
    record = logging.LogRecord("test", logging.INFO, "", 0, "Secret %s", ("GlobalSecretXYZ",), None)
    assert SecretRedactingFilter(GLOBAL_SECRET_REGISTRY).filter(record)
    assert "GlobalSecretXYZ" not in str(record.msg)


def test_input_validators_accept_valid_and_reject_injection() -> None:
    assert InputValidator.validate_host("panel.example.com") == "panel.example.com"
    assert InputValidator.validate_host("192.168.1.50") == "192.168.1.50"
    assert InputValidator.validate_port("2022") == 2022
    assert InputValidator.validate_username("deploy_user") == "deploy_user"
    assert InputValidator.validate_db_identifier("pterodactyl_db") == "pterodactyl_db"
    assert InputValidator.validate_email("admin@example.com") == "admin@example.com"
    assert InputValidator.validate_posix_path("/var/www/pterodactyl") == "/var/www/pterodactyl"

    for bad_host in ("example.com; rm -rf /", "$(whoami)", "bad host"):
        with pytest.raises(ValidationError):
            InputValidator.validate_host(bad_host)

    for bad_port in (0, 70000, "abc"):
        with pytest.raises(ValidationError):
            InputValidator.validate_port(bad_port)

    for bad_path in ("relative/path", "/var/www/../etc/passwd", "/tmp/a;id"):
        with pytest.raises(ValidationError):
            InputValidator.validate_posix_path(bad_path)


def test_known_hosts_manager_verification(tmp_path: Path) -> None:
    kh_file = tmp_path / "known_hosts"
    manager = KnownHostsManager(kh_file)
    key_bytes = b"ssh-ed25519-sample-key-material"
    key_b64 = base64.b64encode(key_bytes).decode("ascii")
    other_b64 = base64.b64encode(b"different-key").decode("ascii")

    # Unknown host rejected without approval
    with pytest.raises(HostKeyVerificationError):
        manager.verify_or_trust("10.0.0.10", 22, "ssh-ed25519", key_b64, approve_callback=lambda *_: False)

    # Unknown host accepted when approved
    seen_fp: list[str] = []

    def approve(host: str, port: int, ktype: str, fp: str) -> bool:
        seen_fp.append(fp)
        return True

    manager.verify_or_trust("10.0.0.10", 2222, "ssh-ed25519", key_b64, approve_callback=approve)
    assert seen_fp == [compute_ssh_fingerprint(key_bytes)]

    # Subsequent match succeeds without callback
    manager.verify_or_trust("10.0.0.10", 2222, "ssh-ed25519", key_b64, approve_callback=None)

    # Mismatch triggers HostKeyVerificationError
    with pytest.raises(HostKeyVerificationError):
        manager.verify_or_trust("10.0.0.10", 2222, "ssh-ed25519", other_b64, approve_callback=lambda *_: True)


def test_credential_vault_roundtrip_and_tamper_detection(tmp_path: Path) -> None:
    vault = CredentialVault(tmp_path / "vault")
    vault.set_secret("panel_api", "ptla_supersecret123")
    assert vault.get_secret("panel_api") == "ptla_supersecret123"

    vault.vault_file.write_bytes(b"corrupted-ciphertext")
    with pytest.raises(SecurityError):
        vault.get_secret("panel_api")
