"""Top-level application coordinator for HostingDeployer."""

from __future__ import annotations

from pathlib import Path

from core.backup_manager import BackupManager
from core.compatibility import CompatibilityEngine, CompatibilityReport
from core.configuration_manager import (
    AppSettings,
    ConfigurationManager,
    LocalizationManager,
    TargetConnectionConfig,
)
from core.exceptions import HostingDeployerError
from core.installer_engine import InstallerEngine
from core.logger import AuditLogger, configure_logging
from core.menu import RichStepPresenter, TerminalUI
from core.scanner import SystemScanReport, SystemScanner
from core.security import KnownHostsManager
from deployment.base import CommandExecutor, DryRunExecutor
from deployment.local import LocalExecutor
from deployment.ssh import SSHExecutor
from platforms import detect_controller
from platforms.base import ControllerEnvironment
from pterodactyl.allocations.manager import AllocationManager
from pterodactyl.api import create_api_client
from pterodactyl.css.manager import CssCustomizationManager
from pterodactyl.database_hosts.manager import DatabaseHostConfig, DatabaseHostManager
from pterodactyl.extensions.catalog import MarketplaceCatalogClient
from pterodactyl.extensions.manager import ExtensionManager
from pterodactyl.nodes.manager import NodeCreateConfig, NodeManager
from pterodactyl.themes.manager import ThemeManager
from pterodactyl.v1.installer import PterodactylV1Installer
from pterodactyl.v2.installer import PterodactylV2Installer
from pterodactyl.version_manager import PterodactylVersionManager
from pterodactyl.wings.manager import WingsInstallConfig, WingsManager
from paymenter.installer import PaymenterInstaller
from paymenter.version_manager import PaymenterVersionManager


