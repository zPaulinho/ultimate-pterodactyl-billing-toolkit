"""Paymenter billing & storefront installation workflow (native and Docker)."""

from __future__ import annotations

import json
import secrets
import shlex
from datetime import datetime, timezone

import httpx

from core.compatibility import CompatibilityEngine
from core.dependency_manager import DependencyManager
from core.exceptions import CompatibilityError, HostingDeployerError
from core.installer_engine import InstallerStep
from core.scanner import SystemScanReport
from core.security import GLOBAL_SECRET_REGISTRY
from deployment.base import CommandExecutor
from infrastructure.docker.manager import DockerManager
from infrastructure.mariadb.manager import MariaDBManager
from infrastructure.nginx.manager import NginxManager
from infrastructure.redis.manager import RedisManager
from infrastructure.ssl.manager import SSLManager
from paymenter.integration import PaymenterIntegrationManager
from paymenter.models import PaymenterInstallConfig
from paymenter.templates import (
    render_docker_compose_paymenter,
    render_nginx_paymenter_config,
    render_paymenter_env,
    render_paymenter_service,
)
from paymenter.utils import fpm_socket_for_os, web_user_for_os
from paymenter.version_manager import download_url_for_version

# Boots the Laravel kernel and calls `app:user:create` with the secret password
# supplied over STDIN so credentials never appear in command arguments or logs.
_ADMIN_USER_PHP = r"""
require $argv[1] . "/vendor/autoload.php";
$app = require $argv[1] . "/bootstrap/app.php";
$app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap();
$payload = json_decode(stream_get_contents(STDIN), true, 512, JSON_THROW_ON_ERROR);
$role = App\Models\Role::where("name", "admin")->value("id");
$exit = Illuminate\Support\Facades\Artisan::call("app:user:create", [
    "first_name" => $payload["first_name"],
    "last_name" => $payload["last_name"],
    "email" => $payload["email"],
    "password" => $payload["password"],
    "role" => (string) ($role ?? $payload["role"]),
]);
echo Illuminate\Support\Facades\Artisan::output();
exit((int) $exit);
"""


