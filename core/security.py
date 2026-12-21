"""Security primitives: secret redaction, input validation, SSH host keys, and vault."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Callable

from cryptography.fernet import Fernet, InvalidToken

from core.exceptions import HostKeyVerificationError, SecurityError, ValidationError

_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.?$"
)
_USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_DB_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_SHELL_META_RE = re.compile(r"[;&|`$><\n\r\x00]")

_TOKEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"']+", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"\bptl[ac]_[A-Za-z0-9_-]{8,}\b"), "***REDACTED_PTERO_KEY***"),
    (re.compile(r"(://[^:\s/@]+:)[^@\s/]+(@)"), r"\1***REDACTED***\2"),
    (
        re.compile(
            r"((?:password|passwd|secret|token|api_key|app_key|smtp_pass)\s*[:=]\s*[\"']?)[^\s\"'\n]+",
            re.IGNORECASE,
        ),
        r"\1***REDACTED***",
    ),
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "***REDACTED_PRIVATE_KEY***",
    ),
)


class SecretRegistry:
    """Thread-safe registry of runtime secrets that must never appear in logs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: set[str] = set()

    def register(self, secret: str | None) -> None:
        """Register a non-trivial secret string for automatic redaction."""
        if secret and len(secret) >= 3:
            with self._lock:
                self._secrets.add(secret)

    def redact(self, text: str) -> str:
        """Scrub both registered secrets and known credential patterns from text."""
        if not text:
            return text
        masked = text
        with self._lock:
            secrets = sorted(self._secrets, key=len, reverse=True)
        for secret in secrets:
            if secret in masked:
                masked = masked.replace(secret, "***REDACTED***")
        for pattern, replacement in _TOKEN_PATTERNS:
            masked = pattern.sub(replacement, masked)
        return masked


GLOBAL_SECRET_REGISTRY = SecretRegistry()


class SecretRedactingFilter(logging.Filter):
    """Logging filter that scrubs secrets from log messages and arguments."""

    def __init__(self, registry: SecretRegistry | None = None) -> None:
        super().__init__()
        self._registry = registry or GLOBAL_SECRET_REGISTRY

    def filter(self, record: logging.LogRecord) -> bool:
        rendered = record.getMessage()
        record.msg = self._registry.redact(rendered)
        record.args = ()
        return True


class InputValidator:
    """Strict validators rejecting malformed or injection-prone inputs."""

    @staticmethod
    def validate_host(value: str) -> str:
        """Validate an IPv4, IPv6, or RFC-compliant hostname/FQDN."""
        cleaned = value.strip()
        if not cleaned or _SHELL_META_RE.search(cleaned):
            raise ValidationError(f"Invalid host value: {value!r}")
        try:
            ipaddress.ip_address(cleaned)
            return cleaned
        except ValueError:
            if _HOSTNAME_RE.match(cleaned):
                return cleaned
        raise ValidationError(
            f"Invalid hostname or IP address: {value!r}",
            remediation="Provide a valid IPv4/IPv6 address or FQDN (e.g., panel.example.com).",
        )

    @staticmethod
    def validate_port(value: int | str) -> int:
        """Validate a TCP/UDP port between 1 and 65535."""
        try:
            port = int(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"Invalid port: {value!r}") from exc
        if not 1 <= port <= 65535:
            raise ValidationError(f"Port out of range (1-65535): {port}")
        return port

    @staticmethod
    def validate_username(value: str) -> str:
        """Validate a POSIX-safe SSH/system username."""
        cleaned = value.strip()
        if not _USERNAME_RE.match(cleaned):
            raise ValidationError(
                f"Invalid system username: {value!r}",
                remediation="Use lowercase letters, digits, '_' or '-', starting with a letter or '_'.",
            )
        return cleaned

    @staticmethod
    def validate_db_identifier(value: str) -> str:
        """Validate a MariaDB/MySQL database or user identifier."""
        cleaned = value.strip()
        if not _DB_IDENT_RE.match(cleaned):
            raise ValidationError(f"Invalid database identifier: {value!r}")
        return cleaned

    @staticmethod
    def validate_email(value: str) -> str:
        """Validate an email address without shell metacharacters."""
        cleaned = value.strip()
        if not _EMAIL_RE.match(cleaned) or _SHELL_META_RE.search(cleaned):
            raise ValidationError(f"Invalid email address: {value!r}")
        return cleaned

    @staticmethod
    def validate_posix_path(value: str) -> str:
        """Validate an absolute POSIX path without traversal or control characters."""
        cleaned = value.strip()
        if not cleaned.startswith("/") or _SHELL_META_RE.search(cleaned):
            raise ValidationError(f"Invalid absolute POSIX path: {value!r}")
        parts = [part for part in cleaned.split("/") if part]
        if ".." in parts:
            raise ValidationError(f"Path traversal is not permitted: {value!r}")
        return cleaned