class HostingDeployerApp:
    """Orchestrates core Phase 2 workflows: diagnostics, configuration, and menu navigation."""

    def __init__(self, base_dir: Path | None = None, *, ui: TerminalUI | None = None) -> None:
        self.base_dir = base_dir or Path(__file__).resolve().parent.parent
        self.config_manager = ConfigurationManager(self.base_dir / "configs" / "settings.yaml")
        self.settings: AppSettings = self.config_manager.load()
        self.i18n = LocalizationManager(self.base_dir / "resources" / "languages", self.settings.language)
        self.logger, self.audit = configure_logging(
            self.base_dir / self.settings.log_dir,
            level=self.settings.log_level,
        )
        self.compatibility = CompatibilityEngine(self.base_dir / "configs" / "compatibility.yaml")
        self.backup_manager = BackupManager(self.base_dir / self.settings.backup_dir)
        self.ui = ui or TerminalUI(self.i18n)

    def run_interactive(self) -> int:
        """Execute main interactive terminal menu loop."""
        while True:
            try:
                choice = self.ui.show_main_menu(self.settings)
                if choice == "0":
                    self.ui.show_info(self.i18n.t("app.goodbye"))
                    return 0
                if choice == "1":
                    self._handle_install_pterodactyl_interactive()
                elif choice == "2":
                    self._handle_install_paymenter_interactive()
                elif choice == "3":
                    self._handle_manage_existing_interactive()
                elif choice == "4":
                    self._handle_diagnostics_interactive()
                elif choice == "5":
                    self._handle_backup_management_interactive()
                elif choice == "6":
                    self._handle_settings_interactive()
            except KeyboardInterrupt:
                self.ui.show_info(f"\n{self.i18n.t('app.cancelled')}")
                return 130
            except HostingDeployerError as exc:
                self.logger.error("Handled application error: %s", exc.message)
                self.ui.show_error(exc.format_for_user())
                self.ui.pause()

    def run_diagnostics(
        self,
        target_config: TargetConnectionConfig | None = None,
        *,
        non_interactive: bool = False,
    ) -> tuple[ControllerEnvironment, SystemScanReport | None, list[CompatibilityReport]]:
        """Run controller detection, optional target scan, and compatibility evaluation."""
        controller = detect_controller()
        self.ui.show_controller_environment(controller)

        if target_config is None:
            if non_interactive:
                if not controller.can_host_production_locally:
                    return controller, None, []
                target_config = TargetConnectionConfig(mode="local")
            else:
                target_config = self.ui.prompt_target_connection(controller)
                if target_config is None:
                    return controller, None, []

        if target_config.mode == "local" and not controller.can_host_production_locally:
            raise HostingDeployerError(
                self.i18n.t("target.local_blocked", os=f"{controller.os_name} ({controller.os_family})"),
                remediation="Target a supported Linux host over SSH instead.",
            )

        executor = self._build_executor(target_config, non_interactive=non_interactive)
        try:
            self.ui.show_info(self.i18n.t("scanner.running"))
            scanner = SystemScanner(executor)
            scan_report = scanner.scan()
            self.ui.show_scan_report(scan_report)

            compat_reports = self._evaluate_all_products(scan_report)
            self.ui.show_compatibility_reports(compat_reports)
            self.audit.record(
                action="diagnostics.scan",
                target=executor.target_label(),
                outcome="success",
                dry_run=self.settings.dry_run,
                details={"os": scan_report.os_pretty, "arch": scan_report.architecture},
            )
            return controller, scan_report, compat_reports
        finally:
            if isinstance(executor, SSHExecutor):
                executor.close()

    def _evaluate_all_products(self, report: SystemScanReport) -> list[CompatibilityReport]:
        evaluations: list[CompatibilityReport] = []
        for product in ("pterodactyl_v1", "pterodactyl_v2", "wings", "paymenter"):
            evaluations.append(self.compatibility.evaluate(report, product, mode="native"))
            if product != "wings":
                evaluations.append(self.compatibility.evaluate(report, product, mode="docker"))
        return evaluations

    def _build_executor(
        self,
        target: TargetConnectionConfig,
        *,
        non_interactive: bool = False,
    ) -> CommandExecutor:
        if target.mode == "local":
            base: CommandExecutor = LocalExecutor(
                sudo_password=target.sudo_password.get_secret_value() if target.sudo_password else None,
                logger=self.logger,
            )
        else:
            known_hosts = KnownHostsManager(
                Path(self.settings.known_hosts_path) if self.settings.known_hosts_path else None
            )
            approve_cb = None if non_interactive else self.ui.confirm_ssh_host_key
            base = SSHExecutor(
                target,
                known_hosts_manager=known_hosts,
                approve_host_key=approve_cb,
                logger=self.logger,
            )
        return DryRunExecutor(base, logger=self.logger) if self.settings.dry_run else base

    def _handle_diagnostics_interactive(self) -> None:
        self.run_diagnostics(non_interactive=False)
        self.ui.pause()

    def _handle_backup_management_interactive(self) -> None:
        """Interactive backup & disaster recovery management."""
        from pathlib import Path
        from rich.prompt import Confirm, IntPrompt, Prompt

        controller = detect_controller()
        self.ui.show_controller_environment(controller)
        target_cfg = self.ui.prompt_target_connection(controller)
        if target_cfg is None:
            return
        if target_cfg.mode == "local" and not controller.can_host_production_locally:
            raise HostingDeployerError(
                self.i18n.t("target.local_blocked", os=f"{controller.os_name} ({controller.os_family})")
            )

        executor = self._build_executor(target_cfg, non_interactive=False)
        try:
            backup_mgr = BackupManager(Path(self.settings.backup_dir))
            while True:
                action = self.ui.show_backup_menu()
                if action == "0":
                    return
                if action == "1":
                    # Create backup
                    paths = []
                    while True:
                        p = Prompt.ask(self.i18n.t("backup.path_prompt"), default="")
                        if not p:
                            break
                        paths.append(Path(p))
                    if not paths:
                        self.ui.show_error(self.i18n.t("backup.no_paths"))
                        continue
                    label = Prompt.ask(self.i18n.t("backup.label_prompt"), default="manual-backup")
                    try:
                        manifest = backup_mgr.create_backup(label, paths)
                        self.ui.show_info(self.i18n.t("backup.backup_created", backup_id=manifest.backup_id, path=manifest.archive_path))
                    except Exception as exc:
                        self.ui.show_error(f"Backup failed: {exc}")
                elif action == "2":
                    # List backups
                    manifests = backup_mgr.list_backups()
                    if not manifests:
                        self.ui.show_info(self.i18n.t("backup.no_backups"))
                    else:
                        self.ui.show_backup_table(manifests)
                elif action == "3":
                    # Verify backup
                    manifests = backup_mgr.list_backups()
                    if not manifests:
                        self.ui.show_info(self.i18n.t("backup.no_backups"))
                        continue
                    self.ui.show_backup_table(manifests)
                    idx = IntPrompt.ask(self.i18n.t("backup.select_verify"), choices=[str(i) for i in range(1, len(manifests) + 1)], default=1) - 1
                    try:
                        backup_mgr.verify_backup(manifests[idx])
                        self.ui.show_info(self.i18n.t("backup.backup_verified", backup_id=manifests[idx].backup_id))
                    except Exception as exc:
                        self.ui.show_error(self.i18n.t("backup.backup_failed", error=str(exc)))
                elif action == "4":
                    # Restore backup
                    manifests = backup_mgr.list_backups()
                    if not manifests:
                        self.ui.show_info(self.i18n.t("backup.no_backups"))
                        continue
                    self.ui.show_backup_table(manifests)
                    idx = IntPrompt.ask(self.i18n.t("backup.select_restore"), choices=[str(i) for i in range(1, len(manifests) + 1)], default=1) - 1
                    dest = Path(Prompt.ask(self.i18n.t("backup.dest_prompt"), default="/tmp/restore"))
                    if Confirm.ask(self.i18n.t("backup.confirm_restore", backup_id=manifests[idx].backup_id), default=False):
                        try:
                            backup_mgr.restore_backup(manifests[idx], dest)
                            self.ui.show_info(self.i18n.t("backup.restored", backup_id=manifests[idx].backup_id, destination=dest))
                        except Exception as exc:
                            self.ui.show_error(self.i18n.t("backup.restore_failed", error=str(exc)))
                elif action == "5":
                    # Schedule backup (systemd timer)
                    self._configure_scheduled_backup(executor, backup_mgr)
                elif action == "6":
                    # Rotate backups
                    keep = IntPrompt.ask(self.i18n.t("backup.keep_prompt"), default=5)
                    try:
                        removed = backup_mgr.rotate_backups(keep_last=keep)
                        self.ui.show_info(self.i18n.t("backup.rotated", count=removed))
                    except Exception as exc:
                        self.ui.show_error(f"Rotation failed: {exc}")
                self.ui.pause()
        finally:
            if isinstance(executor, SSHExecutor):
                executor.close()

    def _configure_scheduled_backup(self, executor: CommandExecutor, backup_mgr: BackupManager) -> None:
        """Create a systemd timer for scheduled backups."""
        from rich.prompt import Prompt, IntPrompt, Confirm
        from pathlib import Path
        import shlex

        label = Prompt.ask(self.i18n.t("backup.schedule_label"), default="scheduled-backup")
        paths_raw = Prompt.ask(self.i18n.t("backup.schedule_paths"))
        paths = [Path(p.strip()) for p in paths_raw.split(",") if p.strip()]
        if not paths:
            self.ui.show_error(self.i18n.t("backup.no_paths"))
            return
        interval_hours = IntPrompt.ask(self.i18n.t("backup.schedule_interval"), default=24)
        keep_last = IntPrompt.ask(self.i18n.t("backup.schedule_keep"), default=7)
        if not Confirm.ask(self.i18n.t("backup.schedule_enable"), default=True):
            return

        # Create backup script
        script_path = Path("/usr/local/bin/hosting-deployer-backup")
        script_content = f"""#!/bin/bash
set -euo pipefail
BACKUP_DIR="{self.settings.backup_dir}"
LABEL="{shlex.quote(label)}"
PATHS=({" ".join(shlex.quote(str(p)) for p in paths)})
KEEP_LAST={keep_last}

# Create backup
python3 -c "
import sys
sys.path.insert(0, '/usr/local/lib/hosting-deployer')
from core.backup_manager import BackupManager
from pathlib import Path
bm = BackupManager(Path('{self.settings.backup_dir}'))
bm.create_backup('{label}', [Path(p) for p in {paths}])
bm.rotate_backups(keep_last={keep_last})
"
"""
        try:
            executor.write_file(str(script_path), script_content.encode("utf-8"), mode=0o755)
            # Create systemd service
            service_content = f"""[Unit]
Description=Hosting Deployer Scheduled Backup ({label})
After=network.target

[Service]
Type=oneshot
ExecStart={script_path}
User=root
"""
            executor.write_file(f"/etc/systemd/system/hosting-deployer-backup-{label}.service", service_content.encode("utf-8"), mode=0o644)
            # Create systemd timer
            timer_content = f"""[Unit]
Description=Run Hosting Deployer Backup ({label}) every {interval_hours} hours
Requires=hosting-deployer-backup-{label}.service

[Timer]
OnCalendar=*-*-* 00/{interval_hours}:00:00
Persistent=true

[Install]
WantedBy=timers.target
"""
            executor.write_file(f"/etc/systemd/system/hosting-deployer-backup-{label}.timer", timer_content.encode("utf-8"), mode=0o644)
            executor.run(["systemctl", "daemon-reload"], sudo=True)
            executor.run(["systemctl", "enable", "--now", f"hosting-deployer-backup-{label}.timer"], sudo=True)
            self.ui.show_info(self.i18n.t("backup.schedule_created"))
        except Exception as exc:
            self.ui.show_error(self.i18n.t("backup.schedule_failed", error=str(exc)))

    def _handle_manage_existing_interactive(self) -> None:
        from pydantic import SecretStr
        from rich.prompt import Confirm, IntPrompt, Prompt

        controller = detect_controller()
        self.ui.show_controller_environment(controller)
        target_cfg = self.ui.prompt_target_connection(controller)
        if target_cfg is None:
            return
        if target_cfg.mode == "local" and not controller.can_host_production_locally:
            raise HostingDeployerError(
                self.i18n.t("target.local_blocked", os=f"{controller.os_name} ({controller.os_family})")
            )

        executor = self._build_executor(target_cfg, non_interactive=False)
        try:
            panel_dir = Prompt.ask(self.i18n.t("customization.panel_dir_prompt"), default="/var/www/pterodactyl")
            panel_ver = Prompt.ask(
                self.i18n.t("customization.panel_ver_prompt"),
                choices=["v1", "v2"],
                default="v2",
            )
            themes_dir = self.base_dir / "resources" / "themes"
            css_tpl_dir = self.base_dir / "resources" / "templates" / "css"
            theme_mgr = ThemeManager(executor, themes_dir, css_tpl_dir)
            css_mgr = CssCustomizationManager(executor, css_tpl_dir)
            ext_mgr = ExtensionManager(executor)

            def _prompt_api_client():
                url = Prompt.ask(self.i18n.t("infrastructure.panel_url"))
                key = Prompt.ask(self.i18n.t("infrastructure.api_key"), password=True)
                return create_api_client(panel_ver, url, SecretStr(key))  # type: ignore[arg-type]

            while True:
                action = self.ui.show_customization_menu()
                if action == "0":
                    return
                if action == "1":
                    themes = theme_mgr.list_themes()
                    self.ui.show_themes_table(themes)
                    if Confirm.ask(self.i18n.t("customization.restore_theme"), default=False):
                        theme_mgr.restore_theme(panel_dir)
                        self.ui.show_info(self.i18n.t("customization.theme_restored"))
                    else:
                        tid = Prompt.ask(
                            self.i18n.t("customization.select_theme"),
                            choices=[t.id for t in themes],
                            default=themes[0].id if themes else "obsidian-green",
                        )
                        out = theme_mgr.apply_theme(panel_dir, tid, panel_version=panel_ver)  # type: ignore[arg-type]
                        self.ui.show_info(self.i18n.t("customization.theme_applied", theme=tid, path=out))
                elif action == "2":
                    branding = self.ui.prompt_branding_config()
                    theme_mgr.apply_branding(panel_dir, branding, panel_version=panel_ver)  # type: ignore[arg-type]
                    self.ui.show_info(self.i18n.t("settings.saved"))
                elif action == "3":
                    mode = Prompt.ask(
                        self.i18n.t("customization.css_source_prompt"),
                        choices=["preset", "inline", "file", "restore"],
                        default="preset",
                    )
                    if mode == "restore":
                        css_mgr.restore_css(panel_dir)
                        self.ui.show_info(self.i18n.t("customization.theme_restored"))
                    else:
                        if mode == "preset":
                            presets = list(css_mgr.list_presets().keys())
                            pname = Prompt.ask("Preset", choices=presets, default=presets[0])
                            css_text = css_mgr.load_preset(pname)
                        elif mode == "file":
                            fpath = Path(Prompt.ask("Local CSS file path"))
                            css_text = fpath.read_text(encoding="utf-8")
                        else:
                            css_text = Prompt.ask("CSS snippet")
                        out = css_mgr.apply_css(panel_dir, css_text, panel_version=panel_ver)  # type: ignore[arg-type]
                        self.ui.show_info(self.i18n.t("customization.css_applied", path=out))
                elif action == "4":
                    catalog = MarketplaceCatalogClient().list_free_extensions(fetch_remote=True)
                    self.ui.show_extensions_table(catalog)
                    ext_id = Prompt.ask(self.i18n.t("customization.ext_select_prompt"), default="cancel")
                    if ext_id == "cancel":
                        continue
                    selected = next((e for e in catalog if e.id == ext_id), None)
                    if selected is None:
                        continue
                    pkg_src = Prompt.ask(
                        self.i18n.t("customization.ext_package_prompt"),
                        default=selected.source_url,
                    )

                    def _approve(ext, warns):
                        for w in warns:
                            self.ui.show_info(f"Warning: {w}")
                        return Confirm.ask(
                            self.i18n.t("customization.ext_approve_prompt", name=ext.name, source=ext.source_url),
                            default=False,
                        )

                    ext_mgr.install_extension(
                        panel_dir,
                        selected,
                        pkg_src,
                        panel_version=panel_ver,  # type: ignore[arg-type]
                        approve_callback=_approve,
                    )
                    self.ui.show_info(self.i18n.t("customization.ext_installed", name=selected.name))
                elif action == "5":
                    api = _prompt_api_client()
                    db_mgr = DatabaseHostManager(executor, api)
                    db_cfg = DatabaseHostConfig(
                        name=Prompt.ask("Database Host name", default="Primary DB Host"),
                        host=Prompt.ask("Database Host IP/hostname", default="127.0.0.1"),
                        port=IntPrompt.ask("Database port", default=3306),
                        username=Prompt.ask("DB admin username", default="pterodactyluser"),
                        password=SecretStr(Prompt.ask("DB admin password", password=True)),
                        max_databases=IntPrompt.ask("Max databases (0 = unlimited)", default=0),
                        deployment_scope=Prompt.ask("Scope", choices=["local", "remote", "existing"], default="local"),  # type: ignore[arg-type]
                        allowed_client_host=Prompt.ask("Allowed client IP/host", default="127.0.0.1"),
                        configure_bind_address=Confirm.ask("Set MariaDB bind-address=0.0.0.0?", default=False),
                    )
                    db_mgr.provision_host_user(db_cfg)
                    db_mgr.validate_connectivity(db_cfg)
                    db_mgr.register_in_panel(db_cfg)
                    self.ui.show_info(self.i18n.t("infrastructure.db_host_ok", name=db_cfg.name))
                elif action == "6":
                    api = _prompt_api_client()
                    scan_report = SystemScanner(executor).scan()
                    node_mgr = NodeManager(api)
                    node_cfg = NodeCreateConfig(
                        name=Prompt.ask("Node name", default="node-1"),
                        location_short=Prompt.ask("Location short code", default="eu-1"),
                        fqdn=Prompt.ask("Node FQDN (DNS-only, no Cloudflare proxy)"),
                        memory_mb=IntPrompt.ask("Memory allocation (MB)", default=max(1024, scan_report.ram_total_mb - 1024)),
                        disk_mb=IntPrompt.ask("Disk allocation (MB)", default=20480),
                    )
                    for warn in node_mgr.validate_hardware_headroom(node_cfg, scan_report):
                        self.ui.show_info(f"Warning: {warn}")
                    if node_mgr.detect_cloudflare_proxy(node_cfg.fqdn):
                        self.ui.show_info("Warning: Cloudflare proxy detected on Node FQDN; set DNS to Grey Cloud.")
                    created = node_mgr.create_node(node_cfg)
                    nid = int(created.get("attributes", {}).get("id", 0))  # type: ignore[union-attr]
                    self.ui.show_info(self.i18n.t("infrastructure.node_created", name=node_cfg.name, node_id=nid))
                elif action == "7":
                    api = _prompt_api_client()
                    scan_report = SystemScanner(executor).scan()
                    node_id = IntPrompt.ask("Target Node ID")
                    wings_mode = Prompt.ask("Wings mode", choices=["systemd", "docker"], default="systemd")
                    wings_cfg = WingsInstallConfig(
                        mode=wings_mode,  # type: ignore[arg-type]
                        node_id=node_id,
                    )
                    wings_mgr = WingsManager(executor, self.compatibility, api_client=api)
                    steps = wings_mgr.build_steps(scan_report, wings_cfg)
                    engine = InstallerEngine(
                        presenter=RichStepPresenter(self.ui),
                        audit_logger=self.audit,
                        target_label=executor.target_label(),
                        dry_run=self.settings.dry_run,
                        require_confirmation=self.settings.confirm_destructive,
                    )
                    res = engine.run_steps(steps)
                    if not res.failed_step and not res.cancelled:
                        self.ui.show_info(self.i18n.t("infrastructure.wings_done"))
                elif action == "8":
                    api = _prompt_api_client()
                    scan_report = SystemScanner(executor).scan()
                    alloc_mgr = AllocationManager(executor, api)
                    self.ui.show_info(f"Firewall: {alloc_mgr.check_firewall_status()}")
                    nid = IntPrompt.ask("Node ID")
                    ip_addr = Prompt.ask("Allocation IP")
                    ports_raw = Prompt.ask("Ports / ranges (comma-separated, e.g. 25565,25566-25570)")
                    port_specs = [p.strip() for p in ports_raw.split(",") if p.strip()]
                    alloc_mgr.create_allocations(node_id=nid, ip=ip_addr, port_specs=port_specs, scan_report=scan_report)
                    self.ui.show_info(self.i18n.t("infrastructure.alloc_done", node_id=nid))
        finally:
            if isinstance(executor, SSHExecutor):
                executor.close()

    def _handle_install_pterodactyl_interactive(self) -> None:
        version_mgr = PterodactylVersionManager()
        versions = version_mgr.get_available_versions(fetch_remote=True)
        ver_choice = self.ui.show_pterodactyl_versions(versions)
        if ver_choice == "0":
            return

        controller = detect_controller()
        self.ui.show_controller_environment(controller)
        target_cfg = self.ui.prompt_target_connection(controller)
        if target_cfg is None:
            return
        if target_cfg.mode == "local" and not controller.can_host_production_locally:
            raise HostingDeployerError(
                self.i18n.t("target.local_blocked", os=f"{controller.os_name} ({controller.os_family})")
            )

        executor = self._build_executor(target_cfg, non_interactive=False)
        try:
            self.ui.show_info(self.i18n.t("scanner.running"))
            scan_report = SystemScanner(executor).scan()
            self.ui.show_scan_report(scan_report)

            if ver_choice == "1":
                v1_config = self.ui.prompt_pterodactyl_v1_config(
                    version=versions["v1"].version,
                    target_mode=target_cfg.mode,
                )
                steps = PterodactylV1Installer(executor, self.compatibility).build_steps(scan_report, v1_config)
                chosen_version = v1_config.version
            else:
                v2_config = self.ui.prompt_pterodactyl_v2_config(
                    version=versions["v2"].version,
                    target_mode=target_cfg.mode,
                )
                steps = PterodactylV2Installer(executor, self.compatibility).build_steps(scan_report, v2_config)
                chosen_version = v2_config.version

            engine = InstallerEngine(
                presenter=RichStepPresenter(self.ui),
                audit_logger=self.audit,
                target_label=executor.target_label(),
                dry_run=self.settings.dry_run,
                require_confirmation=self.settings.confirm_destructive,
            )
            report = engine.run_steps(steps)
            if report.cancelled:
                self.ui.show_info(self.i18n.t("pterodactyl.install_cancelled"))
            elif report.failed_step:
                self.ui.show_error(
                    self.i18n.t(
                        "pterodactyl.install_failed",
                        step=report.failed_step,
                        rolled_back=", ".join(report.rolled_back_steps) or "none",
                    )
                )
            else:
                self.ui.show_info(
                    self.i18n.t(
                        "pterodactyl.install_success",
                        version=chosen_version,
                        steps=len(report.completed_steps),
                    )
                )
        finally:
            if isinstance(executor, SSHExecutor):
                executor.close()
        self.ui.pause()

    def _handle_install_paymenter_interactive(self) -> None:
        release = PaymenterVersionManager().get_latest_release(fetch_remote=True)
        chosen_version = self.ui.show_paymenter_versions(release)
        if chosen_version is None:
            return

        controller = detect_controller()
        self.ui.show_controller_environment(controller)
        target_cfg = self.ui.prompt_target_connection(controller)
        if target_cfg is None:
            return
        if target_cfg.mode == "local" and not controller.can_host_production_locally:
            raise HostingDeployerError(
                self.i18n.t("target.local_blocked", os=f"{controller.os_name} ({controller.os_family})")
            )

        executor = self._build_executor(target_cfg, non_interactive=False)
        try:
            self.ui.show_info(self.i18n.t("scanner.running"))
            scan_report = SystemScanner(executor).scan()
            self.ui.show_scan_report(scan_report)

            config = self.ui.prompt_paymenter_config(
                version=chosen_version,
                target_mode=target_cfg.mode,
            )
            steps = PaymenterInstaller(executor, self.compatibility).build_steps(scan_report, config)

            engine = InstallerEngine(
                presenter=RichStepPresenter(self.ui),
                audit_logger=self.audit,
                target_label=executor.target_label(),
                dry_run=self.settings.dry_run,
                require_confirmation=self.settings.confirm_destructive,
            )
            report = engine.run_steps(steps)
            if report.cancelled:
                self.ui.show_info(self.i18n.t("paymenter.install_cancelled"))
            elif report.failed_step:
                self.ui.show_error(
                    self.i18n.t(
                        "paymenter.install_failed",
                        step=report.failed_step,
                        rolled_back=", ".join(report.rolled_back_steps) or "none",
                    )
                )
            else:
                self.ui.show_info(
                    self.i18n.t(
                        "paymenter.install_success",
                        version=config.version,
                        steps=len(report.completed_steps),
                    )
                )
        finally:
            if isinstance(executor, SSHExecutor):
                executor.close()
        self.ui.pause()

    def _handle_settings_interactive(self) -> None:
        while True:
            action = self.ui.show_settings_menu(self.settings)
            if action == "0":
                return
            if action == "1":
                new_lang = "es" if self.settings.language == "en" else "en"
                self.settings.language = new_lang
                self.i18n.set_language(new_lang)
            elif action == "2":
                self.settings.dry_run = not self.settings.dry_run
            elif action == "3":
                self.settings.confirm_destructive = not self.settings.confirm_destructive
            self.config_manager.save(self.settings)
            self.ui.show_info(self.i18n.t("settings.saved"))
