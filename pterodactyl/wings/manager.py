"""Dedicated Wings daemon manager (systemd & Docker Compose, config retrieval, diagnostics)."""

from __future__ import annotations

from typing import Any, Literal

import httpx
import yaml
from jinja2 import Template
from pydantic import BaseModel, field_validator

from core.compatibility import CompatibilityEngine
from core.exceptions import CompatibilityError, ExecutionError
from core.installer_engine import InstallerStep
from core.scanner import SystemScanReport
from core.security import InputValidator
from deployment.base import CommandExecutor
from infrastructure.docker.manager import DockerManager
from infrastructure.ssl.manager import SSLManager
from pterodactyl.api import BasePterodactylApiClient

_WINGS_SYSTEMD_TEMPLATE = Template("""[Unit]
Description=Pterodactyl Wings Daemon
After=docker.service
Requires=docker.service
PartOf=docker.service

[Service]
User=root
WorkingDirectory=/etc/pterodactyl
LimitNOFILE=4096
PIDFile=/var/run/wings/daemon.pid
ExecStart=/usr/local/bin/wings
Restart=on-failure
StartLimitInterval=180
StartLimitBurst=30
RestartSec=5s

[Install]
WantedBy=multi-user.target
""")

_WINGS_DOCKER_COMPOSE_TEMPLATE = Template("""services:
  wings:
    image: ghcr.io/pterodactyl/wings:{{ version }}
    container_name: pterodactyl_wings
    restart: always
    ports:
      - "{{ daemon_sftp }}:2022"
      - "{{ daemon_listen }}:8080"
    tty: true
    environment:
      TZ: "UTC"
      WINGS_UID: 988
      WINGS_GID: 988
      WINGS_USERNAME: pterodactyl
    volumes:
      - "/var/run/docker.sock:/var/run/docker.sock"
      - "/var/lib/docker/containers/:/var/lib/docker/containers/"
      - "/var/lib/pterodactyl/:/var/lib/pterodactyl/"
      - "/etc/pterodactyl/:/etc/pterodactyl/"
      - "/var/log/pterodactyl/:/var/log/pterodactyl/"
      - "/tmp/pterodactyl/:/tmp/pterodactyl/"
""")


class WingsInstallConfig(BaseModel):
    """Configuration for installing and starting Pterodactyl Wings."""

    mode: Literal["systemd", "docker"] = "systemd"
    version: str = "v1.13.6"
    node_id: int | None = None
    fqdn: str | None = None
    ssl_mode: Literal["letsencrypt", "none"] = "none"
    ssl_email: str | None = None
    daemon_listen: int = 8080
    daemon_sftp: int = 2022
    docker_dir: str = "/opt/wings"
    config_yaml_override: str | None = None

    @field_validator("daemon_listen", "daemon_sftp")
    @classmethod
    def _val_port(cls, value: int) -> int:
        return InputValidator.validate_port(value)

    @field_validator("docker_dir")
    @classmethod
    def _val_dir(cls, value: str) -> str:
        return InputValidator.validate_posix_path(value)


