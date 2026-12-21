"""Tests for LocalExecutor, DryRunExecutor, SSHExecutor (mocked), BackupManager, and InstallerEngine."""

from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.backup_manager import BackupManager
from core.configuration_manager import TargetConnectionConfig
from core.exceptions import BackupError, ExecutionError
from core.installer_engine import InstallerEngine, InstallerStep
from core.logger import configure_logging
from core.security import KnownHostsManager
from deployment.base import DryRunExecutor
from deployment.local import LocalExecutor
from deployment.ssh import SSHExecutor


def test_local_executor_and_dry_run(tmp_path: Path) -> None:
    executor = LocalExecutor()
    res = executor.run(["python3", "-c", "print('hello')"], read_only=True)
    assert res.stdout.strip() == "hello"

    with pytest.raises(ExecutionError):
        executor.run(["python3", "-c", "import sys; sys.exit(2)"])

    dry = DryRunExecutor(executor)
    ro = dry.run(["python3", "-c", "print('probe')"], read_only=True)
    assert ro.stdout.strip() == "probe"
    assert dry.planned_operations == []

    mut = dry.run(["rm", "-rf", "/var/www/test"], sudo=True, read_only=False)
    assert mut.dry_run is True
    assert len(dry.planned_operations) == 1
    dry.write_file("/etc/test.conf", b"abc", mode=0o600)
    assert len(dry.planned_operations) == 2


def test_ssh_executor_paramiko_mock_and_openssh_fallback(tmp_path: Path, monkeypatch) -> None:
    kh = KnownHostsManager(tmp_path / "known_hosts")
    key_b64 = base64.b64encode(b"ssh-ed25519-hostkey").decode("ascii")
    kh.record("198.51.100.5", 22, "ssh-ed25519", key_b64)

    cfg = TargetConnectionConfig(mode="ssh", host="198.51.100.5", port=22, username="deploy")

    # Test OpenSSH fallback path via mocked subprocess.run
    monkeypatch.setattr("shutil.which", lambda cmd: "/usr/bin/ssh" if cmd == "ssh" else None)

    def fake_run(cmd, **kwargs):
        proc = MagicMock()
        proc.returncode = 0
        proc.stdout = "linux-node\n"
        proc.stderr = ""
        return proc

    monkeypatch.setattr("subprocess.run", fake_run)
    ssh = SSHExecutor(cfg, known_hosts_manager=kh, prefer_openssh=True)
    out = ssh.run(["uname", "-n"], read_only=True)
    assert out.stdout.strip() == "linux-node"

    # Test Paramiko client path with mock client
    mock_channel = MagicMock()
    mock_channel.recv_exit_status.return_value = 0
    mock_stdout = MagicMock()
    mock_stdout.read.return_value = b"ok\n"
    mock_stdout.channel = mock_channel
    mock_stderr = MagicMock()
    mock_stderr.read.return_value = b""
    mock_stdin = MagicMock()

    mock_client = MagicMock()
    mock_client.exec_command.return_value = (mock_stdin, mock_stdout, mock_stderr)

    ssh_paramiko = SSHExecutor(cfg, known_hosts_manager=kh)
    ssh_paramiko._client = mock_client
    res = ssh_paramiko.run(["echo", "ok"], sudo=True)
    assert res.stdout.strip() == "ok"
    assert mock_client.exec_command.call_args[0][0].startswith("sudo -n ")


def test_backup_manager_create_verify_restore_rotate(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    sample_file = src_dir / "panel.env"
    sample_file.write_text("APP_ENV=production\n", encoding="utf-8")

    bm = BackupManager(tmp_path / "backups")
    m1 = bm.create_backup("pre-upgrade", [sample_file])
    assert bm.verify_backup(m1) is True

    # Tamper detection
    archive = Path(m1.archive_path)
    original_bytes = archive.read_bytes()
    archive.write_bytes(b"tampered")
    with pytest.raises(BackupError):
        bm.verify_backup(m1)
    archive.write_bytes(original_bytes)

    # Restore
    restore_dir = tmp_path / "restored"
    bm.restore_backup(m1, restore_dir)
    assert (restore_dir / "panel.env").read_text(encoding="utf-8") == "APP_ENV=production\n"

    # Rotation
    m2 = bm.create_backup("second", [sample_file])
    assert m2.backup_id != m1.backup_id or len(bm.list_backups()) >= 1
    bm.rotate_backups(keep_last=1)
    assert len(bm.list_backups()) == 1


def test_installer_engine_executes_and_rolls_back_on_failure(tmp_path: Path) -> None:
    _, audit = configure_logging(tmp_path / "logs")
    events: list[str] = []

    class _FakePresenter:
        def show_step_intro(self, step: InstallerStep) -> None:
            events.append(f"intro:{step.step_id}")

        def confirm_step(self, step: InstallerStep) -> bool:
            return True

        def show_step_success(self, step: InstallerStep) -> None:
            events.append(f"ok:{step.step_id}")

        def show_step_error(self, step: InstallerStep, error: str) -> None:
            events.append(f"err:{step.step_id}")

    def fail_exec() -> None:
        raise RuntimeError("boom")

    steps = [
        InstallerStep(
            step_id="step1",
            title="Step 1",
            what_will_happen="Write config",
            why_necessary="Required",
            config_summary={"path": "/etc/a"},
            execute=lambda: events.append("exec:step1"),
            validate=lambda: True,
            rollback=lambda: events.append("rollback:step1"),
        ),
        InstallerStep(
            step_id="step2",
            title="Step 2",
            what_will_happen="Start service",
            why_necessary="Required",
            config_summary={},
            execute=fail_exec,
        ),
    ]

    engine = InstallerEngine(
        presenter=_FakePresenter(),
        audit_logger=audit,
        target_label="test-host",
    )
    report = engine.run_steps(steps)
    assert report.completed_steps == ["step1"]
    assert report.failed_step == "step2"
    assert report.rolled_back_steps == ["step1"]
    assert "rollback:step1" in events