def compute_ssh_fingerprint(key_bytes: bytes) -> str:
    """Compute an OpenSSH-style SHA256 fingerprint for raw public key wire bytes."""
    digest = hashlib.sha256(key_bytes).digest()
    encoded = base64.b64encode(digest).decode("ascii").rstrip("=")
    return f"SHA256:{encoded}"


class KnownHostsManager:
    """Verifies and records SSH host keys in OpenSSH known_hosts format."""

    def __init__(self, known_hosts_path: Path | None = None) -> None:
        self.path = known_hosts_path or (Path.home() / ".ssh" / "known_hosts")

    @staticmethod
    def format_host_token(host: str, port: int) -> str:
        return host if port == 22 else f"[{host}]:{port}"

    def lookup(self, host: str, port: int) -> dict[str, str]:
        """Return mapping of key_type -> base64_key recorded for host:port."""
        if not self.path.exists():
            return {}
        token = self.format_host_token(host, port)
        matches: dict[str, str] = {}
        for raw_line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith("@"):
                continue
            fields = line.split()
            if len(fields) < 3:
                continue
            host_list = fields[0].split(",")
            if token in host_list or (port == 22 and host in host_list):
                matches[fields[1]] = fields[2]
        return matches

    def verify_or_trust(
        self,
        host: str,
        port: int,
        key_type: str,
        key_b64: str,
        approve_callback: Callable[[str, int, str, str], bool] | None = None,
    ) -> None:
        """Verify an incoming SSH host key against known_hosts.

        Raises HostKeyVerificationError if a stored key differs or if an unknown
        key is not explicitly approved by ``approve_callback``.
        """
        existing = self.lookup(host, port)
        raw_bytes = base64.b64decode(key_b64.encode("ascii"))
        fingerprint = compute_ssh_fingerprint(raw_bytes)

        if key_type in existing:
            if existing[key_type] != key_b64:
                raise HostKeyVerificationError(
                    f"SSH host key mismatch for {host}:{port} ({key_type} {fingerprint}).",
                    remediation=(
                        f"Inspect {self.path} and confirm whether the server was reinstalled "
                        "before removing the old host key."
                    ),
                )
            return

        if existing and key_type not in existing:
            # Known host presented a different key algorithm; still verify explicitly.
            pass

        if approve_callback is None or not approve_callback(host, port, key_type, fingerprint):
            raise HostKeyVerificationError(
                f"Untrusted SSH host key for {host}:{port} ({key_type} {fingerprint}).",
                remediation="Verify the server's SSH fingerprint and approve adding it to known_hosts.",
            )

        self.record(host, port, key_type, key_b64)

    def record(self, host: str, port: int, key_type: str, key_b64: str) -> None:
        """Append a trusted host key entry and enforce restrictive permissions."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        token = self.format_host_token(host, port)
        entry = f"{token} {key_type} {key_b64}\n"
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(entry)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass


class CredentialVault:
    """Encrypted local secret storage with restrictive permissions."""

    def __init__(self, vault_dir: Path, key_path: Path | None = None) -> None:
        self.vault_dir = vault_dir
        self.vault_file = vault_dir / "secrets.enc"
        self.key_file = key_path or (vault_dir / ".vault.key")

    def _load_or_create_key(self) -> bytes:
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        if self.key_file.exists():
            return self.key_file.read_bytes().strip()
        key = Fernet.generate_key()
        self.key_file.write_bytes(key)
        try:
            os.chmod(self.key_file, 0o600)
        except OSError:
            pass
        return key

    def _fernet(self) -> Fernet:
        return Fernet(self._load_or_create_key())

    def set_secret(self, name: str, value: str) -> None:
        """Encrypt and store a named secret."""
        GLOBAL_SECRET_REGISTRY.register(value)
        data = self._read_all()
        data[name] = value
        payload = self._fernet().encrypt(json.dumps(data).encode("utf-8"))
        self.vault_file.write_bytes(payload)
        try:
            os.chmod(self.vault_file, 0o600)
        except OSError:
            pass

    def get_secret(self, name: str) -> str | None:
        """Retrieve and register a stored secret, or return None."""
        value = self._read_all().get(name)
        if value is not None:
            GLOBAL_SECRET_REGISTRY.register(value)
        return value

    def _read_all(self) -> dict[str, str]:
        if not self.vault_file.exists():
            return {}
        try:
            decrypted = self._fernet().decrypt(self.vault_file.read_bytes())
            parsed = json.loads(decrypted.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise SecurityError("Corrupted credential vault payload.")
            return {str(k): str(v) for k, v in parsed.items()}
        except InvalidToken as exc:
            raise SecurityError(
                "Unable to decrypt credential vault; key mismatch or tampered file.",
                cause=exc,
            ) from exc
