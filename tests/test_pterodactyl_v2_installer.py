"""Tests for independent Pterodactyl Panel v2.0 installer and v1->v2 migration."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError as PydanticValidationError

from core.compatibility import CompatibilityEngine
from core.exceptions import CompatibilityError
from core.installer_engine import InstallerEngine, InstallerStep
from core.logger import configure_logging
from core.scanner import parse_probe_output
from deployment.base import CommandExecutor, CommandResult, DryRunExecutor
from pterodactyl.v2.installer import PterodactylV2Installer
from pterodactyl.v2.models import (
    PterodactylV2InstallConfig,
    V2AdminUserConfig,
    V2DatabaseConfig,
)
from tests.test_scanner_and_compatibility import UBUNTU_24_PROBE

MATRIX_PATH = Path(__file__).resolve().parent.parent / "configs" / "compatibility.yaml"


class _MockV2Executor(CommandExecutor):
    is_local = False

    def __init__(self, *, existing_files: set[str] | None = None, v1_version: str = "1.12.0") -> None:
        self.commands: list[list[str]] = []
        self.writes: dict[str, bytes] = {}
        self.existing_files = existing_files or set()
        self.v1_version = v1_version

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        if len(cmd) >= 3 and cmd[0] == "tar" and cmd[1] == "-czf":
            self.existing_files.add(cmd[2])
        if cmd[0] == "grep" and any("config/app.php" in item for item in cmd):
            return CommandResult(command=cmd, exit_code=0, stdout=f"'version' => '{self.v1_version}',", stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="Laravel Framework 13.0.0", stderr="")

    def read_file(self, remote_path: str) -> str:
        return self.writes.get(remote_path, b"").decode("utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        self.writes[remote_path] = content

    def file_exists(self, remote_path: str) -> bool:
        return remote_path in self.existing_files or remote_path in self.writes

    def target_label(self) -> str:
        return "root@203.0.113.20:22"


class _AutoApprovePresenter:
    def show_step_intro(self, step: InstallerStep) -> None:
        pass

    def confirm_step(self, step: InstallerStep) -> bool:
        return True

    def show_step_success(self, step: InstallerStep) -> None:
        pass

    def show_step_error(self, step: InstallerStep, error: str) -> None:
        pass


def _sample_v2_config(
    profile: str = "standard",
    *,
    php_version: str = "8.3",
    install_dir: str = "/var/www/pterodactyl",
    migrate_from_v1_dir: str | None = None,
) -> PterodactylV2InstallConfig:
    return PterodactylV2InstallConfig(
        profile=profile,  # type: ignore[arg-type]
        version="v2.0.0",
        domain="v2.example.com",
        php_version=php_version,  # type: ignore[arg-type]
        install_dir=install_dir,
        migrate_from_v1_dir=migrate_from_v1_dir,
        ssl_mode="letsencrypt",
        ssl_email="admin@example.com",
        database=V2DatabaseConfig(password=SecretStr("V2DbPass#99")),
        admin=V2AdminUserConfig(
            email="admin@example.com",
            username="v2admin",
            password=SecretStr("V2AdminPass#99"),
        ),
    )


def test_pterodactyl_v2_native_ubuntu_with_php84_and_intl(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "v2-ubuntu").model_copy(
        update={"php_version": None, "mariadb_version": None}
    )
    raw_exec = _MockV2Executor()
    installer = PterodactylV2Installer(raw_exec, CompatibilityEngine(MATRIX_PATH))
    cfg = _sample_v2_config("standard", php_version="8.4")

    steps = installer.build_steps(report, cfg)
    _, audit = configure_logging(tmp_path / "logs")
    outcome = InstallerEngine(
        presenter=_AutoApprovePresenter(),
        audit_logger=audit,
        target_label=raw_exec.target_label(),
    ).run_steps(steps)

    assert outcome.failed_step is None
    assert any("php8.4-intl" in arg for cmd in raw_exec.commands for arg in cmd)
    nginx_conf = raw_exec.writes["/etc/nginx/sites-available/pterodactyl.conf"].decode("utf-8")
    assert "/run/php/php8.4-fpm.sock" in nginx_conf


def test_pterodactyl_v2_docker_on_rocky9_and_native_blocked(tmp_path: Path) -> None:
    rocky_report = parse_probe_output(UBUNTU_24_PROBE, "rocky9").model_copy(
        update={"os_id": "rocky", "os_name": "Rocky Linux", "os_version": "9.4", "os_pretty": "Rocky Linux 9.4"}
    )
    raw_exec = _MockV2Executor()
    installer = PterodactylV2Installer(raw_exec, CompatibilityEngine(MATRIX_PATH))

    with pytest.raises(CompatibilityError):
        installer.build_steps(rocky_report, _sample_v2_config("standard"))

    docker_steps = installer.build_steps(rocky_report, _sample_v2_config("docker"))
    _, audit = configure_logging(tmp_path / "logs")
    outcome = InstallerEngine(
        presenter=_AutoApprovePresenter(),
        audit_logger=audit,
        target_label=raw_exec.target_label(),
    ).run_steps(docker_steps)
    assert outcome.failed_step is None
    compose_txt = raw_exec.writes["/var/www/pterodactyl/docker-compose.yml"].decode("utf-8")
    assert "ghcr.io/pterodactyl/panel:v2.0.0" in compose_txt
    assert "v2_panel_var:/app/var/" in compose_txt


def test_pterodactyl_v2_model_guards_and_compatibility_blocks() -> None:
    with pytest.raises(PydanticValidationError):
        PterodactylV2InstallConfig(
            version="v1.12.0",
            domain="v2.example.com",
            database=V2DatabaseConfig(password=SecretStr("x")),
            admin=V2AdminUserConfig(email="a@example.com", username="adm", password=SecretStr("y")),
        )

    # Disallow in-place upgrade in same directory
    with pytest.raises(PydanticValidationError):
        _sample_v2_config(install_dir="/var/www/pterodactyl", migrate_from_v1_dir="/var/www/pterodactyl")

    # Block PHP 8.2 & MariaDB 10.6
    bad_report = parse_probe_output(UBUNTU_24_PROBE, "old").model_copy(
        update={"php_version": "8.2.20", "mariadb_version": "10.6.15"}
    )
    installer = PterodactylV2Installer(_MockV2Executor(), CompatibilityEngine(MATRIX_PATH))
    with pytest.raises(CompatibilityError):
        installer.build_steps(bad_report, _sample_v2_config())


def test_pterodactyl_v2_parallel_migration_from_v1(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "migrate-node")
    compat = CompatibilityEngine(MATRIX_PATH)

    # Reject v1.11.11 (< v1.12.0)
    old_exec = _MockV2Executor(existing_files={"/var/www/pterodactyl/artisan"}, v1_version="1.11.11")
    with pytest.raises(CompatibilityError):
        PterodactylV2Installer(old_exec, compat).build_steps(
            report,
            _sample_v2_config(install_dir="/var/www/pterodactyl-v2", migrate_from_v1_dir="/var/www/pterodactyl"),
        )

    # Accept v1.12.0 and migrate into parallel directory
    ok_exec = _MockV2Executor(existing_files={"/var/www/pterodactyl/artisan"}, v1_version="1.12.0")
    dry_exec = DryRunExecutor(ok_exec)
    steps = PterodactylV2Installer(dry_exec, compat).build_steps(
        report,
        _sample_v2_config(install_dir="/var/www/pterodactyl-v2", migrate_from_v1_dir="/var/www/pterodactyl"),
    )
    assert [s.step_id for s in steps] == [
        "v2_migrate_backup_v1",
        "v2_migrate_deps",
        "v2_migrate_deploy_parallel",
        "v2_migrate_cutover",
        "v2_migrate_validate",
    ]
    _, audit = configure_logging(tmp_path / "logs")
    outcome = InstallerEngine(
        presenter=_AutoApprovePresenter(),
        audit_logger=audit,
        target_label=dry_exec.target_label(),
        dry_run=True,
    ).run_steps(steps)
    assert outcome.failed_step is None
    joined = "\n".join(dry_exec.planned_operations)
    assert "mariadb-dump" in joined
    assert "V2DbPass#99" not in joined