class PaymenterInstaller:
    """Builds and validates Paymenter installation steps."""

    def __init__(
        self,
        executor: CommandExecutor,
        compatibility: CompatibilityEngine,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.executor = executor
        self.compatibility = compatibility
        self.http_client = http_client
        self.deps = DependencyManager(executor)
        self.docker = DockerManager(executor)
        self.mariadb = MariaDBManager(executor)
        self.redis = RedisManager(executor)
        self.nginx = NginxManager(executor)
        self.ssl = SSLManager(executor)

    def assert_compatible(
        self,
        scan_report: SystemScanReport,
        config: PaymenterInstallConfig,
    ) -> None:
        """Validate target host against the verified `paymenter` compatibility matrix."""
        compat = self.compatibility.evaluate(
            scan_report,
            "paymenter",
            mode=config.deployment_mode,
        )
        if not compat.compatible:
            reasons = "; ".join(c.message for c in compat.checks if c.status == "FAIL")
            raise CompatibilityError(
                f"Target host is incompatible with Paymenter ({config.deployment_mode}): {reasons}",
                remediation=(
                    "Use Ubuntu 22.04/24.04 or Debian 11/12/13 with PHP 8.3 (+intl/redis), "
                    "MariaDB >= 10.11 / MySQL >= 8, Redis, and Nginx; or switch to the Docker profile."
                ),
            )

    def build_steps(
        self,
        scan_report: SystemScanReport,
        config: PaymenterInstallConfig,
    ) -> list[InstallerStep]:
        """Register secrets, validate compatibility, and return ordered steps."""
        config.register_secrets()
        self.assert_compatible(scan_report, config)

        if config.deployment_mode == "docker":
            return self._build_docker_steps(scan_report, config)
        return self._build_native_steps(scan_report, config)

    def _is_dry_run(self) -> bool:
        return "dry-run" in self.executor.target_label()

    def _check_file_or_dry_run(self, path: str) -> bool:
        return True if self._is_dry_run() else self.executor.file_exists(path)

    def _build_native_steps(
        self,
        scan_report: SystemScanReport,
        config: PaymenterInstallConfig,
    ) -> list[InstallerStep]:
        web_user = web_user_for_os(scan_report.os_id)
        fpm_socket = fpm_socket_for_os(scan_report.os_id, config.php_version)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_archive = f"/var/backups/paymenter-{stamp}.tar.gz"
        download_url = download_url_for_version(config.version)
        steps: list[InstallerStep] = []

        if scan_report.existing_paymenter or self.executor.file_exists(
            f"{config.install_dir.rstrip('/')}/.env"
        ):
            steps.append(
                InstallerStep(
                    step_id="paymenter_backup_existing",
                    title="Backup Existing Paymenter",
                    what_will_happen=f"Archive existing files in {config.install_dir} to {backup_archive}.",
                    why_necessary="Protects existing .env keys, themes, extensions, and settings before deploying.",
                    config_summary={"source": config.install_dir, "archive": backup_archive},
                    destructive=True,
                    execute=lambda: self._backup_dir(config.install_dir, backup_archive),
                    validate=lambda: self._check_file_or_dry_run(backup_archive),
                )
            )

        steps.append(
            InstallerStep(
                step_id="paymenter_dependencies",
                title="Install Paymenter Dependencies",
                what_will_happen=(
                    f"Install PHP {config.php_version} (common, cli, gd, mysql, mbstring, bcmath, xml, "
                    "fpm, curl, zip, intl, redis), Composer v2, MariaDB, Redis, and Nginx."
                ),
                why_necessary=(
                    "Paymenter requires PHP 8.3 with intl and redis, Composer, MariaDB >= 10.11 / "
                    "MySQL >= 8, Redis queue/cache, and Nginx."
                ),
                config_summary={
                    "os": scan_report.os_pretty,
                    "php": config.php_version,
                    "ssl": config.ssl_mode,
                },
                execute=lambda: self._install_native_deps(scan_report, config),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_database",
                title="Provision Paymenter Database",
                what_will_happen=(
                    f"Create database `{config.database.name}` and user `{config.database.username}`."
                ),
                why_necessary="Stores Paymenter billing, invoices, services, users, and settings.",
                config_summary={
                    "host": config.database.host,
                    "database": config.database.name,
                    "username": config.database.username,
                },
                execute=lambda: self.mariadb.provision_database_and_user(
                    database=config.database.name,
                    username=config.database.username,
                    password=config.database.password.get_secret_value(),
                    host=config.database.host,
                    grant_all_databases=False,
                ),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_download",
                title="Download & Install Paymenter Files",
                what_will_happen=(
                    f"Download {config.version} (`paymenter.tar.gz`) from GitHub releases into "
                    f"{config.install_dir} and run Composer install."
                ),
                why_necessary="Deploys the official Paymenter release archive without modifying upstream code.",
                config_summary={"version": config.version, "install_dir": config.install_dir},
                execute=lambda: self._download_and_extract(config.install_dir, download_url),
                rollback=lambda: self._rollback_install_dir(config.install_dir, backup_archive),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_env_and_migrate",
                title="Configure Environment & Run Migrations",
                what_will_happen=(
                    "Write .env (database, Redis, URL, timezone), generate APP_KEY, create the "
                    "storage symlink, and run `php artisan migrate --seed --force`."
                ),
                why_necessary="Initializes Laravel encryption, queue/cache drivers, and Paymenter schema.",
                config_summary={
                    "app_url": config.app_url,
                    "timezone": config.timezone,
                    "web_user": web_user,
                },
                execute=lambda: self._configure_env_and_migrate(config, web_user),
                validate=lambda: self._check_file_or_dry_run(
                    f"{config.install_dir.rstrip('/')}/.env"
                ),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_init",
                title="Run Paymenter Initialization",
                what_will_happen=(
                    f"Run `php artisan app:init \"{config.company_name}\" \"{config.app_url}\"`."
                ),
                why_necessary="Stores the company name and application URL used by Paymenter.",
                config_summary={"company_name": config.company_name, "app_url": config.app_url},
                execute=lambda: self._run_app_init_native(config, web_user),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_admin_user",
                title="Create Initial Paymenter Administrator",
                what_will_happen=(
                    f"Create admin user {config.admin.email} with the seeded admin role via "
                    "`php artisan app:user:create` (password delivered over STDIN)."
                ),
                why_necessary="Grants initial access to the Paymenter admin panel and storefront settings.",
                config_summary={"email": config.admin.email, "role": "admin"},
                execute=lambda: self._create_admin_user_native(config, web_user),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_queue_and_cron",
                title="Enable Queue Worker & Scheduler Cron",
                what_will_happen=(
                    f"Install paymenter.service (`queue:work`) and crontab for {web_user} running "
                    "`php artisan schedule:run` every minute."
                ),
                why_necessary=(
                    "Server provisioning, suspensions, invoices, and scheduled jobs stay queued "
                    "without the queue worker and scheduler."
                ),
                config_summary={
                    "service": "paymenter.service",
                    "cron_user": web_user,
                    "install_dir": config.install_dir,
                },
                execute=lambda: self._setup_queue_and_cron(config.install_dir, web_user),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_webserver_ssl",
                title="Configure Nginx & TLS",
                what_will_happen=(
                    f"Deploy Nginx site for {config.domain} (SSL={config.ssl_mode}), obtain a "
                    "Let's Encrypt certificate when requested, and validate Nginx syntax."
                ),
                why_necessary="Serves Paymenter's public storefront and admin panel over HTTP/HTTPS.",
                config_summary={"domain": config.domain, "ssl_mode": config.ssl_mode},
                execute=lambda: self._configure_nginx_and_ssl(scan_report, config, fpm_socket),
            )
        )

        steps.append(
            InstallerStep(
                step_id="paymenter_validate",
                title="Validate Paymenter Installation",
                what_will_happen=(
                    "Verify Nginx syntax, paymenter.service queue worker, Artisan CLI"
                    + (
                        ", Pterodactyl driver, storage permissions, and Panel API connectivity."
                        if config.pterodactyl is not None
                        else "."
                    )
                ),
                why_necessary="Confirms the deployment is operational before declaring success.",
                config_summary={"install_dir": config.install_dir, "version": config.version},
                execute=lambda: self._validate_native(config, web_user),
            )
        )

        return steps

    def _build_docker_steps(
        self,
        scan_report: SystemScanReport,
        config: PaymenterInstallConfig,
    ) -> list[InstallerStep]:
        root_pw = (
            config.docker_root_password.get_secret_value()
            if config.docker_root_password
            else secrets.token_urlsafe(24)
        )
        GLOBAL_SECRET_REGISTRY.register(root_pw)
        compose_yaml = render_docker_compose_paymenter(config, root_password=root_pw)

        return [
            InstallerStep(
                step_id="paymenter_docker_engine",
                title="Ensure Docker Engine & Compose v2",
                what_will_happen="Install and enable Docker Engine and Docker Compose plugin if missing.",
                why_necessary="Required for the official Paymenter Docker Compose stack.",
                config_summary={"os": scan_report.os_pretty},
                execute=lambda: self.docker.ensure_installed(scan_report),
            ),
            InstallerStep(
                step_id="paymenter_docker_compose_up",
                title="Deploy Paymenter Docker Stack",
                what_will_happen=(
                    f"Write {config.install_dir}/docker-compose.yml (official paymenter, mariadb:lts, "
                    "redis:alpine, asset-builder profile) and start containers."
                ),
                why_necessary="Runs the official Paymenter image with persistent database, themes, and extensions.",
                config_summary={"project_dir": config.install_dir, "version": config.version},
                execute=lambda: self.docker.deploy_compose(config.install_dir, compose_yaml),
            ),
            InstallerStep(
                step_id="paymenter_docker_init",
                title="Initialize Containerized Paymenter",
                what_will_happen=(
                    "Run migrate --seed, `app:init`, and `app:user:create` inside the paymenter container."
                ),
                why_necessary="Initializes schema, application URL/name, and the initial admin account.",
                config_summary={
                    "admin": config.admin.email,
                    "company_name": config.company_name,
                    "app_url": config.app_url,
                },
                execute=lambda: self._init_docker(config),
            ),
            InstallerStep(
                step_id="paymenter_docker_validate",
                title="Validate Containerized Paymenter",
                what_will_happen=(
                    "Verify running containers via `docker compose ps`"
                    + (
                        " and validate Pterodactyl driver/storage/API integration."
                        if config.pterodactyl is not None
                        else "."
                    )
                ),
                why_necessary="Confirms Paymenter, MariaDB, and Redis containers are running.",
                config_summary={"project_dir": config.install_dir},
                execute=lambda: self._validate_docker(config),
            ),
        ]

    def _backup_dir(self, source_dir: str, archive_path: str) -> None:
        self.executor.run(["mkdir", "-p", "/var/backups"], sudo=True)
        self.executor.run(
            ["tar", "-czf", archive_path, "-C", source_dir.rstrip("/"), "."],
            sudo=True,
        )

    def _rollback_install_dir(self, install_dir: str, backup_archive: str) -> None:
        if self.executor.file_exists(backup_archive):
            self.executor.run(
                ["tar", "-xzf", backup_archive, "-C", install_dir.rstrip("/")],
                sudo=True,
            )

    def _install_native_deps(
        self,
        scan_report: SystemScanReport,
        config: PaymenterInstallConfig,
    ) -> None:
        self.deps.ensure_base_tools(scan_report)
        self.deps.ensure_php(
            scan_report,
            php_version=config.php_version,
            extensions=[
                "common",
                "cli",
                "gd",
                "mysql",
                "mbstring",
                "bcmath",
                "xml",
                "fpm",
                "curl",
                "zip",
                "intl",
                "redis",
            ],
        )
        self.deps.ensure_composer()
        self.mariadb.ensure_installed(scan_report)
        self.redis.ensure_installed(scan_report)
        self.nginx.ensure_installed(scan_report)
        if config.ssl_mode == "letsencrypt":
            self.ssl.ensure_certbot(scan_report)

    def _download_and_extract(self, install_dir: str, download_url: str) -> None:
        q_dir = shlex.quote(install_dir.rstrip("/"))
        q_url = shlex.quote(download_url)
        script = (
            "set -e; "
            f"mkdir -p {q_dir}; "
            f"cd {q_dir}; "
            f"curl -fsSL {q_url} -o paymenter.tar.gz; "
            "tar -xzf paymenter.tar.gz; "
            "rm -f paymenter.tar.gz; "
            "chmod -R 755 storage bootstrap/cache; "
            "COMPOSER_ALLOW_SUPERUSER=1 composer install --no-dev --optimize-autoloader --no-interaction"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=300)

    def _artisan_as_web_user(
        self,
        install_dir: str,
        web_user: str,
        args: list[str],
        *,
        timeout: int = 180,
        stdin_data: str | None = None,
    ) -> None:
        self.executor.run(
            [
                "runuser",
                "-u",
                web_user,
                "--",
                "php",
                f"{install_dir.rstrip('/')}/artisan",
                *args,
            ],
            sudo=True,
            timeout=timeout,
            stdin_data=stdin_data,
        )

    def _configure_env_and_migrate(
        self,
        config: PaymenterInstallConfig,
        web_user: str,
    ) -> None:
        base = config.install_dir.rstrip("/")
        env_content = render_paymenter_env(config)
        self.executor.write_file(f"{base}/.env", env_content.encode("utf-8"), mode=0o640)
        self.executor.run(["chown", "-R", f"{web_user}:{web_user}", base], sudo=True)
        self.executor.run(["chmod", "-R", "755", f"{base}/storage", f"{base}/bootstrap/cache"], sudo=True)

        self._artisan_as_web_user(base, web_user, ["key:generate", "--force"])
        self._artisan_as_web_user(base, web_user, ["storage:link"])
        self._artisan_as_web_user(base, web_user, ["migrate", "--seed", "--force"], timeout=240)

    def _run_app_init_native(self, config: PaymenterInstallConfig, web_user: str) -> None:
        self._artisan_as_web_user(
            config.install_dir,
            web_user,
            ["app:init", config.company_name, config.app_url],
        )

    def _admin_payload(self, config: PaymenterInstallConfig) -> str:
        return json.dumps(
            {
                "first_name": config.admin.first_name,
                "last_name": config.admin.last_name,
                "email": config.admin.email,
                "password": config.admin.password.get_secret_value(),
                "role": config.admin.role_id,
            }
        )

    def _create_admin_user_native(
        self,
        config: PaymenterInstallConfig,
        web_user: str,
    ) -> None:
        payload = self._admin_payload(config)
        self.executor.run(
            [
                "runuser",
                "-u",
                web_user,
                "--",
                "php",
                "-r",
                _ADMIN_USER_PHP.strip(),
                config.install_dir.rstrip("/"),
            ],
            sudo=True,
            stdin_data=payload,
            timeout=180,
        )

    def _setup_queue_and_cron(self, install_dir: str, web_user: str) -> None:
        base = install_dir.rstrip("/")
        service_content = render_paymenter_service(install_dir=base, web_user=web_user)
        self.executor.write_file(
            "/etc/systemd/system/paymenter.service",
            service_content.encode("utf-8"),
            mode=0o644,
        )
        self.executor.run(["systemctl", "daemon-reload"], sudo=True)
        self.executor.run(["systemctl", "enable", "--now", "paymenter.service"], sudo=True)

        cron_line = f"* * * * * php {base}/artisan schedule:run >> /dev/null 2>&1"
        cron_script = (
            f"(crontab -u {shlex.quote(web_user)} -l 2>/dev/null | "
            f"grep -v -F {shlex.quote(base + '/artisan schedule:run')}; "
            f"echo {shlex.quote(cron_line)}) | crontab -u {shlex.quote(web_user)} -"
        )
        self.executor.run(["sh", "-c", cron_script], sudo=True)

    def _configure_nginx_and_ssl(
        self,
        scan_report: SystemScanReport,
        config: PaymenterInstallConfig,
        fpm_socket: str,
    ) -> None:
        http_conf = render_nginx_paymenter_config(
            domain=config.domain,
            install_dir=config.install_dir,
            fpm_socket=fpm_socket,
            ssl_enabled=False,
        )
        self.nginx.deploy_site(scan_report.os_id, "paymenter", http_conf)

        if config.ssl_mode == "letsencrypt":
            email = config.ssl_email or config.admin.email
            self.ssl.obtain_nginx_certificate(config.domain, email)
            https_conf = render_nginx_paymenter_config(
                domain=config.domain,
                install_dir=config.install_dir,
                fpm_socket=fpm_socket,
                ssl_enabled=True,
            )
            self.nginx.deploy_site(scan_report.os_id, "paymenter", https_conf)

    def _validate_integration(
        self,
        config: PaymenterInstallConfig,
        *,
        web_user: str,
        docker_project_dir: str | None = None,
    ) -> None:
        manager = PaymenterIntegrationManager(
            self.executor,
            install_dir=config.install_dir,
            web_user=web_user,
            paymenter_version=config.version,
            docker_project_dir=docker_project_dir,
        )
        diagnostics = manager.run_all_diagnostics(
            integration=config.pterodactyl,
            http_client=self.http_client,
            include_api=not self._is_dry_run(),
        )
        failures = [d for d in diagnostics if not d.ok]
        if failures:
            details = "; ".join(
                f"{d.name}: {d.message}"
                + (f" ({d.remediation})" if d.remediation else "")
                for d in failures
            )
            raise HostingDeployerError(
                f"Paymenter integration validation failed: {details}",
                remediation="Resolve each failed diagnostic, then re-run validation.",
            )

    def _validate_native(self, config: PaymenterInstallConfig, web_user: str) -> None:
        base = config.install_dir.rstrip("/")
        self.executor.run(["nginx", "-t"], sudo=True, read_only=True)
        self.executor.run(
            ["systemctl", "is-active", "--quiet", "paymenter.service"],
            sudo=True,
            read_only=True,
        )
        self.executor.run(
            ["runuser", "-u", web_user, "--", "php", f"{base}/artisan", "--version"],
            sudo=True,
            read_only=True,
        )
        if config.pterodactyl is not None:
            self._validate_integration(config, web_user=web_user)

    def _docker_compose_base(self, config: PaymenterInstallConfig) -> list[str]:
        compose_path = f"{config.install_dir.rstrip('/')}/docker-compose.yml"
        return ["docker", "compose", "-f", compose_path]

    def _init_docker(self, config: PaymenterInstallConfig) -> None:
        base = self._docker_compose_base(config)
        q_base = " ".join(shlex.quote(part) for part in base)
        wait_migrate = (
            "i=0; "
            f"until {q_base} exec -T paymenter php artisan migrate --seed --force; do "
            "i=$((i+1)); if [ $i -ge 30 ]; then exit 1; fi; sleep 2; "
            "done"
        )
        self.executor.run(["sh", "-c", wait_migrate], sudo=True, timeout=300)

        self.executor.run(
            [
                *base,
                "exec",
                "-T",
                "paymenter",
                "php",
                "artisan",
                "app:init",
                config.company_name,
                config.app_url,
            ],
            sudo=True,
        )

        payload = self._admin_payload(config)
        self.executor.run(
            [
                *base,
                "exec",
                "-T",
                "paymenter",
                "php",
                "-r",
                _ADMIN_USER_PHP.strip(),
                "/app",
            ],
            sudo=True,
            stdin_data=payload,
            timeout=180,
        )
        self.executor.run(
            [
                *base,
                "exec",
                "-T",
                "paymenter",
                "chown",
                "-R",
                "nginx:nginx",
                "/app/storage",
                "/app/bootstrap/cache",
            ],
            sudo=True,
        )

    def _validate_docker(self, config: PaymenterInstallConfig) -> None:
        self.docker.compose_ps(config.install_dir)
        if config.pterodactyl is not None:
            self._validate_integration(
                config,
                web_user="nginx",
                docker_project_dir=config.install_dir,
            )
