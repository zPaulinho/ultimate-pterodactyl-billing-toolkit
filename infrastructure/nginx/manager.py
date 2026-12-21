"""Nginx installation, safe site deployment, validation, and reload."""

from __future__ import annotations

from datetime import datetime, timezone

from core.exceptions import ExecutionError
from core.scanner import SystemScanReport
from deployment.base import CommandExecutor


class NginxManager:
    """Manages Nginx server blocks safely without blind overwrites."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def ensure_installed(self, report: SystemScanReport) -> None:
        if report.nginx_version:
            return
        os_id = report.os_id.lower()
        if os_id in ("ubuntu", "debian"):
            self.executor.run(["apt-get", "update", "-y"], sudo=True, timeout=180)
            self.executor.run(["apt-get", "install", "-y", "nginx"], sudo=True, timeout=180)
        elif os_id in ("rhel", "rocky", "almalinux", "centos", "fedora"):
            self.executor.run(["dnf", "install", "-y", "nginx"], sudo=True, timeout=180)
        else:
            raise ExecutionError(f"Unsupported OS for Nginx installation: {report.os_pretty}")
        self.executor.run(["systemctl", "enable", "--now", "nginx"], sudo=True)

    @staticmethod
    def site_paths(os_id: str, site_name: str) -> tuple[str, str | None]:
        """Return (config_path, symlink_path) based on OS layout."""
        if os_id.lower() in ("rhel", "rocky", "almalinux", "centos", "fedora"):
            return f"/etc/nginx/conf.d/{site_name}.conf", None
        return (
            f"/etc/nginx/sites-available/{site_name}.conf",
            f"/etc/nginx/sites-enabled/{site_name}.conf",
        )

    def deploy_site(self, os_id: str, site_name: str, config_content: str) -> str:
        """Back up any existing config, write site config, test with `nginx -t`, and reload."""
        conf_path, link_path = self.site_paths(os_id, site_name)
        if self.executor.file_exists(conf_path):
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            self.executor.run(["cp", "-a", conf_path, f"{conf_path}.bak.{stamp}"], sudo=True)

        self.executor.write_file(conf_path, config_content.encode("utf-8"), mode=0o644)
        if link_path:
            self.executor.run(["ln", "-sf", conf_path, link_path], sudo=True)

        self.executor.run(["nginx", "-t"], sudo=True)
        self.executor.run(["systemctl", "reload", "nginx"], sudo=True)
        return conf_path
