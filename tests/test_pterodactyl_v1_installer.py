"""Tests for isolated Pterodactyl Panel v1 installer (Native, Docker, Dry-Run, Compatibility)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

from core.compatibility import CompatibilityEngine
from core.exceptions import CompatibilityError
from core.installer_engine import InstallerEngine, InstallerStep
from core.logger import configure_logging
from core.scanner import parse_probe_output
from deployment.base import CommandExecutor, CommandResult, DryRunExecutor
from pterodactyl.v1.installer import PterodactylV1Installer
from pterodactyl.v1.models import AdminUserConfig, DatabaseConfig, PterodactylV1InstallConfig, SmtpConfig
from tests.test_scanner_and_compatibility import UBUNTU_24_PROBE

MATRIX_PATH = Path(__file__).resolve().parent.parent / "configs" / "compatibility.yaml"


class _MockTargetExecutor(CommandExecutor):
    is_local = False

    def __init__(self, *, existing_files: set[str] | None = None) -> None:
        self.commands: list[list[str]] = []
        self.writes: dict[str, bytes] = {}
        self.existing_files = existing_files or set()

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        if len(cmd) >= 3 and cmd[0] == "tar" and cmd[1] == "-czf":
            self.existing_files.add(cmd[2])
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return self.writes.get(remote_path, b"").decode("utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        self.writes[remote_path] = content

    def file_exists(self, remote_path: str) -> bool:
        return remote_path in self.existing_files or remote_path in self.writes

    def target_label(self) -> str:
        return "root@203.0.113.10:22"


class _AutoApprovePresenter:
    def show_step_intro(self, step: InstallerStep) -> None:
        pass

    def confirm_step(self, step: InstallerStep) -> bool:
        return True

    def show_step_success(self, step: InstallerStep) -> None:
        pass

    def show_step_error(self, step: InstallerStep, error: str) -> None:
        pass


def _sample_v1_config(profile: str = "standard", *, smtp: bool = False) -> PterodactylV1InstallConfig:
    return PterodactylV1InstallConfig(
        profile=profile,  # type: ignore[arg-type]
        version="v1.12.0",
        domain="panel.example.com",
        timezone="UTC",
        php_version="8.3",
        ssl_mode="letsencrypt",
        ssl_email="admin@example.com",
        database=DatabaseConfig(password=SecretStr("DbSecretPass#99")),
        admin=AdminUserConfig(
            email="admin@example.com",
            username="ptero_admin",
            password=SecretStr("AdminSecretPass#99"),
        ),
        smtp=SmtpConfig(
            enabled=smtp,
            host="smtp.example.com",
            port=587,
            username="mailer",
            password=SecretStr("SmtpSecret#99") if smtp else None,
            from_address="noreply@example.com",
        ),
    )


def test_pterodactyl_v1_native_ubuntu_full_workflow(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "root@203.0.113.10:22")
    raw_exec = _MockTargetExecutor(existing_files={"/var/www/pterodactyl/.env"})
    compat = CompatibilityEngine(MATRIX_PATH)
    installer = PterodactylV1Installer(raw_exec, compat)

    cfg = _sample_v1_config("remote", smtp=True)
    steps = installer.build_steps(report, cfg)
    step_ids = [s.step_id for s in steps]
    assert step_ids[0] == "v1_backup_existing"
    assert "v1_queue_and_cron" in step_ids
    assert "v1_validate" in step_ids

    _, audit = configure_logging(tmp_path / "logs")
    engine = InstallerEngine(
        presenter=_AutoApprovePresenter(),
        audit_logger=audit,
        target_label=raw_exec.target_label(),
        require_confirmation=True,
    )
    outcome = engine.run_steps(steps)
    assert outcome.failed_step is None
    assert outcome.completed_steps == step_ids

    # Check rendered pteroq.service & nginx HTTPS config
    pteroq_unit = raw_exec.writes["/etc/systemd/system/pteroq.service"].decode("utf-8")
    assert "After=redis-server.service" in pteroq_unit
    assert "User=www-data" in pteroq_unit

    nginx_conf = raw_exec.writes["/etc/nginx/sites-available/pterodactyl.conf"].decode("utf-8")
    assert "ssl_certificate /etc/letsencrypt/live/panel.example.com/fullchain.pem;" in nginx_conf
    assert "/run/php/php8.3-fpm.sock" in nginx_conf

    # Verify mail command ran when smtp=True
    assert any("p:environment:mail" in cmd for cmd in raw_exec.commands)


def test_pterodactyl_v1_rhel_layout_and_dry_run_redaction(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "rhel-node").model_copy(
        update={
            "os_id": "rocky",
            "os_name": "Rocky Linux",
            "os_version": "9.4",
            "os_pretty": "Rocky Linux 9.4",
            "php_version": None,
            "mariadb_version": None,
        }
    )
    raw_exec = _MockTargetExecutor()
    dry_exec = DryRunExecutor(raw_exec)
    compat = CompatibilityEngine(MATRIX_PATH)
    installer = PterodactylV1Installer(dry_exec, compat)

    cfg = _sample_v1_config("standard", smtp=False)
    steps = installer.build_steps(report, cfg)
    _, audit = configure_logging(tmp_path / "logs")
    engine = InstallerEngine(
        presenter=_AutoApprovePresenter(),
        audit_logger=audit,
        target_label=dry_exec.target_label(),
        dry_run=True,
    )
    outcome = engine.run_steps(steps)
    assert outcome.failed_step is None
    assert len(raw_exec.writes) == 0  # DryRunExecutor blocked all writes
    assert len(dry_exec.planned_operations) > 0
    joined_ops = "\n".join(dry_exec.planned_operations)
    assert "DbSecretPass#99" not in joined_ops
    assert "AdminSecretPass#99" not in joined_ops


def test_pterodactyl_v1_docker_workflow(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "docker-host")
    raw_exec = _MockTargetExecutor()
    compat = CompatibilityEngine(MATRIX_PATH)
    installer = PterodactylV1Installer(raw_exec, compat)

    cfg = _sample_v1_config("docker")
    steps = installer.build_steps(report, cfg)
    assert [s.step_id for s in steps] == [
        "v1_docker_engine",
        "v1_docker_compose_up",
        "v1_docker_init",
        "v1_docker_validate",
    ]
    _, audit = configure_logging(tmp_path / "logs")
    outcome = InstallerEngine(
        presenter=_AutoApprovePresenter(),
        audit_logger=audit,
        target_label=raw_exec.target_label(),
    ).run_steps(steps)
    assert outcome.failed_step is None
    compose_txt = raw_exec.writes["/var/www/pterodactyl/docker-compose.yml"].decode("utf-8")
    assert "ghcr.io/pterodactyl/panel:v1.12.0" in compose_txt
    assert "mariadb:10.11" in compose_txt


def test_pterodactyl_v1_blocks_incompatible_target() -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "bad-host").model_copy(
        update={"os_id": "ubuntu", "os_version": "18.04", "os_pretty": "Ubuntu 18.04 LTS"}
    )
    installer = PterodactylV1Installer(_MockTargetExecutor(), CompatibilityEngine(MATRIX_PATH))
    with pytest.raises(CompatibilityError):
        installer.build_steps(report, _sample_v1_config())
