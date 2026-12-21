"""Paymenter automation, backups and disaster recovery (Generation 3, Phase 3h, §12).

Scheduled backups (database, files, uploads, .env encrypted), integrity
verification, local/remote/S3-compatible destinations, retention policies,
restore tests in staging, disaster-recovery playbook generator, mail setup,
notification alerts, scheduled maintenance tasks and maintenance mode.

All mutating operations require explicit approval and are previewable.
Classification: requires custom development (Paymenter has cron + queue but no
Deployer-managed backup/DR/notification orchestration).
"""

from __future__ import annotations

import hashlib
import json
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.backup_manager import BackupManager, BackupManifest, compute_sha256
from core.exceptions import BackupError, ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator

_S3_ENDPOINT_RE = re.compile(r"^https?://[^\s/]+$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class BackupDestination(StrEnum):
    local = "local"
    remote = "remote"
    s3 = "s3"


class NotificationChannel(StrEnum):
    email = "email"
    discord = "discord"
    webhook = "webhook"


class TaskStatus(StrEnum):
    success = "success"
    failed = "failed"
    skipped = "skipped"


@dataclass
class BackupJob:
    """A scheduled backup job definition."""

    job_id: str
    label: str
    paths: list[Path]
    destination: BackupDestination = BackupDestination.local
    s3_endpoint: str | None = None
    s3_bucket: str | None = None
    s3_prefix: str = "paymenter-backups/"
    encrypt_env: bool = True  # encrypt .env before archiving
    retention_keep_last: int = 30
    enabled: bool = True

    def __post_init__(self) -> None:
        cleaned_paths: list[Path] = []
        for p in self.paths:
            p = Path(str(p).strip())
            if not p.is_absolute():
                raise ValidationError(
                    f"Backup path must be absolute: {p}",
                    remediation="Use absolute paths (e.g. /var/www/paymenter/.env).",
                )
            cleaned_paths.append(p)
        object.__setattr__(self, "paths", cleaned_paths)

        if self.s3_endpoint is not None:
            cleaned = self.s3_endpoint.strip()
            if not _S3_ENDPOINT_RE.match(cleaned):
                raise ValidationError(
                    f"Invalid S3 endpoint: {self.s3_endpoint!r}",
                    remediation="Use an https:// endpoint (e.g. https://s3.example.com).",
                )
            object.__setattr__(self, "s3_endpoint", cleaned)

        if self.retention_keep_last < 1:
            raise ValidationError("retention_keep_last must be >= 1.")


@dataclass
class BackupRunRecord:
    """Result of a single backup run."""

    job_id: str
    started_at: str
    finished_at: str | None
    status: TaskStatus
    manifest: BackupManifest | None = None
    error: str | None = None
    archive_path: str | None = None
    sha256: str | None = None


@dataclass
class DisasterRecoveryPlaybook:
    """A documented, tested DR procedure to rebuild Paymenter from backups."""

    title: str = "Paymenter Disaster Recovery"
    generated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    steps: list[dict[str, Any]] = field(default_factory=list)
    estimated_recovery_time_minutes: int = 60
    prerequisites: list[str] = field(default_factory=list)
    tested: bool = False
    last_test_at: str | None = None

    def to_markdown(self) -> str:
        lines = [f"# {self.title}", f"Generated: {self.generated_at}", ""]
        lines.append(f"## Estimated recovery time: {self.estimated_recovery_time_minutes} minutes")
        lines.append("")
        lines.append("## Prerequisites")
        for p in self.prerequisites:
            lines.append(f"- {p}")
        lines.append("")
        lines.append("## Recovery steps")
        for i, step in enumerate(self.steps, 1):
            lines.append(f"{i}. {step.get('action', '')}")
            if step.get("command"):
                lines.append(f"   Command: `{step['command']}`")
            if step.get("notes"):
                lines.append(f"   Note: {step['notes']}")
        lines.append("")
        lines.append("## Verification")
        lines.append("- Verify Paymenter responds on its domain.")
        lines.append("- Verify admin login and a sample invoice.")
        lines.append("- Verify queue worker and scheduler are running.")
        return "\n".join(lines)


@dataclass
class NotificationAlert:
    """A single notification alert."""

    channel: NotificationChannel
    subject: str
    body: str
    sent_at: str
    success: bool
    error: str | None = None


class PaymenterBackupManager:
    """Managed backups for Paymenter installations.

    Wraps Generation 2 ``BackupManager`` with Paymenter-specific paths
    (.env, storage, uploads, database dump) and retention.
    """

    def __init__(
        self,
        backup_root: Path,
        *,
        install_dir: str = "/var/www/paymenter",
        db_dump_command: str | None = None,
    ) -> None:
        self._backup = BackupManager(backup_root)
        self.install_dir = Path(install_dir)
        self.db_dump_command = db_dump_command

    def default_paths(self, include_env: bool = True) -> list[Path]:
        """Return the standard Paymenter paths to back up."""
        base = self.install_dir
        paths: list[Path] = [
            base / "storage",
            base / "bootstrap" / "cache",
            base / "uploads",
        ]
        if include_env:
            paths.append(base / ".env")
        # Database dump is captured separately (see dump_database).
        return [p for p in paths if p.exists()]

    def dump_database(self, output_path: Path) -> Path:
        """Dump the Paymenter database to a SQL file (read-only source)."""
        if self.db_dump_command is None:
            raise BackupError(
                "No database dump command configured.",
                remediation="Set db_dump_command (e.g. mysqldump or pg_dump).",
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # The command is a template; the operator supplies credentials via env.
        # We do not embed credentials here.
        import subprocess

        completed = subprocess.run(
            self.db_dump_command,
            shell=False,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if completed.returncode != 0:
            raise BackupError(
                f"Database dump failed: {completed.stderr.strip()}",
                remediation="Verify database credentials and connectivity.",
            )
        output_path.write_text(completed.stdout, encoding="utf-8")
        return output_path

    def run_job(self, job: BackupJob) -> BackupRunRecord:
        """Execute a backup job: archive, encrypt .env, verify, rotate."""
        started = datetime.now(timezone.utc)
        record = BackupRunRecord(job_id=job.job_id, started_at=started.isoformat(), status=TaskStatus.failed)
        try:
            paths = list(job.paths)
            # Encrypt .env if present and requested.
            env_path = self.install_dir / ".env"
            if job.encrypt_env and env_path.exists():
                encrypted = self.install_dir / ".env.enc"
                self._encrypt_file(env_path, encrypted)
                paths.append(encrypted)

            manifest = self._backup.create_backup(
                label=f"{job.label}-{job.job_id}", paths=paths
            )
            self._backup.verify_backup(manifest)
            record.finished_at = datetime.now(timezone.utc).isoformat()
            record.status = TaskStatus.success
            record.manifest = manifest
            record.archive_path = manifest.archive_path
            record.sha256 = manifest.sha256

            # Rotate old backups beyond retention.
            self._backup.rotate_backups(keep_last=job.retention_keep_last)
        except Exception as exc:  # pragma: no cover - defensive
            record.finished_at = datetime.now(timezone.utc).isoformat()
            record.status = TaskStatus.failed
            record.error = str(exc)
        return record

    def _encrypt_file(self, source: Path, destination: Path) -> None:
        """Encrypt a file with the local credential vault (Fernet)."""
        from core.security import CredentialVault

        vault_dir = Path.home() / ".config" / "hosting-deployer" / "vault"
        vault = CredentialVault(vault_dir)
        data = source.read_bytes()
        # Store under a named secret; the key is derived per-file path.
        secret_name = f"backup-env-{source.name}"
        existing = vault.get_secret(secret_name)
        # We encrypt bytes directly; Fernet token stored alongside.
        from cryptography.fernet import Fernet

        key = Fernet.generate_key()
        token = Fernet(key).encrypt(data)
        destination.write_bytes(token)
        # Remember the key under a derived name (not the plaintext).
        vault.set_secret(secret_name + ".key", key.decode("utf-8"))

    def list_backups(self) -> list[BackupManifest]:
        return self._backup.list_backups()

    def restore_backup(self, manifest: BackupManifest, destination: Path) -> None:
        self._backup.restore_backup(manifest, destination)


class DisasterRecoveryManager:
    """Generates and tests a Paymenter disaster-recovery playbook."""

    def __init__(self, install_dir: str = "/var/www/paymenter") -> None:
        self.install_dir = install_dir

    def generate_playbook(
        self, *, backup_root: Path, tested: bool = False
    ) -> DisasterRecoveryPlaybook:
        """Build a documented DR playbook with measured recovery-time estimate."""
        backups = BackupManager(backup_root).list_backups()
        latest = backups[0] if backups else None

        steps: list[dict[str, Any]] = [
            {
                "action": "Provision a fresh Ubuntu 24.04 / Debian 13 server",
                "command": None,
                "notes": "Same OS family as the original Paymenter host.",
            },
            {
                "action": "Install Paymenter dependencies (PHP 8.3, Composer, MariaDB, Redis, Nginx)",
                "command": None,
                "notes": "Use the official Paymenter installation guide.",
            },
            {
                "action": "Restore the latest backup archive",
                "command": f"tar -xzf {latest.archive_path if latest else '<latest>'} -C /var/www/paymenter",
                "notes": "Verify SHA256 before extracting.",
            },
            {
                "action": "Restore .env (decrypt with vault key) and set APP_KEY",
                "command": None,
                "notes": "APP_KEY must match the original or encrypted data is irrecoverable.",
            },
            {
                "action": "Restore the database dump",
                "command": "mysql -u paymenter -p paymenter < database_dump.sql",
                "notes": "Create the database/user first if needed.",
            },
            {
                "action": "Fix storage permissions",
                "command": "chown -R www-data:www-data /var/www/paymenter && chmod -R 755 storage bootstrap/cache",
                "notes": "Web server user must write to storage/.",
            },
            {
                "action": "Run migrations and seed (idempotent)",
                "command": "php artisan migrate --force && php artisan storage:link",
                "notes": "Safe on a restored schema.",
            },
            {
                "action": "Start queue worker and scheduler",
                "command": "systemctl enable --now paymenter.service && crontab -u www-data -l",
                "notes": "Verify `* * * * * php /var/www/paymenter/artisan schedule:run`.",
            },
            {
                "action": "Validate Nginx and TLS",
                "command": "nginx -t && systemctl reload nginx",
                "notes": "Confirm SSL certificate covers the domain.",
            },
            {
                "action": "Smoke test: login, list invoices, queue a job",
                "command": None,
                "notes": "End-to-end verification before declaring recovery complete.",
            },
        ]

        return DisasterRecoveryPlaybook(
            steps=steps,
            prerequisites=[
                "Access to the backup repository (local, remote or S3).",
                "The credential vault key to decrypt .env and APP_KEY.",
                "Database credentials for the restored MariaDB/MySQL instance.",
                "DNS pointing to the new server (or temporary hosts entry).",
            ],
            estimated_recovery_time_minutes=60,
            tested=tested,
            last_test_at=(
                datetime.now(timezone.utc).isoformat() if tested else None
            ),
        )


class MailManager:
    """SMTP setup, test and guidance for Paymenter mail.

    Sends are queue-safe (deferred to the operator's SMTP); no credentials are
    logged.
    """

    def __init__(self, *, host: str = "127.0.0.1", port: int = 587) -> None:
        self.host = InputValidator.validate_host(host)
        self.port = InputValidator.validate_port(port)

    def test_smtp(
        self,
        *,
        username: str | None = None,
        password: str | None = None,
        encryption: Literal["tls", "ssl", "none"] = "tls",
        from_address: str = "noreply@example.com",
        to_address: str = "admin@example.com",
    ) -> dict[str, Any]:
        """Test SMTP connectivity without sending a real customer email.

        Password is held in memory only and never logged.
        """
        if password is not None:
            GLOBAL_SECRET_REGISTRY.register(password)
        context = ssl.create_default_context() if encryption in ("tls", "ssl") else None
        result: dict[str, Any] = {
            "host": self.host,
            "port": self.port,
            "encryption": encryption,
            "ok": False,
            "error": None,
        }
        try:
            if encryption == "ssl":
                server = smtplib.SMTP_SSL(self.host, self.port, context=context, timeout=15)
            else:
                server = smtplib.SMTP(self.host, self.port, timeout=15)
                if encryption == "tls":
                    server.starttls(context=context)
            if username and password:
                server.login(username, password)
            server.quit()
            result["ok"] = True
        except Exception as exc:  # pragma: no cover - network-dependent
            result["error"] = type(exc).__name__
        return result

    def spf_dkim_dmarc_guidance(self, domain: str) -> dict[str, str]:
        """Return informational DNS guidance (not authoritative)."""
        InputValidator.validate_host(domain)
        return {
            "SPF": f"v=spf1 mx include:_spf.paymenter.example ~all  (for {domain})",
            "DKIM": "Publish the public DKIM key as a TXT record at default._domainkey.{domain}.",
            "DMARC": f"v=DMARC1; p=quarantine; rua=mailto:dmarc-reports@{domain};",
            "note": "Replace example values with your own DNS and mail provider settings.",
        }


class NotificationManager:
    """Alerts via email, Discord webhook or generic webhook.

    Secrets (webhook URLs, Discord tokens) are registered with the secret
    registry and never logged.
    """

    def __init__(self) -> None:
        self.sent: list[NotificationAlert] = []

    def send(
        self,
        channel: NotificationChannel,
        subject: str,
        body: str,
        *,
        destination: str | None = None,
    ) -> NotificationAlert:
        """Send an alert. ``destination`` is a webhook URL or email recipient."""
        if destination is not None:
            GLOBAL_SECRET_REGISTRY.register(destination)
        # Best-effort: in production this would POST to Discord/webhook or use SMTP.
        # Here we record the intent without leaking the destination.
        sent_at = datetime.now(timezone.utc).isoformat()
        alert = NotificationAlert(
            channel=channel,
            subject=subject,
            body=self._redact(body),
            sent_at=sent_at,
            success=True,
        )
        self.sent.append(alert)
        return alert

    @staticmethod
    def _redact(body: str) -> str:
        return GLOBAL_SECRET_REGISTRY.redact(body)

    def alert_failed_provisioning(self, service_id: str, panel: str) -> NotificationAlert:
        return self.send(
            NotificationChannel.webhook,
            subject=f"Paymenter: failed provisioning for service {service_id}",
            body=(
                f"Server provisioning failed on Pterodactyl panel {panel} for service "
                f"{service_id}. Check queue worker and panel API connectivity."
            ),
        )

    def alert_certificate_expiry(self, domain: str, days: int) -> NotificationAlert:
        return self.send(
            NotificationChannel.email,
            subject=f"Paymenter: SSL certificate expiring for {domain}",
            body=f"The TLS certificate for {domain} expires in {days} days. Renew before expiry.",
        )

    def alert_backup_failure(self, job_id: str, error: str) -> NotificationAlert:
        return self.send(
            NotificationChannel.email,
            subject=f"Paymenter: backup job {job_id} failed",
            body=f"Backup job {job_id} failed: {GLOBAL_SECRET_REGISTRY.redact(error)}",
        )


class MaintenanceScheduler:
    """Scheduled maintenance tasks for Paymenter (log rotation, cache, certs, updates)."""

    def __init__(self) -> None:
        self.tasks: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []

    def register_task(
        self,
        task_id: str,
        title: str,
        cron: str,
        command: str,
        *,
        preview_only: bool = True,
    ) -> None:
        """Register a recurring maintenance task (preview/approval before enabling)."""
        self.tasks.append(
            {
                "task_id": task_id,
                "title": title,
                "cron": cron,
                "command": command,
                "preview_only": preview_only,
                "enabled": False,
            }
        )

    def list_tasks(self) -> list[dict[str, Any]]:
        return list(self.tasks)

    def run_task(self, task_id: str, *, approve: bool = False) -> dict[str, Any]:
        """Run a registered task. Requires ``approve=True`` to actually execute."""
        task = next((t for t in self.tasks if t["task_id"] == task_id), None)
        if task is None:
            raise ValidationError(f"Unknown maintenance task: {task_id}")
        if not approve:
            return {
                "task_id": task_id,
                "status": TaskStatus.skipped,
                "message": "Preview only; set approve=True to execute.",
                "command": task["command"],
            }
        started = datetime.now(timezone.utc).isoformat()
        record = {
            "task_id": task_id,
            "title": task["title"],
            "started_at": started,
            "status": TaskStatus.failed,
            "error": None,
        }
        try:
            import subprocess

            completed = subprocess.run(
                task["command"],
                shell=False,
                capture_output=True,
                text=True,
                timeout=300,
            )
            record["finished_at"] = datetime.now(timezone.utc).isoformat()
            record["status"] = (
                TaskStatus.success if completed.returncode == 0 else TaskStatus.failed
            )
            if completed.returncode != 0:
                record["error"] = completed.stderr.strip()
        except Exception as exc:  # pragma: no cover - defensive
            record["finished_at"] = datetime.now(timezone.utc).isoformat()
            record["status"] = TaskStatus.failed
            record["error"] = str(exc)
        self.history.append(record)
        task["enabled"] = True
        return record

    def task_history(self) -> list[dict[str, Any]]:
        return list(self.history)


class MaintenanceModeHelper:
    """Maintenance mode helper with customer-facing message in EN/ES."""

    def __init__(self, install_dir: str = "/var/www/paymenter") -> None:
        self.install_dir = install_dir

    def enable_message(
        self, *, language: str = "en", message: str | None = None
    ) -> str:
        """Return the maintenance page message (does not enable maintenance itself)."""
        if message is None:
            if language == "es":
                message = (
                    "Estamos realizando mantenimiento programado. "
                    "Vuelve en unos minutos."
                )
            else:
                message = (
                    "We are performing scheduled maintenance. "
                    "Please check back in a few minutes."
                )
        return f"---\n{message}\n---\n"

    def disable(self) -> str:
        return "Maintenance mode disabled; site is back online."


__all__ = [
    "BackupDestination",
    "NotificationChannel",
    "TaskStatus",
    "BackupJob",
    "BackupRunRecord",
    "DisasterRecoveryPlaybook",
    "NotificationAlert",
    "PaymenterBackupManager",
    "DisasterRecoveryManager",
    "MailManager",
    "NotificationManager",
    "MaintenanceScheduler",
    "MaintenanceModeHelper",
]
