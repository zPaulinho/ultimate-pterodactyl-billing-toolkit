"""Rich-based terminal presentation layer decoupled from business logic."""

from __future__ import annotations

from pydantic import ValidationError as PydanticValidationError
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, IntPrompt, Prompt
from rich.table import Table
from rich.text import Text

from core.compatibility import CompatibilityReport
from core.configuration_manager import AppSettings, LocalizationManager, TargetConnectionConfig
from core.exceptions import ValidationError
from core.installer_engine import InstallerStep
from core.scanner import SystemScanReport
from paymenter.models import (
    PaymenterAdminConfig,
    PaymenterDatabaseConfig,
    PaymenterInstallConfig,
    PaymenterPterodactylIntegrationConfig,
    PaymenterSmtpConfig,
)
from paymenter.version_manager import PaymenterReleaseInfo, normalize_paymenter_version
from platforms.base import ControllerEnvironment
from pterodactyl.extensions.models import MarketplaceExtension
from pterodactyl.themes.models import BrandingConfig, ThemeMetadata
from pterodactyl.v1.models import AdminUserConfig, DatabaseConfig, PterodactylV1InstallConfig, SmtpConfig
from pterodactyl.v2.models import (
    PterodactylV2InstallConfig,
    V2AdminUserConfig,
    V2DatabaseConfig,
    V2SmtpConfig,
)
from pterodactyl.version_manager import ReleaseInfo


