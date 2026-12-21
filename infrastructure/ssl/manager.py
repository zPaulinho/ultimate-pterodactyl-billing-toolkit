"""TLS / Let's Encrypt Certbot provisioning helper."""

from __future__ import annotations

from core.exceptions import ExecutionError
from core.scanner import SystemScanReport
from core.security import InputValidator
from deployment.base import CommandExecutor


class SSLManager:
    """Installs Certbot and provisions Let's Encrypt TLS certificates cleanly."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def ensure_certbot(self, report: SystemScanReport) -> None:
        os_id = report.os_id.lower()
        if os_id in ("ubuntu", "debian"):
            self.executor.run(["apt-get", "update", "-y"], sudo=True, timeout=180)
            self.executor.run(
                ["apt-get", "install", "-y", "certbot", "python3-certbot-nginx"],
                sudo=True,
                timeout=240,
            )
        elif os_id in ("rhel", "rocky", "almalinux", "centos", "fedora"):
            self.executor.run(
                ["dnf", "install", "-y", "certbot", "python3-certbot-nginx"],
                sudo=True,
                timeout=240,
            )
        else:
            raise ExecutionError(f"Unsupported OS for Certbot installation: {report.os_pretty}")

    def obtain_nginx_certificate(self, domain: str, email: str) -> None:
        """Issue and verify a Let's Encrypt certificate via Certbot Nginx plugin."""
        safe_domain = InputValidator.validate_host(domain)
        safe_email = InputValidator.validate_email(email)
        self.executor.run(
            [
                "certbot",
                "certonly",
                "--nginx",
                "--non-interactive",
                "--agree-tos",
                "-m",
                safe_email,
                "-d",
                safe_domain,
            ],
            sudo=True,
            timeout=180,
        )
