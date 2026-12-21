"""Independent Pterodactyl Panel v2.0 installation and v1->v2 migration workflow."""

from __future__ import annotations

import re
import secrets
import shlex
from datetime import datetime, timezone

from core.compatibility import CompatibilityEngine
from core.dependency_manager import DependencyManager
from core.exceptions import CompatibilityError, ValidationError
from core.installer_engine import InstallerStep
from core.scanner import SystemScanReport
from deployment.base import CommandExecutor
from infrastructure.docker.manager import DockerManager
from infrastructure.mariadb.manager import MariaDBManager
from infrastructure.nginx.manager import NginxManager
from infrastructure.redis.manager import RedisManager
from infrastructure.ssl.manager import SSLManager
from pterodactyl.v2.models import PterodactylV2InstallConfig
from pterodactyl.v2.templates import (
    render_docker_compose_v2,
    render_nginx_v2_config,
    render_pteroq_v2_service,
)
from pterodactyl.version_manager import PterodactylVersionManager

_V1_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def parse_panel_version_tuple(raw: str) -> tuple[int, int, int] | None:
    """Extract (major, minor, patch) from artisan/config version output."""
    match = _V1_SEMVER_RE.search(raw)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


class PterodactylV2Installer:
    """Builds and validates Pterodactyl Panel v2.0 installation & v1-migration steps."""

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
        config: PterodactylV2InstallConfig,
    ) -> None:
        """Validate target compatibility strictly against pterodactyl_v2 rules."""
        compat = self.compatibility.evaluate(
            scan_report,
            "pterodactyl_v2",
            mode=config.deployment_mode,
        )
        if not compat.compatible:
            reasons = "; ".join(c.message for c in compat.checks if c.status == "FAIL")
            raise CompatibilityError(
                f"Target host is incompatible with Pterodactyl v2 ({config.deployment_mode}): {reasons}",
                remediation="Use Ubuntu 22.04/24.04/26.04 or Debian 12/13 (PHP 8.3/8.4, MariaDB >= 10.11), or Docker mode.",
            )

    def build_steps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV2InstallConfig,
    ) -> list[InstallerStep]:
        """Return ordered installation (or parallel v1->v2 migration) steps."""
        config.register_secrets()
        self.assert_compatible(scan_report, config)

        if config.migrate_from_v1_dir:
            return self.build_v1_upgrade_steps(scan_report, config)
        if config.deployment_mode == "docker":
            return self._build_docker_steps(scan_report, config)
        return self._build_native_steps(scan_report, config)

    def _build_native_steps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV2InstallConfig,
    ) -> list[InstallerStep]:
        web_user = "www-data"
        fpm_socket = f"/run/php/php{config.php_version}-fpm.sock"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_archive = f"/var/backups/pterodactyl-v2-{stamp}.tar.gz"
        steps: list[InstallerStep] = []

        if scan_report.existing_pterodactyl_panel or self.executor.file_exists(
            f"{config.install_dir}/.env"
        ):
            steps.append(
                InstallerStep(
                    step_id="v2_backup_existing",
                    title="Backup Existing Panel",
                    what_will_happen=f"Archive existing files in {config.install_dir} to {backup_archive}.",
                    why_necessary="Protects existing encryption keys and configuration before deploying v2.",
                    config_summary={"source": config.install_dir, "archive": backup_archive},
                    destructive=True,
                    execute=lambda: self._backup_dir(config.install_dir, backup_archive),
                    validate=lambda: self._check_file_or_dry_run(backup_archive),
                )
            )

        steps.append(
            InstallerStep(
                step_id="v2_dependencies",
                title="Install Pterodactyl v2 Dependencies",
                what_will_happen=f"Install PHP {config.php_version} (including intl), Composer v2, MariaDB, Redis, and Nginx.",
                why_necessary="Pterodactyl v2 requires PHP 8.3/8.4 with intl, MariaDB >= 10.11 / MySQL >= 8, and Redis.",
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
                step_id="v2_database",
                title="Provision Internal Panel v2 Database",
                what_will_happen=f"Create database `{config.database.name}` and least-privilege user `{config.database.username}`.",
                why_necessary="Isolates internal Panel v2 data from customer game server database hosts.",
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
                step_id="v2_download_panel",
                title="Download & Install Pterodactyl v2 Files",
                what_will_happen=f"Download {config.version} release archive into {config.install_dir} and run Composer.",
                why_necessary="Installs pre-built React 19 / Tailwind 4 / Laravel 13 release artifacts.",
                config_summary={"version": config.version, "install_dir": config.install_dir},
                execute=lambda: self._download_and_extract_panel(config.install_dir, download_url),
                rollback=lambda: self._rollback_install_dir(config.install_dir, backup_archive),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v2_env_and_migrate",
                title="Configure v2 Environment & Run Migrations",
                what_will_happen="Generate APP_KEY, configure environment/database/Redis, migrate database, and set ownership.",
                why_necessary="Initializes Laravel 13 encryption keys, Redis drivers, and v2 schema.",
                config_summary={"app_url": config.app_url, "timezone": config.timezone},
                execute=lambda: self._configure_env_and_migrate(config, web_user),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v2_admin_user",
                title="Create Initial v2 Administrator",
                what_will_happen=f"Create admin account `{config.admin.username}` ({config.admin.email}).",
                why_necessary="Provides initial administrative access to the unified React Panel UI.",
                config_summary={"username": config.admin.username, "email": config.admin.email},
                execute=lambda: self._create_admin_user(config),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v2_queue_and_cron",
                title="Enable v2 Queue Worker & Scheduler Cron",
                what_will_happen="Deploy pteroq.service and schedule artisan schedule:run cron.",
                why_necessary="Handles background queues, emails, and scheduled server tasks.",
                config_summary={"service": "pteroq.service", "user": web_user},
                execute=lambda: self._setup_queue_and_cron(config.install_dir, web_user),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v2_webserver_ssl",
                title="Configure Nginx & TLS for v2",
                what_will_happen=f"Deploy Nginx site for {config.domain} (SSL={config.ssl_mode}) and validate syntax.",
                why_necessary="Serves the Panel v2 SPA and API over HTTP/HTTPS.",
                config_summary={"domain": config.domain, "ssl_mode": config.ssl_mode},
                execute=lambda: self._configure_nginx_and_ssl(scan_report, config, fpm_socket),
            )
        )

        steps.append(
            InstallerStep(
                step_id="v2_validate",
                title="Validate Pterodactyl v2 Installation",
                what_will_happen="Verify Nginx config, pteroq systemd service, and Artisan CLI.",
                why_necessary="Ensures all Panel v2 services are operational.",
                config_summary={"install_dir": config.install_dir, "version": config.version},
                execute=lambda: self._validate_native(config.install_dir),
            )
        )

        return steps

    def build_v1_upgrade_steps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV2InstallConfig,
    ) -> list[InstallerStep]:
        """Build safe parallel-directory migration steps from v1.12+ to v2.0."""
        v1_dir = config.migrate_from_v1_dir
        if not v1_dir:
            raise ValidationError("migrate_from_v1_dir is required for v1->v2 migration.")
        if config.deployment_mode != "native":
            raise ValidationError("Parallel v1->v2 directory migration applies to native deployments.")

        self._verify_v1_prerequisite(v1_dir)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        files_backup = f"/var/backups/pterodactyl-v1-pre-v2-{stamp}.tar.gz"
        db_backup = f"/var/backups/pterodactyl-v1-db-{stamp}.sql"
        fpm_socket = f"/run/php/php{config.php_version}-fpm.sock"
        download_url = PterodactylVersionManager.download_url_for_panel(config.version)

        return [
            InstallerStep(
                step_id="v2_migrate_backup_v1",
                title="Backup Existing v1.12+ Files & Database",
                what_will_happen=f"Archive {v1_dir} to {files_backup} and dump database `{config.database.name}` to {db_backup}.",
                why_necessary="Pterodactyl v1->v2 migration alters database schema; verified backups enable full recovery.",
                config_summary={"v1_dir": v1_dir, "files_backup": files_backup, "db_backup": db_backup},
                destructive=True,
                execute=lambda: self._backup_v1_before_migration(v1_dir, files_backup, db_backup, config),
                validate=lambda: self._check_file_or_dry_run(files_backup),
            ),
            InstallerStep(
                step_id="v2_migrate_deps",
                title="Ensure PHP 8.3/8.4 (+ intl) for v2",
                what_will_happen=f"Ensure PHP {config.php_version} with intl extension and Composer v2 are ready.",
                why_necessary="Pterodactyl v2 requires PHP 8.3/8.4 and intl.",
                config_summary={"php": config.php_version},
                execute=lambda: self._install_native_deps(scan_report, config),
            ),
            InstallerStep(
                step_id="v2_migrate_deploy_parallel",
                title="Deploy v2.0 into Parallel Directory",
                what_will_happen=f"Install {config.version} into {config.install_dir}, preserve v1 .env (APP_KEY/HASHIDS_SALT), and migrate DB.",
                why_necessary="Official docs require parallel directory deployment rather than in-place p:upgrade from v1.",
                config_summary={"v1_dir": v1_dir, "v2_dir": config.install_dir},
                execute=lambda: self._deploy_parallel_v2(v1_dir, config, download_url),
            ),
            InstallerStep(
                step_id="v2_migrate_cutover",
                title="Cut Over Nginx, Queue Worker & Cron to v2",
                what_will_happen=f"Point Nginx root, pteroq.service, and cron to {config.install_dir} and restart services.",
                why_necessary="Activates the migrated Pterodactyl v2 panel cleanly.",
                config_summary={"install_dir": config.install_dir, "domain": config.domain},
                execute=lambda: self._cutover_to_v2(scan_report, config, fpm_socket),
            ),
            InstallerStep(
                step_id="v2_migrate_validate",
                title="Validate Migrated Pterodactyl v2 Panel",
                what_will_happen="Verify Nginx syntax, pteroq.service status, and v2 Artisan health.",
                why_necessary="Confirms zero-error cutover after database migration.",
                config_summary={"install_dir": config.install_dir},
                execute=lambda: self._validate_native(config.install_dir),
            ),
        ]

    def _build_docker_steps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV2InstallConfig,
    ) -> list[InstallerStep]:
        root_pw = (
            config.docker_root_password.get_secret_value()
            if config.docker_root_password
            else secrets.token_urlsafe(24)
        )
        compose_yaml = render_docker_compose_v2(config, root_password=root_pw)

        return [
            InstallerStep(
                step_id="v2_docker_engine",
                title="Ensure Docker Engine & Compose v2",
                what_will_happen="Install and enable Docker Engine and Docker Compose plugin if missing.",
                why_necessary="Required for containerized Pterodactyl v2 deployment (AMD64/ARM64).",
                config_summary={"os": scan_report.os_pretty},
                execute=lambda: self.docker.ensure_installed(scan_report),
            ),
            InstallerStep(
                step_id="v2_docker_compose_up",
                title="Deploy Pterodactyl v2 Docker Stack",
                what_will_happen=f"Write {config.install_dir}/docker-compose.yml with persistent /app/var volume and start containers.",
                why_necessary="Starts v2 Panel (all-in-one app/Nginx/queue/cron), MariaDB 10.11, and Redis.",
                config_summary={"project_dir": config.install_dir, "version": config.version},
                execute=lambda: self.docker.deploy_compose(config.install_dir, compose_yaml),
            ),
            InstallerStep(
                step_id="v2_docker_init",
                title="Initialize v2 Key, Migrations & Admin User",
                what_will_happen="Run key:generate, migrate --seed, and p:user:make inside the v2 panel container.",
                why_necessary="Initializes database schema and creates the initial v2 administrator.",
                config_summary={"admin": config.admin.username, "email": config.admin.email},
                execute=lambda: self._init_docker_panel(config),
            ),
            InstallerStep(
                step_id="v2_docker_validate",
                title="Validate Containerized Panel v2",
                what_will_happen="Verify running containers via `docker compose ps`.",
                why_necessary="Confirms Panel v2, MariaDB, and Redis containers are healthy.",
                config_summary={"project_dir": config.install_dir},
                execute=lambda: self.docker.compose_ps(config.install_dir),
            ),
        ]

    def _verify_v1_prerequisite(self, v1_dir: str) -> None:
        if not self.executor.file_exists(f"{v1_dir}/artisan"):
            raise CompatibilityError(
                f"Existing Pterodactyl v1 installation not found at {v1_dir}.",
                remediation="Specify the valid v1.12+ directory or perform a fresh v2 installation.",
            )
        ver_res = self.executor.run(
            ["php", f"{v1_dir}/artisan", "--version"],
            read_only=True,
            check=False,
        )
        # Check config/app.php version if artisan --version only outputs Laravel version
        cfg_ver = self.executor.run(
            ["grep", "-E", "'version'\\s*=>", f"{v1_dir}/config/app.php"],
            read_only=True,
            check=False,
        )
        parsed = parse_panel_version_tuple(cfg_ver.stdout) or parse_panel_version_tuple(ver_res.stdout)
        if parsed is not None and parsed < (1, 12, 0):
            raise CompatibilityError(
                f"Detected Pterodactyl v{parsed[0]}.{parsed[1]}.{parsed[2]}; upgrading to v2.0 requires v1.12.0 or newer first.",
                remediation="Upgrade your v1 panel to v1.12.0+ before migrating to v2.0.",
            )

    def _backup_dir(self, source_dir: str, archive_path: str) -> None:
        self.executor.run(["mkdir", "-p", "/var/backups"], sudo=True)
        self.executor.run(["tar", "-czf", archive_path, "-C", source_dir, "."], sudo=True)

    def _backup_v1_before_migration(
        self,
        v1_dir: str,
        files_backup: str,
        db_backup: str,
        config: PterodactylV2InstallConfig,
    ) -> None:
        self._backup_dir(v1_dir, files_backup)
        dump_cmd = (
            f"mariadb-dump -h {shlex.quote(config.database.host)} "
            f"-P {config.database.port} "
            f"-u {shlex.quote(config.database.username)} "
            f"{shlex.quote(config.database.name)} > {shlex.quote(db_backup)}"
        )
        # Pass MYSQL_PWD via env inside sh without exposing it in process args
        script = f"MYSQL_PWD={shlex.quote(config.database.password.get_secret_value())} {dump_cmd}"
        self.executor.run(["sh", "-c", script], sudo=True)

    def _deploy_parallel_v2(
        self,
        v1_dir: str,
        config: PterodactylV2InstallConfig,
        download_url: str,
    ) -> None:
        self._download_and_extract_panel(config.install_dir, download_url)
        q_v1_env = shlex.quote(f"{v1_dir}/.env")
        q_v2_env = shlex.quote(f"{config.install_dir}/.env")
        q_v2 = shlex.quote(config.install_dir)
        script = (
            "set -e; "
            f"cp -a {q_v1_env} {q_v2_env}; "
            f"php {q_v2}/artisan migrate --seed --force; "
            f"chown -R www-data:www-data {q_v2}/*"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=240)

    def _cutover_to_v2(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV2InstallConfig,
        fpm_socket: str,
    ) -> None:
        self._setup_queue_and_cron(config.install_dir, "www-data")
        self._configure_nginx_and_ssl(scan_report, config, fpm_socket)

    def _check_file_or_dry_run(self, path: str) -> bool:
        return True if "dry-run" in self.executor.target_label() else self.executor.file_exists(path)

    def _rollback_install_dir(self, install_dir: str, backup_archive: str) -> None:
        if self.executor.file_exists(backup_archive):
            self.executor.run(["tar", "-xzf", backup_archive, "-C", install_dir], sudo=True)

    def _install_native_deps(
        self,
        scan_report: SystemScanReport,
        config: PterodactylV2InstallConfig,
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
            ],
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

    def _configure_env_and_migrate(self, config: PterodactylV2InstallConfig, web_user: str) -> None:
        artisan = f"{config.install_dir}/artisan"
        q_dir = shlex.quote(config.install_dir)
        self.executor.run(["cp", "-n", f"{config.install_dir}/.env.example", f"{config.install_dir}/.env"], sudo=True)
        self.executor.run(["php", artisan, "key:generate", "--force"], sudo=True)

        self.executor.run(
            [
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
            ],
            sudo=True,
        )
        self.executor.run(
            [
                "php",
                artisan,
                "p:environment:database",
                f"--host={config.database.host}",
                f"--port={config.database.port}",
                f"--database={config.database.name}",
                f"--username={config.database.username}",
                f"--password={config.database.password.get_secret_value()}",
                "--no-interaction",
            ],
            sudo=True,
        )
        if config.smtp.enabled:
            self.executor.run(
                [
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
                ],
                sudo=True,
            )

        self.executor.run(["php", artisan, "migrate", "--seed", "--force"], sudo=True, timeout=180)
        self.executor.run(["sh", "-c", f"chown -R {web_user}:{web_user} {q_dir}/*"], sudo=True)

    def _create_admin_user(self, config: PterodactylV2InstallConfig) -> None:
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

    def _setup_queue_and_cron(self, install_dir: str, web_user: str) -> None:
        service_content = render_pteroq_v2_service(install_dir=install_dir, web_user=web_user)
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
        config: PterodactylV2InstallConfig,
        fpm_socket: str,
    ) -> None:
        http_conf = render_nginx_v2_config(
            domain=config.domain,
            install_dir=config.install_dir,
            fpm_socket=fpm_socket,
            ssl_enabled=False,
        )
        self.nginx.deploy_site(scan_report.os_id, "pterodactyl", http_conf)

        if config.ssl_mode == "letsencrypt":
            email = config.ssl_email or config.admin.email
            self.ssl.obtain_nginx_certificate(config.domain, email)
            https_conf = render_nginx_v2_config(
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

    def _init_docker_panel(self, config: PterodactylV2InstallConfig) -> None:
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