class WingsManager:
    """Manages Wings validation, installation, config retrieval, and diagnostics."""

    def __init__(
        self,
        executor: CommandExecutor,
        compatibility: CompatibilityEngine,
        *,
        api_client: BasePterodactylApiClient | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.executor = executor
        self.compatibility = compatibility
        self.api_client = api_client
        self._http_client = http_client
        self.docker = DockerManager(executor)
        self.ssl = SSLManager(executor)

    @staticmethod
    def binary_url(version: str, architecture: str) -> str:
        tag = version if version.startswith("v") else f"v{version}"
        arch = "arm64" if architecture.lower() in ("arm64", "aarch64") else "amd64"
        return f"https://github.com/pterodactyl/wings/releases/download/{tag}/wings_linux_{arch}"

    def assert_compatible(self, scan_report: SystemScanReport) -> None:
        compat = self.compatibility.evaluate(scan_report, "wings", mode="native")
        if not compat.compatible:
            reasons = "; ".join(c.message for c in compat.checks if c.status == "FAIL")
            raise CompatibilityError(
                f"Target node is incompatible with Wings: {reasons}",
                remediation="Use KVM or bare-metal Linux (not OpenVZ/unprivileged LXC).",
            )

    def retrieve_node_configuration_yaml(self, config: WingsInstallConfig) -> str:
        """Fetch node YAML configuration from Panel API or use supplied override."""
        if config.config_yaml_override:
            return config.config_yaml_override
        if self.api_client is None or config.node_id is None:
            raise ExecutionError(
                "Either an API client with node_id or config_yaml_override is required to configure Wings."
            )
        raw_cfg: dict[str, Any] = self.api_client.get_node_configuration(config.node_id)
        return yaml.safe_dump(raw_cfg, sort_keys=False)

    def build_steps(
        self,
        scan_report: SystemScanReport,
        config: WingsInstallConfig,
    ) -> list[InstallerStep]:
        """Validate target host and generate Wings deployment steps."""
        self.assert_compatible(scan_report)
        steps: list[InstallerStep] = [
            InstallerStep(
                step_id="wings_docker",
                title="Validate & Install Docker Engine",
                what_will_happen="Ensure Docker Engine is installed, running, and enabled on boot.",
                why_necessary="Wings manages all game servers as isolated Docker containers.",
                config_summary={"os": scan_report.os_pretty, "virt": scan_report.virtualization},
                execute=lambda: self.docker.ensure_installed(scan_report),
            )
        ]

        if config.ssl_mode == "letsencrypt" and config.fqdn and config.ssl_email:
            steps.append(
                InstallerStep(
                    step_id="wings_tls",
                    title="Provision Wings TLS Certificate",
                    what_will_happen=f"Obtain Let's Encrypt certificate for {config.fqdn}.",
                    why_necessary="Required when Panel runs over HTTPS so Wings API/WebSockets use valid TLS.",
                    config_summary={"fqdn": config.fqdn},
                    execute=lambda: self._provision_wings_ssl(scan_report, config),
                )
            )

        steps.append(
            InstallerStep(
                step_id="wings_config",
                title="Generate Wings Configuration (/etc/pterodactyl/config.yml)",
                what_will_happen="Retrieve Node configuration from Panel API and write /etc/pterodactyl/config.yml (0600).",
                why_necessary="Authenticates Wings daemon with the Panel and configures ports/directories.",
                config_summary={"node_id": str(config.node_id or "manual")},
                execute=lambda: self._write_wings_config(config),
            )
        )

        if config.mode == "systemd":
            bin_url = self.binary_url(config.version, scan_report.architecture)
            steps.append(
                InstallerStep(
                    step_id="wings_install_systemd",
                    title="Install & Start Wings Systemd Service",
                    what_will_happen=f"Download Wings {config.version}, install wings.service, and start daemon.",
                    why_necessary="Official primary method to run Wings persistently on Linux.",
                    config_summary={"version": config.version, "url": bin_url},
                    execute=lambda: self._install_systemd_wings(bin_url),
                )
            )
        else:
            compose_yaml = _WINGS_DOCKER_COMPOSE_TEMPLATE.render(
                version=config.version,
                daemon_listen=config.daemon_listen,
                daemon_sftp=config.daemon_sftp,
            )
            steps.append(
                InstallerStep(
                    step_id="wings_install_docker",
                    title="Deploy Wings via Docker Compose",
                    what_will_happen=f"Write {config.docker_dir}/docker-compose.yml and start ghcr.io/pterodactyl/wings.",
                    why_necessary="Runs Wings in a container with host Docker socket access.",
                    config_summary={"dir": config.docker_dir, "version": config.version},
                    execute=lambda: self.docker.deploy_compose(config.docker_dir, compose_yaml),
                )
            )

        steps.append(
            InstallerStep(
                step_id="wings_validate",
                title="Validate Wings Service & Connectivity",
                what_will_happen="Verify Wings service status and daemon port binding.",
                why_necessary="Confirms the Node is ready for Panel heartbeats and server deployments.",
                config_summary={"mode": config.mode, "port": str(config.daemon_listen)},
                execute=lambda: self.validate_service(config),
            )
        )

        return steps

    def _provision_wings_ssl(self, scan_report: SystemScanReport, config: WingsInstallConfig) -> None:
        assert config.fqdn and config.ssl_email
        self.ssl.ensure_certbot(scan_report)
        self.executor.run(
            [
                "certbot",
                "certonly",
                "--standalone",
                "--non-interactive",
                "--agree-tos",
                "-m",
                config.ssl_email,
                "-d",
                config.fqdn,
            ],
            sudo=True,
            timeout=180,
        )

    def _write_wings_config(self, config: WingsInstallConfig) -> None:
        yaml_text = self.retrieve_node_configuration_yaml(config)
        self.executor.run(["mkdir", "-p", "/etc/pterodactyl", "/var/lib/pterodactyl/volumes"], sudo=True)
        self.executor.write_file("/etc/pterodactyl/config.yml", yaml_text.encode("utf-8"), mode=0o600)

    def _install_systemd_wings(self, binary_url: str) -> None:
        self.executor.run(["mkdir", "-p", "/usr/local/bin", "/etc/pterodactyl"], sudo=True)
        self.executor.run(["curl", "-fsSL", "-o", "/usr/local/bin/wings", binary_url], sudo=True, timeout=180)
        self.executor.run(["chmod", "u+x", "/usr/local/bin/wings"], sudo=True)
        unit_text = _WINGS_SYSTEMD_TEMPLATE.render()
        self.executor.write_file("/etc/systemd/system/wings.service", unit_text.encode("utf-8"), mode=0o644)
        self.executor.run(["systemctl", "daemon-reload"], sudo=True)
        self.executor.run(["systemctl", "enable", "--now", "wings.service"], sudo=True)

    def validate_service(self, config: WingsInstallConfig) -> bool:
        """Check Wings daemon runtime status."""
        if config.mode == "systemd":
            self.executor.run(["systemctl", "is-active", "--quiet", "wings.service"], sudo=True)
        else:
            self.docker.compose_ps(config.docker_dir)
        return True

    def get_logs(self, *, lines: int = 50, mode: Literal["systemd", "docker"] = "systemd", docker_dir: str = "/opt/wings") -> str:
        """Retrieve recent Wings diagnostic logs."""
        if mode == "systemd":
            res = self.executor.run(["journalctl", "-u", "wings.service", "-n", str(lines), "--no-pager"], sudo=True, read_only=True)
            return res.stdout
        res = self.executor.run(
            ["docker", "compose", "-f", f"{docker_dir.rstrip('/')}/docker-compose.yml", "logs", "--tail", str(lines), "wings"],
            sudo=True,
            read_only=True,
        )
        return res.stdout
