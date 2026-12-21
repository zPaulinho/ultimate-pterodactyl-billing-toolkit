"""Redis server installation and systemd service management."""

from __future__ import annotations

from core.exceptions import ExecutionError
from core.scanner import SystemScanReport
from deployment.base import CommandExecutor


def redis_service_name(os_id: str) -> str:
    """Return distribution-specific systemd unit name for Redis."""
    if os_id.lower() in ("rhel", "rocky", "almalinux", "centos", "fedora"):
        return "redis.service"
    return "redis-server.service"


class RedisManager:
    """Installs and enables Redis cache/queue server."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def ensure_installed(self, report: SystemScanReport) -> str:
        """Install Redis if absent, enable on boot, and return systemd unit name."""
        os_id = report.os_id.lower()
        unit = redis_service_name(os_id)

        if not report.redis_version:
            if os_id in ("ubuntu", "debian"):
                self.executor.run(["apt-get", "update", "-y"], sudo=True, timeout=180)
                self.executor.run(["apt-get", "install", "-y", "redis-server"], sudo=True, timeout=180)
            elif os_id in ("rhel", "rocky", "almalinux", "centos", "fedora"):
                self.executor.run(["dnf", "install", "-y", "redis"], sudo=True, timeout=180)
            else:
                raise ExecutionError(f"Unsupported OS for Redis installation: {report.os_pretty}")

        self.executor.run(["systemctl", "enable", "--now", unit], sudo=True)
        return unit
