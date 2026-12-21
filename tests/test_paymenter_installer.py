"""Tests for Paymenter deployment: models, versions, native/Docker, dry-run, compatibility."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import yaml
from pydantic import SecretStr, ValidationError as PydanticValidationError

from core.compatibility import CompatibilityEngine
from core.exceptions import CompatibilityError, ValidationError
from core.installer_engine import InstallerEngine, InstallerStep
from core.logger import configure_logging
from core.scanner import parse_probe_output
from core.security import GLOBAL_SECRET_REGISTRY
from deployment.base import CommandExecutor, CommandResult, DryRunExecutor
from paymenter.installer import PaymenterInstaller
from paymenter.models import (
    PaymenterAdminConfig,
    PaymenterDatabaseConfig,
    PaymenterInstallConfig,
    PaymenterPterodactylIntegrationConfig,
    PaymenterSmtpConfig,
)
from paymenter.version_manager import (
    PaymenterVersionManager,
    download_url_for_version,
    normalize_paymenter_version,
    paymenter_supports_pterodactyl_v2,
)
from tests.test_scanner_and_compatibility import UBUNTU_24_PROBE

MATRIX_PATH = Path(__file__).resolve().parent.parent / "configs" / "compatibility.yaml"
ROOT_DIR = Path(__file__).resolve().parent.parent

DB_PASSWORD = "DbPass#42!"
ADMIN_PASSWORD = "AdminPass#123!"
SMTP_PASSWORD = "SmtpPass#77!"


class _MockPaymenterExecutor(CommandExecutor):
    is_local = False

    def __init__(
        self,
        *,
        existing_files: set[str] | None = None,
        stdout_by_token: dict[str, str] | None = None,
    ) -> None:
        self.commands: list[list[str]] = []
        self.stdins: list[tuple[list[str], str]] = []
        self.writes: dict[str, bytes] = {}
        self.existing_files = set(existing_files or ())
        self.stdout_by_token = stdout_by_token or {}
        self.fail_tokens: dict[str, int] = {}

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        if stdin_data is not None:
            self.stdins.append((cmd, stdin_data))
        if len(cmd) >= 3 and cmd[0] == "tar" and cmd[1] == "-czf":
            self.existing_files.add(cmd[2])
        joined = " ".join(cmd)
        for token, exit_code in self.fail_tokens.items():
            if token in joined:
                return CommandResult(command=cmd, exit_code=exit_code, stdout="", stderr="failed")
        for token, stdout in self.stdout_by_token.items():
            if token in joined:
                return CommandResult(command=cmd, exit_code=0, stdout=stdout, stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return self.writes.get(remote_path, b"").decode("utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        self.writes[remote_path] = content
        self.existing_files.add(remote_path)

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


def _native_config(**overrides) -> PaymenterInstallConfig:
    base = {
        "profile": "standard",
        "version": "v1.6.1",
        "domain": "billing.example.com",
        "company_name": "Nebula Billing",
        "timezone": "Europe/Madrid",
        "ssl_mode": "letsencrypt",
        "ssl_email": "ops@example.com",
        "database": PaymenterDatabaseConfig(password=SecretStr(DB_PASSWORD)),
        "admin": PaymenterAdminConfig(
            first_name="Ada",
            last_name="Lovelace",
            email="admin@example.com",
            password=SecretStr(ADMIN_PASSWORD),
        ),
        "smtp": PaymenterSmtpConfig(
            enabled=True,
            host="smtp.example.com",
            username="mailer",
            password=SecretStr(SMTP_PASSWORD),
            from_address="billing@example.com",
        ),
    }
    base.update(overrides)
    return PaymenterInstallConfig(**base)  # type: ignore[arg-type]


def _run(executor: CommandExecutor, steps: list[InstallerStep], tmp_path: Path, *, dry_run: bool = False):
    _, audit = configure_logging(tmp_path / "logs")
    engine = InstallerEngine(
        presenter=_AutoApprovePresenter(),
        audit_logger=audit,
        target_label=executor.target_label(),
        dry_run=dry_run,
    )
    return engine.run_steps(steps)


def _all_args(commands: list[list[str]]) -> list[str]:
    return [arg for cmd in commands for arg in cmd]


def test_paymenter_native_ubuntu_workflow_and_secret_safety(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "paymenter-native")
    executor = _MockPaymenterExecutor()
    installer = PaymenterInstaller(executor, CompatibilityEngine(MATRIX_PATH))
    config = _native_config()

    steps = installer.build_steps(report, config)
    assert [s.step_id for s in steps] == [
        "paymenter_dependencies",
        "paymenter_database",
        "paymenter_download",
        "paymenter_env_and_migrate",
        "paymenter_init",
        "paymenter_admin_user",
        "paymenter_queue_and_cron",
        "paymenter_webserver_ssl",
        "paymenter_validate",
    ]
    outcome = _run(executor, steps, tmp_path)
    assert outcome.failed_step is None
    assert len(outcome.completed_steps) == len(steps)

    all_args = _all_args(executor.commands)
    flat = "\n".join(all_args)
    # Credentials must never appear in process argv / planned commands.
    for secret in (DB_PASSWORD, ADMIN_PASSWORD, SMTP_PASSWORD):
        assert all(secret not in arg for arg in all_args)
        assert secret not in GLOBAL_SECRET_REGISTRY.redact(f"leaked {secret}")

    # Official PHP 8.3 property list includes intl + redis.
    assert any("php8.3-intl" in arg for arg in all_args)
    assert any("php8.3-redis" in arg for arg in all_args)
    assert "composer install --no-dev --optimize-autoloader" in flat
    assert download_url_for_version("v1.6.1") in flat

    env_text = executor.writes["/var/www/paymenter/.env"].decode("utf-8")
    assert "APP_ENV=production" in env_text
    assert "APP_URL='https://billing.example.com'" in env_text
    assert "APP_NAME='Nebula Billing'" in env_text
    assert "APP_TIMEZONE='Europe/Madrid'" in env_text
    assert "DB_CONNECTION=mariadb" in env_text
    assert "DB_DATABASE=paymenter" in env_text
    assert "DB_USERNAME=paymenter" in env_text
    assert f"DB_PASSWORD='{DB_PASSWORD}'" in env_text
    assert "CACHE_STORE=redis" in env_text
    assert "QUEUE_CONNECTION=redis" in env_text
    assert "REDIS_CLIENT=phpredis" in env_text
    assert f"MAIL_PASSWORD='{SMTP_PASSWORD}'" in env_text
    assert "APP_KEY=\n" in env_text

    # Laravel init commands executed as the web-server user (www-data on Ubuntu).
    assert any(
        cmd[:7] == ["runuser", "-u", "www-data", "--", "php", "/var/www/paymenter/artisan", "key:generate"]
        for cmd in executor.commands
    )
    assert any("storage:link" in cmd for cmd in executor.commands)
    assert any(
        "runuser" in cmd and "migrate" in cmd and "--seed" in cmd and "--force" in cmd
        for cmd in executor.commands
    )
    init_cmd = next(cmd for cmd in executor.commands if "app:init" in cmd)
    assert init_cmd[-2:] == ["Nebula Billing", "https://billing.example.com"]

    # Admin creation receives the password only over STDIN.
    admin_cmd, admin_stdin = next(
        (cmd, data) for cmd, data in executor.stdins if "app:user:create" in " ".join(cmd)
    )
    assert admin_cmd[0] == "runuser" and "www-data" in admin_cmd
    payload = json.loads(admin_stdin)
    assert payload["password"] == ADMIN_PASSWORD
    assert payload["email"] == "admin@example.com"

    service = executor.writes["/etc/systemd/system/paymenter.service"].decode("utf-8")
    assert "User=www-data" in service
    assert "ExecStart=/usr/bin/php /var/www/paymenter/artisan queue:work" in service
    assert "Restart=always" in service
    assert any("systemctl" in cmd and "enable" in cmd and "paymenter.service" in cmd for cmd in executor.commands)

    cron_cmds = [cmd for cmd in executor.commands if cmd[0] == "sh" and "crontab" in " ".join(cmd)]
    assert cron_cmds
    assert "* * * * * php /var/www/paymenter/artisan schedule:run >> /dev/null 2>&1" in cron_cmds[0][2]
    assert "crontab -u www-data" in cron_cmds[0][2]

    nginx_conf = executor.writes["/etc/nginx/sites-available/paymenter.conf"].decode("utf-8")
    assert "listen 443 ssl http2;" in nginx_conf
    assert "fastcgi_pass unix:/run/php/php8.3-fpm.sock;" in nginx_conf
    assert "root /var/www/paymenter/public;" in nginx_conf
    assert any("certbot" in cmd for cmd in executor.commands)

    # Final validation runs nginx -t, systemd check, and artisan --version.
    assert any(cmd[:2] == ["nginx", "-t"] for cmd in executor.commands)
    assert any(cmd[:4] == ["systemctl", "is-active", "--quiet", "paymenter.service"] for cmd in executor.commands)
    assert any("--version" in cmd and "/var/www/paymenter/artisan" in " ".join(cmd) for cmd in executor.commands)


def test_paymenter_docker_on_fedora_and_native_blocked(tmp_path: Path) -> None:
    fedora_report = parse_probe_output(UBUNTU_24_PROBE, "fedora-paymenter").model_copy(
        update={"os_id": "fedora", "os_name": "Fedora Linux", "os_version": "41", "os_pretty": "Fedora Linux 41"}
    )
    executor = _MockPaymenterExecutor()
    installer = PaymenterInstaller(executor, CompatibilityEngine(MATRIX_PATH))
    native_cfg = _native_config()

    with pytest.raises(CompatibilityError):
        installer.build_steps(fedora_report, native_cfg)

    docker_cfg = _native_config(profile="docker", ssl_mode="none", version="v1.6.1")
    steps = installer.build_steps(fedora_report, docker_cfg)
    assert [s.step_id for s in steps] == [
        "paymenter_docker_engine",
        "paymenter_docker_compose_up",
        "paymenter_docker_init",
        "paymenter_docker_validate",
    ]
    outcome = _run(executor, steps, tmp_path)
    assert outcome.failed_step is None

    compose = executor.writes["/var/www/paymenter/docker-compose.yml"].decode("utf-8")
    parsed = yaml.safe_load(compose)
    assert parsed["services"]["database"]["image"] == "mariadb:lts"
    assert parsed["services"]["cache"]["image"] == "redis:alpine"
    assert parsed["services"]["paymenter"]["image"] == "ghcr.io/paymenter/paymenter:latest"
    assert parsed["services"]["asset-builder"]["image"] == "node:22-alpine"
    assert parsed["services"]["asset-builder"]["profiles"] == ["build"]
    assert parsed["services"]["paymenter"]["environment"]["PAYMENTER_SKIP_DEFAULT"] == "false"
    assert parsed["services"]["paymenter"]["environment"]["DB_DATABASE"] == "paymenter"
    assert "./themes:/app/themes" in parsed["services"]["paymenter"]["volumes"]
    assert "./extensions:/app/extensions" in parsed["services"]["paymenter"]["volumes"]

    all_args = _all_args(executor.commands)
    for secret in (DB_PASSWORD, ADMIN_PASSWORD, SMTP_PASSWORD):
        assert all(secret not in arg for arg in all_args)
    assert any("exec -T paymenter php artisan migrate" in " ".join(cmd) for cmd in executor.commands)
    assert any("app:init" in cmd for cmd in executor.commands)
    assert any(
        "-r" in cmd and "app:user:create" in " ".join(cmd) for cmd in executor.commands
    )
    assert any(cmd[0] == "docker" and "ps" in cmd for cmd in executor.commands)


def test_paymenter_dry_run_redacts_secrets(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "paymenter-dry")
    inner = _MockPaymenterExecutor()
    dry = DryRunExecutor(inner)
    installer = PaymenterInstaller(dry, CompatibilityEngine(MATRIX_PATH))
    steps = installer.build_steps(report, _native_config())
    outcome = _run(dry, steps, tmp_path, dry_run=True)

    assert outcome.failed_step is None
    assert len(outcome.completed_steps) == len(steps)
    planned = "\n".join(dry.planned_operations)
    assert "[DRY-RUN]" in planned
    assert "paymenter.tar.gz" in planned
    assert "app:user:create" in planned
    for secret in (DB_PASSWORD, ADMIN_PASSWORD, SMTP_PASSWORD):
        assert secret not in planned
    # Inner executor received only read-only probes, never mutating commands.
    mutating_inner = [
        cmd
        for cmd in inner.commands
        if cmd[0] not in ("nginx", "systemctl") or "is-active" not in cmd
    ]
    assert all("migrate" not in " ".join(cmd) for cmd in mutating_inner)


def test_paymenter_existing_installation_backup_and_rollback(tmp_path: Path) -> None:
    report = parse_probe_output(UBUNTU_24_PROBE, "paymenter-existing").model_copy(
        update={"existing_paymenter": True}
    )
    executor = _MockPaymenterExecutor(existing_files={"/var/www/paymenter/.env"})
    steps = PaymenterInstaller(executor, CompatibilityEngine(MATRIX_PATH)).build_steps(
        report, _native_config()
    )
    assert steps[0].step_id == "paymenter_backup_existing"
    assert steps[0].destructive is True
    outcome = _run(executor, steps, tmp_path)
    assert outcome.failed_step is None

    backup_cmd = next(cmd for cmd in executor.commands if cmd[:2] == ["tar", "-czf"])
    archive = backup_cmd[2]
    assert archive.startswith("/var/backups/paymenter-")
    assert backup_cmd[3:] == ["-C", "/var/www/paymenter", "."]

    download_step = next(s for s in steps if s.step_id == "paymenter_download")
    assert download_step.rollback is not None
    download_step.rollback()
    assert ["tar", "-xzf", archive, "-C", "/var/www/paymenter"] in executor.commands


def test_paymenter_model_guards_and_compatibility_blocks(tmp_path: Path) -> None:
    # Invalid API key prefix/URL
    with pytest.raises(PydanticValidationError):
        PaymenterPterodactylIntegrationConfig(
            panel_version="v2",
            panel_url="https://panel.example.com",
            api_key=SecretStr("invalid-key"),
        )
    with pytest.raises(PydanticValidationError):
        PaymenterPterodactylIntegrationConfig(
            panel_version="v1",
            panel_url="ftp://panel.example.com",
            api_key=SecretStr("ptla_validkey12345"),
        )

    # Panel v2 integration requires Paymenter >= v1.6.0
    with pytest.raises(PydanticValidationError):
        _native_config(
            version="v1.5.9",
            pterodactyl=PaymenterPterodactylIntegrationConfig(
                panel_version="v2",
                panel_url="https://panel.example.com",
                api_key=SecretStr("ptla_validkey12345"),
            ),
        )
    ok_v160 = _native_config(
        version="v1.6.0",
        pterodactyl=PaymenterPterodactylIntegrationConfig(
            panel_version="v2",
            panel_url="https://panel.example.com",
            api_key=SecretStr("ptla_validkey12345"),
        ),
    )
    assert ok_v160.supports_pterodactyl_v2 is True
    assert ok_v160.pterodactyl is not None

    # Official Docker compose only exposes HTTP port 80.
    with pytest.raises(PydanticValidationError):
        _native_config(profile="docker", ssl_mode="letsencrypt")
    assert _native_config(profile="docker", ssl_mode="none").deployment_mode == "docker"

    # Old PHP / MariaDB block native install on the paymenter compatibility target.
    bad_report = parse_probe_output(UBUNTU_24_PROBE, "old-db").model_copy(
        update={"php_version": "8.2.20", "mariadb_version": "10.6.18"}
    )
    installer = PaymenterInstaller(_MockPaymenterExecutor(), CompatibilityEngine(MATRIX_PATH))
    with pytest.raises(CompatibilityError) as exc_info:
        installer.build_steps(bad_report, _native_config())
    assert "PHP" in str(exc_info.value) and "MariaDB" in str(exc_info.value)

    # Version parsing / download URL contract.
    assert normalize_paymenter_version("1.6.1") == "v1.6.1"
    with pytest.raises(ValidationError):
        normalize_paymenter_version("latest")
    assert paymenter_supports_pterodactyl_v2("v1.6.0") is True
    assert paymenter_supports_pterodactyl_v2("v1.5.9") is False
    assert (
        download_url_for_version("v1.6.1")
        == "https://github.com/Paymenter/Paymenter/releases/download/v1.6.1/paymenter.tar.gz"
    )


def test_paymenter_version_manager_live_and_fallback() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/Paymenter/Paymenter/releases"
        return httpx.Response(
            200,
            json=[
                {"tag_name": "v1.7.0", "published_at": "2027-01-15T10:00:00Z", "prerelease": False, "draft": False},
                {"tag_name": "v1.8.0-beta.1", "published_at": "2027-02-01T10:00:00Z", "prerelease": True, "draft": False},
            ],
        )

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    live = PaymenterVersionManager(http_client=client).get_latest_release(fetch_remote=True)
    assert live.version == "v1.7.0"
    assert live.source == "github-api-live"
    assert live.release_date == "2027-01-15"
    assert live.supports_pterodactyl_v2 is True

    offline = PaymenterVersionManager().get_latest_release(fetch_remote=False)
    assert offline.version == "v1.6.1"
    assert offline.source == "verified-baseline"
    assert offline.supports_pterodactyl_v2 is True

    def _failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    failing_client = httpx.Client(transport=httpx.MockTransport(_failing))
    fallback = PaymenterVersionManager(http_client=failing_client).get_latest_release(fetch_remote=True)
    assert fallback.version == "v1.6.1"
    assert fallback.source == "verified-baseline"


def test_paymenter_i18n_parity_and_matrix_baseline() -> None:
    en = yaml.safe_load((ROOT_DIR / "resources" / "languages" / "en.yaml").read_text(encoding="utf-8"))
    es = yaml.safe_load((ROOT_DIR / "resources" / "languages" / "es.yaml").read_text(encoding="utf-8"))

    def _flatten(data: dict[str, object], prefix: str = "") -> set[str]:
        keys: set[str] = set()
        for key, value in data.items():
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                keys |= _flatten(value, path)
            else:
                keys.add(path)
        return keys

    assert _flatten(en) == _flatten(es)
    assert "paymenter.install_success" in _flatten(en)
    assert "paymenter.pterodactyl_confirm" in _flatten(es)

    matrix = yaml.safe_load(MATRIX_PATH.read_text(encoding="utf-8"))
    assert matrix["targets"]["paymenter"]["latest_known_release"] == "1.6.1"
