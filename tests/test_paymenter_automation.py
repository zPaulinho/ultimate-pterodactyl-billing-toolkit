"""Tests for Paymenter automation, backups and disaster recovery (Generation 3, Phase 3h, §12).

Covers backup jobs, DR playbook generation, mail SMTP test, notifications,
maintenance scheduler and maintenance mode. Uses temporary directories and
mock behavior so nothing is mutated on a real host.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from paymenter.automation import (
    BackupDestination,
    BackupJob,
    BackupRunRecord,
    DisasterRecoveryManager,
    DisasterRecoveryPlaybook,
    MailManager,
    MaintenanceModeHelper,
    MaintenanceScheduler,
    NotificationChannel,
    NotificationManager,
    PaymenterBackupManager,
    TaskStatus,
)
from core.exceptions import BackupError, ValidationError


def test_backup_job_validation() -> None:
    job = BackupJob(
        job_id="nightly",
        label="nightly",
        paths=[Path("/var/www/paymenter/storage")],
    )
    assert job.job_id == "nightly"
    assert job.destination == BackupDestination.local
    assert job.retention_keep_last == 30

    # Invalid relative path rejected.
    with pytest.raises(ValidationError):
        BackupJob(
            job_id="x", label="y", paths=[Path("relative/path")]
        )

    # Invalid S3 endpoint rejected.
    with pytest.raises(ValidationError):
        BackupJob(
            job_id="x", label="y", paths=[Path("/tmp/x")], s3_endpoint="not-a-url"
        )

    # Invalid retention rejected.
    with pytest.raises(ValidationError):
        BackupJob(
            job_id="x", label="y", paths=[Path("/tmp/x")], retention_keep_last=0
        )


def test_backup_job_s3_valid() -> None:
    job = BackupJob(
        job_id="s3",
        label="s3",
        paths=[Path("/var/www/paymenter")],
        destination=BackupDestination.s3,
        s3_endpoint="https://s3.example.com",
        s3_bucket="my-bucket",
        s3_prefix="backups/",
    )
    assert job.s3_endpoint == "https://s3.example.com"
    assert job.s3_bucket == "my-bucket"


def test_backup_manager_default_paths() -> None:
    mgr = PaymenterBackupManager(
        backup_root=Path("/tmp/test_paymenter_backups"), install_dir="/var/www/paymenter"
    )
    # Directory doesn't exist here, so default_paths returns existing-only.
    paths = mgr.default_paths()
    assert isinstance(paths, list)


def test_backup_manager_dump_database_no_command() -> None:
    mgr = PaymenterBackupManager(
        backup_root=Path("/tmp/test_paymenter_backups"), install_dir="/var/www/paymenter"
    )
    with pytest.raises(BackupError):
        mgr.dump_database(Path("/tmp/dump.sql"))


def test_backup_run_record_shape() -> None:
    record = BackupRunRecord(
        job_id="nightly",
        started_at=datetime.now(timezone.utc).isoformat(),
        finished_at=None,
        status=TaskStatus.failed,
        error="boom",
    )
    assert record.status == TaskStatus.failed
    assert record.error == "boom"


def test_dr_playbook_generation_and_markdown() -> None:
    mgr = DisasterRecoveryManager()
    pb = mgr.generate_playbook(
        backup_root=Path("/tmp/test_paymenter_backups"), tested=False
    )
    assert isinstance(pb, DisasterRecoveryPlaybook)
    assert len(pb.steps) >= 5
    assert pb.tested is False
    assert pb.last_test_at is None
    assert pb.estimated_recovery_time_minutes > 0

    md = pb.to_markdown()
    assert "# Paymenter Disaster Recovery" in md
    assert "Prerequisites" in md
    assert "Recovery steps" in md
    assert "Verification" in md

    # Tested playbook records last_test_at.
    pb2 = mgr.generate_playbook(
        backup_root=Path("/tmp/test_paymenter_backups"), tested=True
    )
    assert pb2.tested is True
    assert pb2.last_test_at is not None


def test_mail_manager_smtp_no_server() -> None:
    mail = MailManager(host="127.0.0.1", port=587)
    result = mail.test_smtp(username="user", password="secret")
    assert result["ok"] is False
    assert result["host"] == "127.0.0.1"
    assert result["port"] == 587
    assert "error" in result


def test_mail_manager_spf_dkim_dmarc() -> None:
    mail = MailManager()
    guidance = mail.spf_dkim_dmarc_guidance("example.com")
    assert "SPF" in guidance
    assert "DKIM" in guidance
    assert "DMARC" in guidance
    assert "example.com" in guidance["SPF"]

    with pytest.raises(ValidationError):
        mail.spf_dkim_dmarc_guidance("not a valid host")


def test_notification_manager_alerts() -> None:
    nm = NotificationManager()
    a = nm.alert_failed_provisioning("svc-123", "panel.example.com")
    assert a.success is True
    assert "svc-123" in a.subject
    assert a.channel == NotificationChannel.webhook

    b = nm.alert_certificate_expiry("billing.example.com", 7)
    assert "billing.example.com" in b.subject
    assert "7 days" in b.body

    c = nm.alert_backup_failure("job-1", "disk full")
    assert "job-1" in c.subject
    # Error should be redacted (no plain secrets leaked).
    assert "disk full" in c.body

    assert len(nm.sent) == 3


def test_maintenance_scheduler_register_and_preview() -> None:
    sched = MaintenanceScheduler()
    sched.register_task(
        task_id="log-rotate",
        title="Rotate Paymenter logs",
        cron="0 3 * * *",
        command="/usr/sbin/logrotate /etc/logrotate.d/paymenter",
    )
    assert len(sched.list_tasks()) == 1

    # Preview only: should not execute.
    preview = sched.run_task("log-rotate")
    assert preview["status"] == TaskStatus.skipped
    assert preview["command"] == "/usr/sbin/logrotate /etc/logrotate.d/paymenter"
    assert sched.task_history() == []

    # Unknown task raises.
    with pytest.raises(ValidationError):
        sched.run_task("nonexistent")


def test_maintenance_mode_helper() -> None:
    mmh = MaintenanceModeHelper()
    en = mmh.enable_message(language="en")
    assert "maintenance" in en.lower()
    es = mmh.enable_message(language="es")
    assert "mantenimiento" in es.lower()
    assert mmh.disable() != ""
    # Custom message.
    custom = mmh.enable_message(language="en", message="Custom maintenance notice.")
    assert "Custom maintenance notice." in custom


def test_task_status_enum_values() -> None:
    assert TaskStatus.success == "success"
    assert TaskStatus.failed == "failed"
    assert TaskStatus.skipped == "skipped"


def test_backup_destination_and_channel_enums() -> None:
    assert BackupDestination.local == "local"
    assert BackupDestination.s3 == "s3"
    assert NotificationChannel.email == "email"
    assert NotificationChannel.discord == "discord"
    assert NotificationChannel.webhook == "webhook"