class TerminalUI:
    """Renders menus, diagnostics, compatibility tables, and safe prompts."""

    def __init__(self, i18n: LocalizationManager, console: Console | None = None) -> None:
        self.i18n = i18n
        self.console = console or Console()

    def clear_and_banner(self, settings: AppSettings) -> None:
        """Render the primary Hosting Deployer header."""
        title = self.i18n.t("app.title")
        subtitle = self.i18n.t("app.subtitle")
        body = Text()
        body.append(f"{title}\n", style="bold cyan")
        body.append(subtitle, style="dim white")
        if settings.dry_run:
            body.append(f"\n{self.i18n.t('app.dry_run_badge')}", style="bold yellow")

        self.console.print(
            Panel(
                body,
                box=box.DOUBLE,
                border_style="cyan",
                padding=(1, 6),
                expand=False,
            )
        )

    def show_main_menu(self, settings: AppSettings) -> str:
        """Display the main application menu and return the user's selection."""
        self.clear_and_banner(settings)
        table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
        table.add_row("[bold cyan][1][/bold cyan]", self.i18n.t("menu.install_pterodactyl"))
        table.add_row("[bold cyan][2][/bold cyan]", self.i18n.t("menu.install_paymenter"))
        table.add_row("[bold cyan][3][/bold cyan]", self.i18n.t("menu.manage_existing"))
        table.add_row("[bold cyan][4][/bold cyan]", self.i18n.t("menu.diagnostics"))
        table.add_row("[bold cyan][5][/bold cyan]", self.i18n.t("menu.backup_management"))
        table.add_row("[bold cyan][6][/bold cyan]", self.i18n.t("menu.settings"))
        table.add_row("[bold red][0][/bold red]", self.i18n.t("menu.exit"))
        self.console.print(table)
        return Prompt.ask(self.i18n.t("menu.prompt"), choices=["1", "2", "3", "4", "5", "6", "0"], default="4")

    def show_controller_environment(self, env: ControllerEnvironment) -> None:
        """Display controller OS and available tooling."""
        table = Table(title=self.i18n.t("controller.header"), box=box.ROUNDED, border_style="blue")
        table.add_column("Property", style="bold")
        table.add_column("Value")

        yes_txt = self.i18n.t("controller.bool_yes")
        no_txt = self.i18n.t("controller.bool_no")

        table.add_row(self.i18n.t("controller.os"), f"{env.os_name} {env.os_version}".strip())
        table.add_row(self.i18n.t("controller.arch"), env.architecture.upper())
        table.add_row(self.i18n.t("controller.python"), env.python_version)
        table.add_row(
            self.i18n.t("controller.privileges"),
            self.i18n.t("controller.admin") if env.is_admin else self.i18n.t("controller.standard_user"),
        )
        table.add_row(self.i18n.t("controller.openssh"), yes_txt if env.has_openssh else no_txt)
        table.add_row(
            self.i18n.t("controller.docker_desktop"),
            self.i18n.t("controller.detected") if env.has_docker_desktop else self.i18n.t("controller.not_detected"),
        )
        table.add_row(
            self.i18n.t("controller.docker_engine"),
            self.i18n.t("controller.detected") if env.has_docker_engine else self.i18n.t("controller.not_detected"),
        )
        if env.os_family == "macos":
            table.add_row(self.i18n.t("controller.homebrew"), yes_txt if env.has_homebrew else no_txt)
        if env.os_family == "windows":
            table.add_row(self.i18n.t("controller.wsl2"), yes_txt if env.has_wsl2 else no_txt)
        table.add_row(
            self.i18n.t("controller.local_prod_supported"),
            f"[green]{yes_txt}[/green]" if env.can_host_production_locally else f"[yellow]{no_txt}[/yellow]",
        )
        self.console.print(table)
        for note in env.notes:
            self.console.print(f"[dim]• {note}[/dim]")

    def prompt_target_connection(self, env: ControllerEnvironment) -> TargetConnectionConfig | None:
        """Ask the user whether to target local Linux or a remote SSH Linux server."""
        if env.can_host_production_locally:
            self.console.print(f"\n[bold]{self.i18n.t('target.choose_mode')}[/bold]")
            self.console.print(f"  [1] {self.i18n.t('target.mode_local')}")
            self.console.print(f"  [2] {self.i18n.t('target.mode_ssh')}")
            self.console.print(f"  [0] {self.i18n.t('settings.back')}")
            choice = Prompt.ask(self.i18n.t("menu.prompt"), choices=["1", "2", "0"], default="1")
            if choice == "0":
                return None
            if choice == "1":
                return TargetConnectionConfig(mode="local")
        else:
            self.console.print(
                f"\n[yellow]{self.i18n.t('target.local_blocked', os=f'{env.os_name} ({env.os_family})')}[/yellow]"
            )
            if not Confirm.ask(self.i18n.t("target.mode_ssh") + "?", default=True):
                return None

        host = Prompt.ask(self.i18n.t("target.ssh_host"))
        port = IntPrompt.ask(self.i18n.t("target.ssh_port"), default=22)
        username = Prompt.ask(self.i18n.t("target.ssh_user"), default="root")
        auth_method = Prompt.ask(
            self.i18n.t("target.ssh_auth"),
            choices=["key", "password", "agent"],
            default="key",
        )
        key_path = None
        password = None
        if auth_method == "key":
            key_path = Prompt.ask(self.i18n.t("target.ssh_key_path"), default="~/.ssh/id_ed25519")
        elif auth_method == "password":
            password = Prompt.ask(self.i18n.t("target.ssh_password"), password=True)

        return TargetConnectionConfig(
            mode="ssh",
            host=host,
            port=port,
            username=username,
            auth_method=auth_method,  # type: ignore[arg-type]
            key_path=key_path,
            password=password,
        )

    def confirm_ssh_host_key(self, host: str, port: int, key_type: str, fingerprint: str) -> bool:
        """Prompt user explicitly before trusting a new SSH host key."""
        return Confirm.ask(
            self.i18n.t("target.host_key_unknown", host=host, port=port, key_type=key_type, fingerprint=fingerprint),
            default=False,
        )

    def show_scan_report(self, report: SystemScanReport) -> None:
        """Render the read-only SYSTEM ANALYSIS output."""
        table = Table(title=self.i18n.t("scanner.title"), box=box.ROUNDED, border_style="green")
        table.add_column("Component", style="bold")
        table.add_column("Detected Value")

        db_summary = (
            f"MariaDB {report.mariadb_version}"
            if report.mariadb_version
            else (f"MySQL {report.mysql_version}" if report.mysql_version else "Not installed")
        )
        existing = [
            name
            for name, present in (
                ("Pterodactyl Panel", report.existing_pterodactyl_panel),
                ("Wings", report.existing_wings),
                ("Paymenter", report.existing_paymenter),
            )
            if present
        ]

        table.add_row(self.i18n.t("scanner.os"), report.os_pretty)
        table.add_row(self.i18n.t("scanner.kernel"), report.kernel_version or "Unknown")
        table.add_row(self.i18n.t("scanner.arch"), report.architecture.upper())
        table.add_row(self.i18n.t("scanner.cpu"), f"{report.cpu_cores} cores ({report.cpu_model})")
        table.add_row(self.i18n.t("scanner.ram"), f"{report.ram_total_mb} MB ({report.ram_available_mb} MB free)")
        table.add_row(
            self.i18n.t("scanner.storage"),
            f"{report.storage_total_gb} GB ({report.storage_available_gb} GB free, {report.root_filesystem})",
        )
        table.add_row(self.i18n.t("scanner.virtualization"), report.virtualization)
        table.add_row(self.i18n.t("scanner.docker"), report.docker_version or "Not installed")
        table.add_row(self.i18n.t("scanner.docker_compose"), report.docker_compose_version or "Not installed")
        table.add_row(self.i18n.t("scanner.database"), db_summary)
        table.add_row(self.i18n.t("scanner.redis"), report.redis_version or "Not installed")
        table.add_row(self.i18n.t("scanner.nginx"), report.nginx_version or "Not installed")
        table.add_row(self.i18n.t("scanner.php"), report.php_version or "Not installed")
        table.add_row(self.i18n.t("scanner.existing_apps"), ", ".join(existing) if existing else "None")
        table.add_row(
            self.i18n.t("scanner.ports"),
            ", ".join(str(p) for p in report.listening_ports[:15]) or "None",
        )
        self.console.print(table)
        self.console.print(f"[bold green]{self.i18n.t('scanner.status_done')}[/bold green]")

    def show_compatibility_reports(self, reports: list[CompatibilityReport]) -> None:
        """Render evaluated compatibility matrix across target products."""
        table = Table(title=self.i18n.t("compatibility.title"), box=box.ROUNDED, border_style="cyan")
        table.add_column(self.i18n.t("compatibility.product"), style="bold")
        table.add_column(self.i18n.t("compatibility.mode"))
        table.add_column(self.i18n.t("compatibility.status"))
        table.add_column(self.i18n.t("compatibility.details"))

        for rep in reports:
            if not rep.compatible:
                badge = f"[bold red]{self.i18n.t('compatibility.incompatible')}[/bold red]"
            elif rep.has_warnings:
                badge = f"[bold yellow]{self.i18n.t('compatibility.compatible_with_warnings')}[/bold yellow]"
            else:
                badge = f"[bold green]{self.i18n.t('compatibility.compatible')}[/bold green]"

            issues = [c for c in rep.checks if c.status != "PASS"]
            detail_text = "; ".join(f"[{c.status}] {c.message}" for c in issues) if issues else "All checks passed."
            table.add_row(rep.display_name, rep.mode, badge, detail_text)

        self.console.print(table)

    def show_settings_menu(self, settings: AppSettings) -> str:
        """Render interactive settings menu and return user action."""
        table = Table(title=self.i18n.t("settings.title"), box=box.ROUNDED, border_style="magenta")
        table.add_column("Option", style="bold")
        table.add_column("Current Value")
        table.add_row(f"[1] {self.i18n.t('settings.toggle_lang')}", settings.language)
        table.add_row(f"[2] {self.i18n.t('settings.toggle_dry_run')}", str(settings.dry_run))
        table.add_row(f"[3] {self.i18n.t('settings.toggle_confirm')}", str(settings.confirm_destructive))
        table.add_row(self.i18n.t("settings.backup_dir"), settings.backup_dir)
        table.add_row(f"[0] {self.i18n.t('settings.back')}", "")
        self.console.print(table)
        return Prompt.ask(self.i18n.t("menu.prompt"), choices=["1", "2", "3", "0"], default="0")

    def show_info(self, message: str) -> None:
        self.console.print(f"[cyan]{message}[/cyan]")

    def show_error(self, message: str) -> None:
        self.console.print(Panel(message, title="Error", border_style="red"))

    def pause(self) -> None:
        Prompt.ask(f"[dim]{self.i18n.t('app.press_enter')}[/dim]", default="")

    def show_pterodactyl_versions(self, versions: dict[str, ReleaseInfo]) -> str:
        """Display official v1 and v2 release info and prompt user selection."""
        table = Table(title=self.i18n.t("pterodactyl.versions_title"), box=box.ROUNDED, border_style="cyan")
        table.add_column("Option", style="bold cyan")
        table.add_column("Release")
        table.add_column("Date")
        table.add_column("Status")
        table.add_column("Supported OSes")
        table.add_column("Dependencies / Notes")

        for idx, key in (("1", "v1"), ("2", "v2")):
            rel = versions[key]
            table.add_row(
                f"[{idx}] {key.upper()}",
                f"{rel.version} ({rel.source})",
                rel.release_date,
                rel.status,
                "\n".join(rel.supported_os),
                "\n".join([*rel.dependencies[:2], f"Wings: {rel.wings_compatibility}", *rel.known_limitations[:1]]),
            )
        self.console.print(table)
        return Prompt.ask(self.i18n.t("pterodactyl.select_version"), choices=["1", "2", "0"], default="1")

    def show_paymenter_versions(self, release: PaymenterReleaseInfo) -> str | None:
        """Display verified/latest Paymenter release metadata and prompt for a version tag."""
        table = Table(title=self.i18n.t("paymenter.versions_title"), box=box.ROUNDED, border_style="cyan")
        table.add_column(self.i18n.t("paymenter.release"), style="bold cyan")
        table.add_column(self.i18n.t("paymenter.date"))
        table.add_column(self.i18n.t("paymenter.status"))
        table.add_column(self.i18n.t("paymenter.php_min"))
        table.add_column(self.i18n.t("paymenter.pterodactyl_v2"))
        table.add_column(self.i18n.t("paymenter.docker_image"))
        yes = self.i18n.t("controller.bool_yes")
        no = self.i18n.t("controller.bool_no")
        table.add_row(
            f"{release.version} ({release.source})",
            release.release_date,
            release.status,
            release.min_php,
            yes if release.supports_pterodactyl_v2 else no,
            release.docker_image,
        )
        self.console.print(table)
        while True:
            raw = Prompt.ask(self.i18n.t("paymenter.select_version"), default=release.version).strip()
            if raw == "0":
                return None
            try:
                return normalize_paymenter_version(raw)
            except ValidationError as exc:
                self.show_error(exc.format_for_user())

    def prompt_paymenter_config(
        self,
        *,
        version: str,
        target_mode: str,
    ) -> PaymenterInstallConfig:
        """Collect validated configuration for Paymenter installation."""
        default_profile = "remote" if target_mode == "ssh" else "standard"
        profile = Prompt.ask(
            self.i18n.t("paymenter.select_profile"),
            choices=["standard", "docker", "remote", "advanced"],
            default=default_profile,
        )
        domain = Prompt.ask(self.i18n.t("paymenter.domain_prompt"))
        company_name = Prompt.ask(self.i18n.t("paymenter.company_name_prompt"), default="Paymenter")
        timezone_val = Prompt.ask(self.i18n.t("paymenter.timezone_prompt"), default="UTC")
        install_dir = "/var/www/paymenter"
        if profile == "advanced":
            install_dir = Prompt.ask("Install directory", default="/var/www/paymenter")

        ssl_mode = "none"
        ssl_email: str | None = None
        if profile == "docker":
            self.ui_note(self.i18n.t("paymenter.docker_ssl_note"))
        else:
            ssl_mode = Prompt.ask(
                self.i18n.t("paymenter.ssl_prompt"),
                choices=["letsencrypt", "none"],
                default="letsencrypt",
            )
            if ssl_mode == "letsencrypt":
                ssl_email = Prompt.ask(self.i18n.t("paymenter.ssl_email_prompt"))

        db_name = Prompt.ask(self.i18n.t("paymenter.db_name_prompt"), default="paymenter")
        db_user = Prompt.ask(self.i18n.t("paymenter.db_user_prompt"), default="paymenter")
        db_pass = Prompt.ask(self.i18n.t("paymenter.db_pass_prompt"), password=True)

        admin_email = Prompt.ask(
            self.i18n.t("paymenter.admin_email_prompt"),
            default=ssl_email or "admin@example.com",
        )
        admin_first = Prompt.ask(self.i18n.t("paymenter.admin_first_name_prompt"), default="Admin")
        admin_last = Prompt.ask(self.i18n.t("paymenter.admin_last_name_prompt"), default="User")
        admin_pass = Prompt.ask(self.i18n.t("paymenter.admin_pass_prompt"), password=True)

        smtp_cfg = PaymenterSmtpConfig(enabled=False)
        if Confirm.ask(self.i18n.t("paymenter.smtp_confirm"), default=False):
            smtp_host = Prompt.ask(self.i18n.t("paymenter.smtp_host"))
            smtp_port = IntPrompt.ask(self.i18n.t("paymenter.smtp_port"), default=587)
            smtp_enc = Prompt.ask("SMTP encryption", choices=["tls", "ssl", "none"], default="tls")
            smtp_user = Prompt.ask(self.i18n.t("paymenter.smtp_user"), default="")
            smtp_pass = Prompt.ask(self.i18n.t("paymenter.smtp_pass"), password=True)
            smtp_from = Prompt.ask(
                self.i18n.t("paymenter.smtp_from"),
                default=f"noreply@{domain}",
            )
            smtp_cfg = PaymenterSmtpConfig(
                enabled=True,
                host=smtp_host,
                port=smtp_port,
                encryption=smtp_enc,  # type: ignore[arg-type]
                username=smtp_user,
                password=smtp_pass,
                from_address=smtp_from,
                from_name=company_name,
            )

        pterodactyl_raw: tuple[str, str, str] | None = None
        if Confirm.ask(self.i18n.t("paymenter.pterodactyl_confirm"), default=False):
            pterodactyl_raw = (
                Prompt.ask(
                    self.i18n.t("paymenter.pterodactyl_version_prompt"),
                    choices=["v1", "v2"],
                    default="v2",
                ),
                Prompt.ask(self.i18n.t("paymenter.pterodactyl_url_prompt")),
                Prompt.ask(self.i18n.t("paymenter.pterodactyl_key_prompt"), password=True),
            )

        try:
            pterodactyl_cfg: PaymenterPterodactylIntegrationConfig | None = None
            if pterodactyl_raw is not None:
                pterodactyl_cfg = PaymenterPterodactylIntegrationConfig(
                    panel_version=pterodactyl_raw[0],  # type: ignore[arg-type]
                    panel_url=pterodactyl_raw[1],
                    api_key=pterodactyl_raw[2],  # type: ignore[arg-type]
                )
            return PaymenterInstallConfig(
                profile=profile,  # type: ignore[arg-type]
                version=version,
                domain=domain,
                company_name=company_name,
                timezone=timezone_val,
                install_dir=install_dir,
                ssl_mode=ssl_mode,  # type: ignore[arg-type]
                ssl_email=ssl_email,
                database=PaymenterDatabaseConfig(
                    name=db_name,
                    username=db_user,
                    password=db_pass,  # type: ignore[arg-type]
                ),
                admin=PaymenterAdminConfig(
                    first_name=admin_first,
                    last_name=admin_last,
                    email=admin_email,
                    password=admin_pass,  # type: ignore[arg-type]
                ),
                smtp=smtp_cfg,
                pterodactyl=pterodactyl_cfg,
            )
        except PydanticValidationError as exc:
            first = exc.errors()[0]
            location = ".".join(str(part) for part in first.get("loc", ())) or "configuration"
            raise ValidationError(f"Invalid Paymenter configuration ({location}): {first.get('msg')}") from exc

    def ui_note(self, message: str) -> None:
        """Render an informational note via the Rich console."""
        self.console.print(f"[yellow]{message}[/yellow]")

    def prompt_pterodactyl_v1_config(
        self,
        *,
        version: str,
        target_mode: str,
    ) -> PterodactylV1InstallConfig:
        """Collect validated configuration for Pterodactyl Panel v1 installation."""
        default_profile = "remote" if target_mode == "ssh" else "standard"
        profile = Prompt.ask(
            self.i18n.t("pterodactyl.select_profile"),
            choices=["standard", "docker", "remote", "advanced"],
            default=default_profile,
        )
        domain = Prompt.ask(self.i18n.t("pterodactyl.domain_prompt"))
        timezone_val = Prompt.ask(self.i18n.t("pterodactyl.timezone_prompt"), default="UTC")
        php_ver = "8.3"
        install_dir = "/var/www/pterodactyl"
        if profile in ("standard", "remote", "advanced"):
            php_ver = Prompt.ask(self.i18n.t("pterodactyl.php_prompt"), choices=["8.2", "8.3"], default="8.3")
        if profile == "advanced":
            install_dir = Prompt.ask("Install directory", default="/var/www/pterodactyl")

        ssl_mode = Prompt.ask(
            self.i18n.t("pterodactyl.ssl_prompt"),
            choices=["letsencrypt", "none"],
            default="letsencrypt",
        )
        ssl_email = None
        if ssl_mode == "letsencrypt":
            ssl_email = Prompt.ask(self.i18n.t("pterodactyl.ssl_email_prompt"))

        db_name = Prompt.ask(self.i18n.t("pterodactyl.db_name_prompt"), default="panel")
        db_user = Prompt.ask(self.i18n.t("pterodactyl.db_user_prompt"), default="pterodactyl")
        db_pass = Prompt.ask(self.i18n.t("pterodactyl.db_pass_prompt"), password=True)

        admin_email = Prompt.ask(self.i18n.t("pterodactyl.admin_email_prompt"), default=ssl_email or "")
        admin_user = Prompt.ask(self.i18n.t("pterodactyl.admin_user_prompt"), default="admin")
        admin_pass = Prompt.ask(self.i18n.t("pterodactyl.admin_pass_prompt"), password=True)

        smtp_cfg = SmtpConfig(enabled=False)
        if Confirm.ask(self.i18n.t("pterodactyl.smtp_confirm"), default=False):
            smtp_host = Prompt.ask(self.i18n.t("pterodactyl.smtp_host"))
            smtp_port = IntPrompt.ask(self.i18n.t("pterodactyl.smtp_port"), default=587)
            smtp_enc = Prompt.ask("SMTP Encryption", choices=["tls", "ssl", "none"], default="tls")
            smtp_user = Prompt.ask(self.i18n.t("pterodactyl.smtp_user"), default="")
            smtp_pass = Prompt.ask(self.i18n.t("pterodactyl.smtp_pass"), password=True)
            smtp_from = Prompt.ask(self.i18n.t("pterodactyl.smtp_from"), default=f"noreply@{domain}")
            smtp_cfg = SmtpConfig(
                enabled=True,
                host=smtp_host,
                port=smtp_port,
                encryption=smtp_enc,  # type: ignore[arg-type]
                username=smtp_user,
                password=smtp_pass,
                from_address=smtp_from,
            )

        return PterodactylV1InstallConfig(
            profile=profile,  # type: ignore[arg-type]
            version=version,
            domain=domain,
            timezone=timezone_val,
            php_version=php_ver,  # type: ignore[arg-type]
            install_dir=install_dir,
            ssl_mode=ssl_mode,  # type: ignore[arg-type]
            ssl_email=ssl_email,
            database=DatabaseConfig(name=db_name, username=db_user, password=db_pass),
            admin=AdminUserConfig(email=admin_email, username=admin_user, password=admin_pass),
            smtp=smtp_cfg,
        )

    def prompt_pterodactyl_v2_config(
        self,
        *,
        version: str,
        target_mode: str,
    ) -> PterodactylV2InstallConfig:
        """Collect validated configuration for Pterodactyl Panel v2.0 (or v1->v2 migration)."""
        default_profile = "remote" if target_mode == "ssh" else "standard"
        profile = Prompt.ask(
            self.i18n.t("pterodactyl.select_profile"),
            choices=["standard", "docker", "remote", "advanced"],
            default=default_profile,
        )
        migrate_from: str | None = None
        install_dir = "/var/www/pterodactyl"
        if profile != "docker" and Confirm.ask(self.i18n.t("pterodactyl.v2_migrate_confirm"), default=False):
            migrate_from = Prompt.ask(self.i18n.t("pterodactyl.v2_migrate_source"), default="/var/www/pterodactyl")
            install_dir = Prompt.ask(self.i18n.t("pterodactyl.v2_parallel_dir"), default="/var/www/pterodactyl-v2")
        elif profile == "advanced":
            install_dir = Prompt.ask("Install directory", default="/var/www/pterodactyl")

        domain = Prompt.ask(self.i18n.t("pterodactyl.domain_prompt"))
        timezone_val = Prompt.ask(self.i18n.t("pterodactyl.timezone_prompt"), default="UTC")
        php_ver = "8.3"
        if profile != "docker":
            php_ver = Prompt.ask(self.i18n.t("pterodactyl.php_prompt"), choices=["8.3", "8.4"], default="8.3")

        ssl_mode = Prompt.ask(
            self.i18n.t("pterodactyl.ssl_prompt"),
            choices=["letsencrypt", "none"],
            default="letsencrypt",
        )
        ssl_email = Prompt.ask(self.i18n.t("pterodactyl.ssl_email_prompt")) if ssl_mode == "letsencrypt" else None

        db_name = Prompt.ask(self.i18n.t("pterodactyl.db_name_prompt"), default="panel")
        db_user = Prompt.ask(self.i18n.t("pterodactyl.db_user_prompt"), default="pterodactyl")
        db_pass = Prompt.ask(self.i18n.t("pterodactyl.db_pass_prompt"), password=True)

        admin_email = Prompt.ask(self.i18n.t("pterodactyl.admin_email_prompt"), default=ssl_email or "")
        admin_user = Prompt.ask(self.i18n.t("pterodactyl.admin_user_prompt"), default="admin")
        admin_pass = Prompt.ask(self.i18n.t("pterodactyl.admin_pass_prompt"), password=True)

        smtp_cfg = V2SmtpConfig(enabled=False)
        if not migrate_from and Confirm.ask(self.i18n.t("pterodactyl.smtp_confirm"), default=False):
            smtp_host = Prompt.ask(self.i18n.t("pterodactyl.smtp_host"))
            smtp_port = IntPrompt.ask(self.i18n.t("pterodactyl.smtp_port"), default=587)
            smtp_enc = Prompt.ask("SMTP Encryption", choices=["tls", "ssl", "none"], default="tls")
            smtp_user = Prompt.ask(self.i18n.t("pterodactyl.smtp_user"), default="")
            smtp_pass = Prompt.ask(self.i18n.t("pterodactyl.smtp_pass"), password=True)
            smtp_from = Prompt.ask(self.i18n.t("pterodactyl.smtp_from"), default=f"noreply@{domain}")
            smtp_cfg = V2SmtpConfig(
                enabled=True,
                host=smtp_host,
                port=smtp_port,
                encryption=smtp_enc,  # type: ignore[arg-type]
                username=smtp_user,
                password=smtp_pass,
                from_address=smtp_from,
            )

        return PterodactylV2InstallConfig(
            profile=profile,  # type: ignore[arg-type]
            version=version,
            domain=domain,
            timezone=timezone_val,
            php_version=php_ver,  # type: ignore[arg-type]
            install_dir=install_dir,
            migrate_from_v1_dir=migrate_from,
            ssl_mode=ssl_mode,  # type: ignore[arg-type]
            ssl_email=ssl_email,
            database=V2DatabaseConfig(name=db_name, username=db_user, password=db_pass),
            admin=V2AdminUserConfig(email=admin_email, username=admin_user, password=admin_pass),
            smtp=smtp_cfg,
        )

    def show_customization_menu(self) -> str:
        """Render Pterodactyl management & customization submenu."""
        table = Table(title=self.i18n.t("customization.title"), box=box.ROUNDED, border_style="cyan")
        table.add_column("Option", style="bold cyan")
        table.add_column("Action")
        table.add_row("[1]", self.i18n.t("customization.menu_themes"))
        table.add_row("[2]", self.i18n.t("customization.menu_branding"))
        table.add_row("[3]", self.i18n.t("customization.menu_css"))
        table.add_row("[4]", self.i18n.t("customization.menu_extensions"))
        table.add_row("[5]", self.i18n.t("infrastructure.menu_db_host"))
        table.add_row("[6]", self.i18n.t("infrastructure.menu_node"))
        table.add_row("[7]", self.i18n.t("infrastructure.menu_wings"))
        table.add_row("[8]", self.i18n.t("infrastructure.menu_allocations"))
        table.add_row("[0]", self.i18n.t("settings.back"))
        self.console.print(table)
        return Prompt.ask(self.i18n.t("menu.prompt"), choices=["1", "2", "3", "4", "5", "6", "7", "8", "0"], default="1")

    def show_backup_menu(self) -> str:
        """Render Backup & Disaster Recovery submenu."""
        table = Table(title=self.i18n.t("backup.title"), box=box.ROUNDED, border_style="green")
        table.add_column("Option", style="bold green")
        table.add_column("Action")
        table.add_row("[1]", self.i18n.t("backup.menu_create"))
        table.add_row("[2]", self.i18n.t("backup.menu_list"))
        table.add_row("[3]", self.i18n.t("backup.menu_verify"))
        table.add_row("[4]", self.i18n.t("backup.menu_restore"))
        table.add_row("[5]", self.i18n.t("backup.menu_schedule"))
        table.add_row("[6]", self.i18n.t("backup.menu_rotate"))
        table.add_row("[0]", self.i18n.t("settings.back"))
        self.console.print(table)
        return Prompt.ask(self.i18n.t("menu.prompt"), choices=["1", "2", "3", "4", "5", "6", "0"], default="2")

    def show_backup_table(self, manifests: list) -> None:
        """Display backup manifests in a table."""
        table = Table(title=self.i18n.t("backup.list_title"), box=box.ROUNDED, border_style="green")
        table.add_column("#", style="bold")
        table.add_column(self.i18n.t("backup.col_id"))
        table.add_column(self.i18n.t("backup.col_label"))
        table.add_column(self.i18n.t("backup.col_created"))
        table.add_column(self.i18n.t("backup.col_size"))
        table.add_column(self.i18n.t("backup.col_sha256"))
        for idx, m in enumerate(manifests, 1):
            size_mb = Path(m.archive_path).stat().st_size / (1024 * 1024) if Path(m.archive_path).exists() else 0
            table.add_row(
                str(idx),
                m.backup_id,
                m.label,
                m.created_at[:19].replace("T", " "),
                f"{size_mb:.1f} MB",
                m.sha256[:16] + "...",
            )
        self.console.print(table)

    def prompt_backup_paths(self) -> list[Path]:
        """Prompt user for paths to backup."""
        from rich.prompt import Prompt
        paths = []
        while True:
            p = Prompt.ask(self.i18n.t("backup.path_prompt"), default="")
            if not p:
                break
            paths.append(Path(p))
        return paths

    def prompt_backup_label(self) -> str:
        """Prompt for backup label."""
        from rich.prompt import Prompt
        return Prompt.ask(self.i18n.t("backup.label_prompt"), default="manual-backup")

    def prompt_restore_selection(self, manifests: list) -> int | None:
        """Prompt user to select a backup to restore."""
        if not manifests:
            self.ui.show_info(self.i18n.t("backup.no_backups"))
            return None
        from rich.prompt import IntPrompt
        return IntPrompt.ask(self.i18n.t("backup.select_restore"), choices=[str(i) for i in range(1, len(manifests) + 1)], default=1) - 1

    def prompt_restore_destination(self) -> Path:
        """Prompt for restore destination."""
        from rich.prompt import Prompt
        return Path(Prompt.ask(self.i18n.t("backup.dest_prompt"), default="/tmp/restore"))

    def prompt_rotation_count(self) -> int:
        """Prompt for number of backups to keep."""
        from rich.prompt import IntPrompt
        return IntPrompt.ask(self.i18n.t("backup.keep_prompt"), default=5)

    def prompt_schedule_config(self) -> dict:
        """Prompt for scheduled backup configuration."""
        from rich.prompt import Prompt, IntPrompt, Confirm
        return {
            "label": Prompt.ask(self.i18n.t("backup.schedule_label"), default="scheduled-backup"),
            "paths": [Path(p.strip()) for p in Prompt.ask(self.i18n.t("backup.schedule_paths")).split(",") if p.strip()],
            "interval_hours": IntPrompt.ask(self.i18n.t("backup.schedule_interval"), default=24),
            "keep_last": IntPrompt.ask(self.i18n.t("backup.schedule_keep"), default=7),
            "enabled": Confirm.ask(self.i18n.t("backup.schedule_enable"), default=True),
        }

    def show_themes_table(self, themes: list[ThemeMetadata]) -> None:
        table = Table(title="THEMES", box=box.ROUNDED, border_style="magenta")
        table.add_column("ID", style="bold cyan")
        table.add_column("Name")
        table.add_column("Versions")
        table.add_column("Colors")
        table.add_column("Description")
        for theme in themes:
            palette = ", ".join(f"{k}:{v}" for k, v in list(theme.colors.items())[:3])
            table.add_row(
                theme.id,
                theme.name,
                ", ".join(theme.supported_panel_versions),
                palette,
                theme.description,
            )
        self.console.print(table)

    def show_extensions_table(self, extensions: list[MarketplaceExtension]) -> None:
        table = Table(title="PTERODACTYL MARKETPLACE (FREE)", box=box.ROUNDED, border_style="green")
        table.add_column("ID", style="bold cyan")
        table.add_column("Name")
        table.add_column("Author")
        table.add_column("Price")
        table.add_column("Versions")
        table.add_column("Type")
        table.add_column("Description")
        for ext in extensions:
            table.add_row(
                ext.id,
                ext.name,
                ext.author,
                ext.price,
                ", ".join(ext.supported_panel_versions),
                ext.extension_type,
                ext.description,
            )
        self.console.print(table)

    def prompt_branding_config(self) -> BrandingConfig:
        company = Prompt.ask("Company name")
        panel_name = Prompt.ask("Panel name", default=company)
        desc = Prompt.ask("Panel description", default="")
        domain = Prompt.ask(self.i18n.t("pterodactyl.domain_prompt"))
        tz = Prompt.ask(self.i18n.t("pterodactyl.timezone_prompt"), default="UTC")
        lang = Prompt.ask("Default language", choices=["en", "es"], default="en")
        primary = Prompt.ask("Primary color (#RRGGBB)", default="#10B981")
        accent = Prompt.ask("Accent color (#RRGGBB)", default="#34D399")
        return BrandingConfig(
            company_name=company,
            panel_name=panel_name,
            panel_description=desc,
            domain=domain,
            timezone=tz,
            default_language=lang,
            primary_color=primary,
            accent_color=accent,
        )


