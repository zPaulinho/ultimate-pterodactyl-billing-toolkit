"""Docker Engine & Docker Compose v2 installation and orchestration."""

from __future__ import annotations

import shlex

from core.exceptions import ExecutionError
from core.scanner import SystemScanReport
from deployment.base import CommandExecutor


class DockerManager:
    """Installs Docker Engine via official repositories and runs Docker Compose stacks."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def ensure_installed(self, report: SystemScanReport) -> None:
        """Install Docker Engine and Compose v2 plugin if not already present."""
        if report.docker_version and report.docker_compose_version:
            return

        os_id = report.os_id.lower()
        if os_id in ("ubuntu", "debian"):
            self._install_apt_docker(os_id)
        elif os_id in ("rhel", "rocky", "almalinux", "centos", "fedora"):
            self._install_dnf_docker(os_id)
        else:
            raise ExecutionError(
                f"Automated Docker Engine installation is unsupported on '{report.os_pretty}'."
            )

        self.executor.run(["systemctl", "enable", "--now", "docker"], sudo=True)

    def _install_apt_docker(self, os_id: str) -> None:
        script = (
            "set -e; "
            "apt-get update -y; "
            "apt-get install -y ca-certificates curl gnupg; "
            "install -m 0755 -d /etc/apt/keyrings; "
            f"curl -fsSL https://download.docker.com/linux/{os_id}/gpg -o /etc/apt/keyrings/docker.asc; "
            "chmod a+r /etc/apt/keyrings/docker.asc; "
            ". /etc/os-release; "
            f'echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] '
            f'https://download.docker.com/linux/{os_id} $VERSION_CODENAME stable" '
            "> /etc/apt/sources.list.d/docker.list; "
            "apt-get update -y; "
            "apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=300)

    def _install_dnf_docker(self, os_id: str) -> None:
        repo_distro = "fedora" if os_id == "fedora" else "rhel"
        script = (
            "set -e; "
            "dnf -y install dnf-plugins-core; "
            f"dnf config-manager --add-repo https://download.docker.com/linux/{repo_distro}/docker-ce.repo; "
            "dnf -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=300)

    def deploy_compose(self, project_dir: str, compose_yaml: str) -> None:
        """Write docker-compose.yml, validate it, and start services."""
        compose_path = f"{project_dir.rstrip('/')}/docker-compose.yml"
        self.executor.run(["mkdir", "-p", project_dir], sudo=True)
        self.executor.write_file(compose_path, compose_yaml.encode("utf-8"), mode=0o640)
        self.executor.run(["docker", "compose", "-f", compose_path, "config", "-q"], sudo=True)
        self.executor.run(["docker", "compose", "-f", compose_path, "up", "-d"], sudo=True, timeout=300)

    def exec_in_service(self, project_dir: str, service: str, cmd: list[str]) -> str:
        """Run a command inside a running Docker Compose service without TTY."""
        compose_path = f"{project_dir.rstrip('/')}/docker-compose.yml"
        res = self.executor.run(
            ["docker", "compose", "-f", compose_path, "exec", "-T", service, *cmd],
            sudo=True,
            timeout=180,
        )
        return res.stdout

    def compose_ps(self, project_dir: str) -> str:
        compose_path = f"{project_dir.rstrip('/')}/docker-compose.yml"
        res = self.executor.run(
            ["docker", "compose", "-f", compose_path, "ps"],
            sudo=True,
            read_only=True,
        )
        return res.stdout
