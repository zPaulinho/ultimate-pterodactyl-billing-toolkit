"""Tests for shared Linux infrastructure managers (Docker, MariaDB, Redis, Nginx, SSL)."""

from __future__ import annotations

from core.scanner import SystemScanReport
from deployment.base import CommandExecutor, CommandResult
from infrastructure.docker.manager import DockerManager
from infrastructure.mariadb.manager import MariaDBManager
from infrastructure.nginx.manager import NginxManager
from infrastructure.redis.manager import RedisManager
from infrastructure.ssl.manager import SSLManager


class _RecordingExecutor(CommandExecutor):
    is_local = False

    def __init__(self, *, existing_files: set[str] | None = None) -> None:
        self.commands: list[tuple[list[str], str | None, bool]] = []
        self.writes: dict[str, tuple[bytes, int]] = {}
        self.existing_files = existing_files or set()

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        self.commands.append((list(args), stdin_data, sudo))
        return CommandResult(command=list(args), exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return self.writes.get(remote_path, (b"", 0))[0].decode("utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        self.writes[remote_path] = (content, mode)

    def file_exists(self, remote_path: str) -> bool:
        return remote_path in self.existing_files or remote_path in self.writes

    def target_label(self) -> str:
        return "mock-linux"


def test_mariadb_provisions_via_stdin_without_cli_password() -> None:
    ex = _RecordingExecutor()
    db = MariaDBManager(ex)
    db.provision_database_and_user(
        database="panel",
        username="pterodactyl",
        password="VerySecret'DBPass",
        host="127.0.0.1",
    )
    assert len(ex.commands) == 1
    args, stdin_sql, sudo = ex.commands[0]
    assert args == ["mariadb"]
    assert sudo is True
    assert stdin_sql is not None
    assert "CREATE DATABASE IF NOT EXISTS `panel`" in stdin_sql
    assert "VerySecret\\'DBPass" in stdin_sql
    assert "WITH GRANT OPTION" not in stdin_sql


def test_redis_unit_naming_debian_vs_rhel() -> None:
    ubuntu = SystemScanReport(target_label="u", os_id="ubuntu", os_pretty="Ubuntu 24.04")
    rhel = SystemScanReport(target_label="r", os_id="rocky", os_pretty="Rocky 9")

    ex_u = _RecordingExecutor()
    assert RedisManager(ex_u).ensure_installed(ubuntu) == "redis-server.service"

    ex_r = _RecordingExecutor()
    assert RedisManager(ex_r).ensure_installed(rhel) == "redis.service"


def test_nginx_backs_up_existing_and_validates_syntax() -> None:
    existing = "/etc/nginx/sites-available/pterodactyl.conf"
    ex = _RecordingExecutor(existing_files={existing})
    nginx = NginxManager(ex)
    conf_path = nginx.deploy_site("ubuntu", "pterodactyl", "server { listen 80; }")

    assert conf_path == existing
    assert any(cmd[0][:2] == ["cp", "-a"] for cmd in ex.commands)
    assert any(cmd[0] == ["nginx", "-t"] for cmd in ex.commands)
    assert any(cmd[0] == ["systemctl", "reload", "nginx"] for cmd in ex.commands)


def test_docker_and_ssl_command_construction() -> None:
    ubuntu = SystemScanReport(target_label="u", os_id="ubuntu", os_pretty="Ubuntu 24.04")
    ex = _RecordingExecutor()

    DockerManager(ex).ensure_installed(ubuntu)
    DockerManager(ex).deploy_compose("/opt/panel", "services:\n  panel:\n    image: nginx\n")
    assert "/opt/panel/docker-compose.yml" in ex.writes
    assert any(cmd[0][:4] == ["docker", "compose", "-f", "/opt/panel/docker-compose.yml"] for cmd in ex.commands)

    SSLManager(ex).obtain_nginx_certificate("panel.example.com", "admin@example.com")
    assert any("certbot" in cmd[0] and "--nginx" in cmd[0] for cmd in ex.commands)