class RichStepPresenter:
    """Implements StepPresenter protocol for InstallerEngine using Rich."""

    def __init__(self, ui: TerminalUI) -> None:
        self.ui = ui

    def show_step_intro(self, step: InstallerStep) -> None:
        lines = [
            f"[bold]{self.ui.i18n.t('wizard.what_will_happen')}:[/bold] {step.what_will_happen}",
            f"[bold]{self.ui.i18n.t('wizard.why_necessary')}:[/bold] {step.why_necessary}",
        ]
        if step.config_summary:
            lines.append(f"[bold]{self.ui.i18n.t('wizard.configuration')}:[/bold]")
            for k, v in step.config_summary.items():
                lines.append(f"  • {k}: {v}")
        self.ui.console.print(Panel("\n".join(lines), title=step.title, border_style="cyan"))

    def confirm_step(self, step: InstallerStep) -> bool:
        return Confirm.ask(self.ui.i18n.t("wizard.confirm_prompt"), default=not step.destructive)

    def show_step_success(self, step: InstallerStep) -> None:
        self.ui.console.print(f"[green]✓ {step.title}: {self.ui.i18n.t('wizard.completed')}[/green]")

    def show_step_error(self, step: InstallerStep, error: str) -> None:
        self.ui.show_error(self.ui.i18n.t("wizard.failed", error=error))
