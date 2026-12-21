"""Verified Pterodactyl Panel v1.x installation workflow."""

from __future__ import annotations

import secrets
import shlex
from datetime import datetime, timezone

from core.compatibility import CompatibilityEngine
from core.dependency_manager import DependencyManager
from core.exceptions import CompatibilityError
from core.installer_engine import InstallerStep
from core.scanner import SystemScanReport
from deployment.base import CommandExecutor
from infrastructure.docker.manager import DockerManager
from infrastructure.mariadb.manager import MariaDBManager
from infrastructure.nginx.manager import NginxManager
from infrastructure.redis.manager import RedisManager, redis_service_name
from infrastructure.ssl.manager import SSLManager
from pterodactyl.v1.models import PterodactylV1InstallConfig
from pterodactyl.v1.templates import (
    render_docker_compose_v1,
    render_nginx_v1_config,
    render_pteroq_service,
)
from pterodactyl.version_manager import PterodactylVersionManager


def web_user_for_os(os_id: str) -> str:
    """Return distribution web-server user/group."""
    if os_id.lower() in ("rhel", "rocky", "almalinux", "centos", "fedora"):
        return "nginx"
    return "www-data"


class PterodactylV1Installer:
    """Builds and validates Pterodactyl Panel v1 installation steps."""

    def __init__(
        self,
        executor: CommandExecutor,
        compatibility: CompatibilityEngine,
    ) -> None:
        self.executor = executor
        self.compatibility = compatibility
        self.deps = DependencyManager(executor)
        self.docker = DockerManager(executor)
        self.mariadb = MariaDBManager(executor)
        self.redis = RedisManager(executor)
        self.nginx = NginxManager(executor)
        self.ssl = SSLManager(executor)

    def assert_compatible(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV1InstallConfig,
    ) -> None:
        """Evaluate compatibility matrix and stop before installation on failure."""
        compat = self.compatibility.evaluate(
            scan_report,
            "pterodactyl_v1",
            mode=config.deployment_mode,
        )
        if not compat.compatible:
            reasons = "; ".join(c.message for c in compat.checks if c.status == "FAIL")
            raise CompatibilityError(
                f"Target host is incompatible with Pterodactyl v1 ({config.deployment_mode}): {reasons}",
                remediation="Resolve the failed compatibility checks or select Docker/another Linux host.",
            )

    def build_steps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV1InstallConfig,
    ) -> list[InstallerStep]:
        """Validate compatibility and generate ordered installation steps."""
        config.register_secrets()
        self.assert_compatible(scan_report, config)

        if config.deployment_mode == "docker":
            return self._build_docker_steps(scan_report, config)
        return self._build_native_steps(scan_report, config)

    def _build_native_steps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV1InstallConfig,
    ) -> list[InstallerStep]:
        web_user = web_user_for_os(scan_report.os_id)
        redis_unit = redis_service_name(scan_report.os_id)
        fpm_socket = (
            "/run/php-fpm/www.sock"
            if scan_report.os_id.lower() in ("rhel", "rocky", "almalinux", "centos")
            else f"/run/php/php{config.php_version}-fpm.sock"
        )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_archive = f"/var/backups/pterodactyl-v1-{stamp}.tar.gz"
        steps: list[InstallerStep] = []

        if scan_report.existing_pterodactyl_panel or self.executor.file_exists(
            f"{config.install_dir}/.env"
        ):
            steps.append(
                InstallerStep(
                    step_id="v1_backup_existing",
                    title="Backup Existing Panel",
                    what_will_happen=f"Archive existing files in {config.install_dir} to {backup_archive}.",
                    why_necessary="Prevents accidental loss of existing .env keys or panel data.",
                    config_summary={"source": config.install_dir, "archive": backup_archive},
                    destructive=True,
                    execute=lambda: self._backup_dir(config.install_dir, backup_archive),
                    validate=lambda: self._check_file_or_dry_run(backup_archive),
                )
            )

        steps.append(
            InstallerStep(
                step_id="v1_dependencies",
                title="Install Native Dependencies",
                what_will_happen=f"Install PHP {config.php_version}, Composer v2, MariaDB, Redis, and Nginx.",
                why_necessary="Pterodactyl Panel v1 requires PHP-FPM, Composer, Redis queues, and MariaDB/MySQL.",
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
                step_id="v1_database",
                title="Provision Internal Panel Database",
                what_will_happen=f"Create database `{config.database.name}` and least-privilege user `{config.database.username}`.",
                why_necessary="Stores Panel configuration, users, nodes, and servers separately from customer DB hosts.",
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

        download_url = PterodactylVersionManager.download_url_for_panel(config.version)
        steps.append(
            InstallerStep(
                step_id="v1_download_panel",
                title="Download & Install Pterodactyl v1 Files",
                what_will_happen=f"Download {config.version} release archive into {config.install_dir} and run Composer.",
                why_necessary="Deploys verified official release artifacts without modifying upstream source.",
                config_summary={"version": config.version, "install_dir": config.install_dir},
                execute=lambda: self._download_and_extract_panel(config.install_dir, download_url),
                rollback=lambda: self._rollback_install_dir(config.install_dir, backup_archive),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v1_env_and_migrate",
                title="Configure Environment & Run Database Migrations",
                what_will_happen="Generate APP_KEY, write .env configuration, migrate database schema, and set file ownership.",
                why_necessary="Initializes Laravel encryption keys, Redis drivers, and database tables.",
                config_summary={
                    "app_url": config.app_url,
                    "timezone": config.timezone,
                    "web_user": web_user,
                },
                execute=lambda: self._configure_env_and_migrate(config, web_user),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v1_admin_user",
                title="Create Initial Administrator Account",
                what_will_happen=f"Create admin account `{config.admin.username}` ({config.admin.email}).",
                why_necessary="Required to log into the Panel Admin area and manage Nodes/API keys.",
                config_summary={"username": config.admin.username, "email": config.admin.email},
                execute=lambda: self._create_admin_user(config),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v1_queue_and_cron",
                title="Enable Queue Worker & Scheduler Cron",
                what_will_happen=f"Install pteroq.service (After={redis_unit}) and schedule artisan schedule:run cron.",
                why_necessary="Processes background emails, server actions, and scheduled backups.",
                config_summary={"service": "pteroq.service", "user": web_user},
                execute=lambda: self._setup_queue_and_cron(config.install_dir, web_user, redis_unit),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v1_webserver_ssl",
                title="Configure Nginx & TLS",
                what_will_happen=f"Deploy Nginx site for {config.domain} (SSL={config.ssl_mode}) and validate syntax.",
                why_necessary="Exposes the Pterodactyl Panel safely over HTTP/HTTPS.",
                config_summary={"domain": config.domain, "ssl_mode": config.ssl_mode},
                execute=lambda: self._configure_nginx_and_ssl(scan_report, config, fpm_socket),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v1_validate",
                title="Validate Pterodactyl v1 Installation",
                what_will_happen="Verify Nginx config, pteroq systemd unit, and Artisan CLI health.",
                why_necessary="Confirms all panel services are running cleanly before declaring success.",
                config_summary={"install_dir": config.install_dir, "domain": config.domain},
                execute=lambda: self._validate_native(config.install_dir),
            )
        )

        return steps

    def _build_docker_steps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV1InstallConfig,
    ) -> list[InstallerStep]:
        root_pw = (
            config.docker_root_password.get_secret_value()
            if config.docker_root_password
            else secrets.token_urlsafe(24)
        )
        compose_yaml = render_docker_compose_v1(config, root_password=root_pw)

        return [
            InstallerStep(
                step_id="v1_docker_engine",
                title="Ensure Docker Engine & Compose v2",
                what_will_happen="Install and enable Docker Engine and Docker Compose plugin if missing.",
                why_necessary="Required to run the official ghcr.io/pterodactyl/panel container stack.",
                config_summary={"os": scan_report.os_pretty},
                execute=lambda: self.docker.ensure_installed(scan_report),
            ),
            InstallerStep(
                step_id="v1_docker_compose_up",
                title="Deploy Pterodactyl v1 Docker Compose Stack",
                what_will_happen=f"Write {config.install_dir}/docker-compose.yml and start MariaDB, Redis, and Panel containers.",
                why_necessary="Starts isolated Panel, database, and cache containers with persistent volumes.",
                config_summary={"project_dir": config.install_dir, "version": config.version},
                execute=lambda: self.docker.deploy_compose(config.install_dir, compose_yaml),
            ),
            InstallerStep(
                step_id="v1_docker_init",
                title="Initialize Panel Key, Migrations & Admin User",
                what_will_happen="Run artisan key:generate, migrate --seed, and p:user:make inside the panel container.",
                why_necessary="Prepares the containerized Panel database and initial administrator account.",
                config_summary={"admin": config.admin.username, "email": config.admin.email},
                execute=lambda: self._init_docker_panel(config),
            ),
            InstallerStep(
                step_id="v1_docker_validate",
                title="Validate Containerized Panel",
                what_will_happen="Check container status via `docker compose ps`.",
                why_necessary="Confirms Panel, MariaDB, and Redis containers are running.",
                config_summary={"project_dir": config.install_dir},
                execute=lambda: self.docker.compose_ps(config.install_dir),
            ),
        ]

    def _backup_dir(self, source_dir: str, archive_path: str) -> None:
        self.executor.run(["mkdir", "-p", "/var/backups"], sudo=True)
        self.executor.run(["tar", "-czf", archive_path, "-C", source_dir, "."], sudo=True)

    def _check_file_or_dry_run(self, path: str) -> bool:
        return True if "dry-run" in self.executor.target_label() else self.executor.file_exists(path)

    def _rollback_install_dir(self, install_dir: str, backup_archive: str) -> None:
        if self.executor.file_exists(backup_archive):
            self.executor.run(["tar", "-xzf", backup_archive, "-C", install_dir], sudo=True)

    def _install_native_deps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV1InstallConfig,
    ) -> None:
        self.deps.ensure_base_tools(scan_report)
        self.deps.ensure_php(
            scan_report,
            php_version=config.php_version,
            extensions=["common", "cli", "gd", "mysql", "mbstring", "bcmath", "xml", "fpm", "curl", "zip"],
        )
        self.deps.ensure_composer()
        self.mariadb.ensure_installed(scan_report)
        self.redis.ensure_installed(scan_report)
        self.nginx.ensure_installed(scan_report)
        if config.ssl_mode == "letsencrypt":
            self.ssl.ensure_certbot(scan_report)

    def _download_and_extract_panel(self, install_dir: str, download_url: str) -> None:
        q_dir = shlex.quote(install_dir)
        q_url = shlex.quote(download_url)
        script = (
            "set -e; "
            f"mkdir -p {q_dir}; "
            f"cd {q_dir}; "
            f"curl -fsSL {q_url} -o panel.tar.gz; "
            "tar -xzf panel.tar.gz; "
            "rm -f panel.tar.gz; "
            "chmod -R 755 storage/* bootstrap/cache/; "
            "COMPOSER_ALLOW_SUPERUSER=1 composer install --no-dev --optimize-autoloader --no-interaction"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=300)

    def _configure_env_and_migrate(self, config: PterodactylV1InstallConfig, web_user: str) -> None:
        artisan = f"{config.install_dir}/artisan"
        q_dir = shlex.quote(config.install_dir)
        self.executor.run(["cp", "-n", f"{config.install_dir}/.env.example", f"{config.install_dir}/.env"], sudo=True)
        self.executor.run(["php", artisan, "key:generate", "--force"], sudo=True)

        setup_args = [
            "php",
            artisan,
            "p:environment:setup",
            f"--author={config.admin.email}",
            f"--url={config.app_url}",
            f"--timezone={config.timezone}",
            "--cache=redis",
            "--session=redis",
            "--queue=redis",
            f"--redis-host={config.redis_host}",
            f"--redis-port={config.redis_port}",
            "--no-interaction",
        ]
        self.executor.run(setup_args, sudo=True)

        db_args = [
            "php",
            artisan,
            "p:environment:database",
            f"--host={config.database.host}",
            f"--port={config.database.port}",
            f"--database={config.database.name}",
            f"--username={config.database.username}",
            f"--password={config.database.password.get_secret_value()}",
            "--no-interaction",
        ]
        self.executor.run(db_args, sudo=True)

        if config.smtp.enabled:
            mail_args = [
                "php",
                artisan,
                "p:environment:mail",
                "--driver=smtp",
                f"--host={config.smtp.host}",
                f"--port={config.smtp.port}",
                f"--encryption={'' if config.smtp.encryption == 'none' else config.smtp.encryption}",
                f"--username={config.smtp.username}",
                f"--password={config.smtp.password.get_secret_value() if config.smtp.password else ''}",
                f"--from={config.smtp.from_address}",
                f"--name={config.smtp.from_name}",
                "--no-interaction",
            ]
            self.executor.run(mail_args, sudo=True)

        if config.trusted_proxies:
            env_path = f"{config.install_dir}/.env"
            script = (
                f"grep -q '^TRUSTED_PROXIES=' {shlex.quote(env_path)} "
                f"&& sed -i 's|^TRUSTED_PROXIES=.*|TRUSTED_PROXIES={shlex.quote(config.trusted_proxies)}|' {shlex.quote(env_path)} "
                f"|| echo TRUSTED_PROXIES={shlex.quote(config.trusted_proxies)} >> {shlex.quote(env_path)}"
            )
            self.executor.run(["sh", "-c", script], sudo=True)

        self.executor.run(["php", artisan, "migrate", "--seed", "--force"], sudo=True, timeout=180)
        self.executor.run(["sh", "-c", f"chown -R {web_user}:{web_user} {q_dir}/*"], sudo=True)

    def _create_admin_user(self, config: PterodactylV1InstallConfig) -> None:
        artisan = f"{config.install_dir}/artisan"
        self.executor.run(
            [
                "php",
                artisan,
                "p:user:make",
                f"--email={config.admin.email}",
                f"--username={config.admin.username}",
                f"--name-first={config.admin.first_name}",
                f"--name-last={config.admin.last_name}",
                f"--password={config.admin.password.get_secret_value()}",
                "--admin=1",
                "--no-password=0",
            ],
            sudo=True,
        )

    def _setup_queue_and_cron(self, install_dir: str, web_user: str, redis_unit: str) -> None:
        service_content = render_pteroq_service(
            install_dir=install_dir,
            web_user=web_user,
            redis_unit=redis_unit,
        )
        self.executor.write_file(
            "/etc/systemd/system/pteroq.service",
            service_content.encode("utf-8"),
            mode=0o644,
        )
        self.executor.run(["systemctl", "daemon-reload"], sudo=True)
        self.executor.run(["systemctl", "enable", "--now", "pteroq.service"], sudo=True)

        cron_line = f"* * * * * php {install_dir}/artisan schedule:run >> /dev/null 2>&1"
        cron_script = (
            f"(crontab -l 2>/dev/null | grep -v -F {shlex.quote(install_dir + '/artisan schedule:run')}; "
            f"echo {shlex.quote(cron_line)}) | crontab -"
        )
        self.executor.run(["sh", "-c", cron_script], sudo=True)

    def _configure_nginx_and_ssl(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV1InstallConfig,
        fpm_socket: str,
    ) -> None:
        # Deploy HTTP config first so Certbot Nginx challenge can validate domain if SSL requested
        http_conf = render_nginx_v1_config(
            domain=config.domain,
            install_dir=config.install_dir,
            fpm_socket=fpm_socket,
            ssl_enabled=False,
        )
        self.nginx.deploy_site(scan_report.os_id, "pterodactyl", http_conf)

        if config.ssl_mode == "letsencrypt":
            email = config.ssl_email or config.admin.email
            self.ssl.obtain_nginx_certificate(config.domain, email)
            https_conf = render_nginx_v1_config(
                domain=config.domain,
                install_dir=config.install_dir,
                fpm_socket=fpm_socket,
                ssl_enabled=True,
            )
            self.nginx.deploy_site(scan_report.os_id, "pterodactyl", https_conf)

    def _validate_native(self, install_dir: str) -> None:
        self.executor.run(["nginx", "-t"], sudo=True, read_only=True)
        self.executor.run(["systemctl", "is-active", "--quiet", "pteroq.service"], sudo=True)
        self.executor.run(["php", f"{install_dir}/artisan", "--version"], read_only=True)

    def _init_docker_panel(self, config: PterodactylV1InstallConfig) -> None:
        self.docker.exec_in_service(
            config.install_dir, "panel", ["php", "artisan", "key:generate", "--force"]
        )
        self.docker.exec_in_service(
            config.install_dir, "panel", ["php", "artisan", "migrate", "--seed", "--force"]
        )
        self.docker.exec_in_service(
            config.install_dir,
            "panel",
            [
                "php",
                "artisan",
                "p:user:make",
                f"--email={config.admin.email}",
                f"--username={config.admin.username}",
                f"--name-first={config.admin.first_name}",
                f"--name-last={config.admin.last_name}",
                f"--password={config.admin.password.get_secret_value()}",
                "--admin=1",
            ],
        )
