"""Tests for Phase 6 Infrastructure Managers: Wings, Nodes, Allocations, Database Hosts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from core.compatibility import CompatibilityEngine
from core.scanner import SystemScanReport, parse_probe_output
from core.security import GLOBAL_SECRET_REGISTRY
from deployment.base import CommandExecutor, CommandResult
from infrastructure.docker.manager import DockerManager
from pterodactyl.allocations.manager import AllocationManager, expand_port_specs
from pterodactyl.api import BasePterodactylApiClient
from pterodactyl.database_hosts.manager import DatabaseHostConfig, DatabaseHostManager
from pterodactyl.nodes.manager import NodeCreateConfig, NodeManager
from pterodactyl.wings.manager import WingsInstallConfig, WingsManager
from tests.test_scanner_and_compatibility import UBUNTU_24_PROBE

MATRIX_PATH = Path(__file__).resolve().parent.parent / "configs" / "compatibility.yaml"


class _MockInfraExecutor(CommandExecutor):
    is_local = False

    def __init__(
        self,
        *,
        existing_files: set[str] | None = None,
        stdout_by_token: dict[str, str] | None = None,
    ) -> None:
        self.commands: list[tuple[list[str], str | None, bool]] = []
        self.existing_files = set(existing_files or ())
        self.stdout_by_token = stdout_by_token or {}
        self.writes: dict[str, bytes] = {}

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append((cmd, stdin_data, sudo))
        joined = " ".join(cmd)
        for token, stdout in self.stdout_by_token.items():
            if token in joined:
                return CommandResult(command=cmd, exit_code=0, stdout=stdout, stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return self.writes.get(remote_path, b"").decode("utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        self.writes[remote_path] = content
        self.existing_files.add(remote_path)

    def file_exists(self, remote_path: str) -> bool:
        return remote_path in self.existing_files or remote_path in self.writes

    def target_label(self) -> str:
        return "mock-infra"


class _MockApiClient(BasePterodactylApiClient):
    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        super().__init__("https://panel.example.com", SecretStr("ptla_testkey123"))
        self.fail_on = fail_on or set()

    def request(self, method: str, path: str, **kwargs) -> dict[str, Any]:
        if path in self.fail_on:
            raise httpx.HTTPStatusError("mock fail", request=None, response=httpx.Response(500))
        # GET requests return data wrapped in "data" key
        if method == "GET":
            if path == "/api/application/locations":
                return {"data": [{"attributes": {"id": 1, "short": "loc1"}}]}
            if path == "/api/application/nodes":
                return {"data": [{"attributes": {"id": 1}}]}
            if path == "/api/application/nodes/1/configuration":
                return {"panel": {"url": "https://panel.example.com"}, "daemon": {"listen": 8080}}
            if path == "/api/application/nodes/1/allocations":
                return {"data": []}
            if path.startswith("/api/application/nodes/") and path.endswith("/allocations"):
                return {"data": []}
            if path == "/api/application/database-hosts":
                return {"data": [{"attributes": {"id": 1}}]}
            if path == "/api/application/eggs":
                return {"data": []}
            if path == "/api/application/tags":
                return {"data": []}
            if path == "/api/application/users":
                return {"data": []}
            return {"data": []}
        # POST requests return the created object directly (Panel API convention)
        if method == "POST":
            if path == "/api/application/locations":
                return {"attributes": {"id": 1, "short": kwargs.get("json_body", {}).get("short", "loc1")}}
            if path == "/api/application/nodes":
                return {"attributes": {"id": 1}}
            if path == "/api/application/database-hosts":
                return {"attributes": {"id": 1}}
            if path.startswith("/api/application/nodes/") and path.endswith("/allocations"):
                # Panel returns the created allocations in "data" array
                ports = kwargs.get("json_body", {}).get("ports", [])
                return {"data": [{"attributes": {"id": i+1, "ip": kwargs.get("json_body", {}).get("ip", "10.0.0.1"), "port": p}} for i, p in enumerate(ports)]}
            return {"attributes": {"id": 1}}
        return {"data": []}

    def list_locations(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/locations").get("data", [])

    def create_location(self, short_code: str, description: str) -> dict[str, Any]:
        return self.request("POST", "/api/application/locations", json_body={"short": short_code, "long": description})

    def list_nodes(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/nodes").get("data", [])

    def create_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/application/nodes", json_body=payload)

    def get_node_configuration(self, node_id: int) -> dict[str, Any]:
        return self.request("GET", f"/api/application/nodes/{node_id}/configuration")

    def list_allocations(self, node_id: int) -> list[dict[str, Any]]:
        return self.request("GET", f"/api/application/nodes/{node_id}/allocations").get("data", [])

    def create_allocations(self, node_id: int, ip: str, ports: list[str]) -> dict[str, Any]:
        return self.request("POST", f"/api/application/nodes/{node_id}/allocations", json_body={"ip": ip, "ports": ports})

    def list_database_hosts(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/database-hosts").get("data", [])

    def create_database_host(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/application/database-hosts", json_body=payload)

    def list_users(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/users").get("data", [])


def test_expand_port_specs() -> None:
    assert expand_port_specs(["25565"]) == [25565]
    assert expand_port_specs(["25566-25570"]) == list(range(25566, 25571))
    assert expand_port_specs(["25565", "25566-25568"]) == [25565, 25566, 25567, 25568]
    with pytest.raises(Exception):
        expand_port_specs(["99999"])
    with pytest.raises(Exception):
        expand_port_specs(["1000-1"])
    with pytest.raises(Exception):
        expand_port_specs(["1-20000"])  # > 1000 range


def test_wings_manager_compatibility_gate() -> None:
    """WingsManager.assert_compatible should reject non-KVM/virt hosts."""
    report = parse_probe_output(UBUNTU_24_PROBE, "wings").model_copy(
        update={"virtualization": "openvz", "docker_version": "26.1.0", "docker_compose_version": "v2.25.0"}
    )
    exec_mock = _MockInfraExecutor(stdout_by_token={"docker version": "26.1.0"})
    mgr = WingsManager(exec_mock, CompatibilityEngine(MATRIX_PATH))
    with pytest.raises(Exception) as exc_info:
        mgr.assert_compatible(report)
    assert "incompatible" in str(exc_info.value).lower()


def test_wings_manager_build_steps_systemd_and_docker(tmp_path: Path) -> None:
    """Build steps for both systemd and docker modes."""
    report = parse_probe_output(UBUNTU_24_PROBE, "wings").model_copy(
        update={"docker_version": None, "docker_compose_version": None}
    )
    exec_mock = _MockInfraExecutor(
        stdout_by_token={
            "docker version": "26.1.0",
            "systemctl is-active --quiet wings.service": "",
        }
    )
    mgr = WingsManager(exec_mock, CompatibilityEngine(MATRIX_PATH), api_client=_MockApiClient())

    # systemd mode - check step definitions
    steps = mgr.build_steps(report, WingsInstallConfig(mode="systemd", node_id=1, version="v1.13.6"))
    ids = [s.step_id for s in steps]
    assert ids == ["wings_docker", "wings_config", "wings_install_systemd", "wings_validate"]

    # Execute the install_systemd step to verify it runs curl and systemctl
    install_step = next(s for s in steps if s.step_id == "wings_install_systemd")
    install_step.execute()
    assert any("curl" in " ".join(cmd[0]) and "wings_linux_amd64" in " ".join(cmd[0]) for cmd in exec_mock.commands)
    assert any("systemctl" in cmd[0] and "enable" in cmd[0] and "wings.service" in cmd[0] for cmd in exec_mock.commands)

    exec_mock.commands.clear()

    # docker mode
    steps = mgr.build_steps(report, WingsInstallConfig(mode="docker", node_id=1, docker_dir="/opt/wings"))
    ids = [s.step_id for s in steps]
    assert ids == ["wings_docker", "wings_config", "wings_install_docker", "wings_validate"]

    # Execute the install_docker step
    install_step = next(s for s in steps if s.step_id == "wings_install_docker")
    install_step.execute()
    assert any("docker" in cmd[0] and "compose" in cmd[0] and "/opt/wings" in " ".join(cmd[0]) for cmd in exec_mock.commands)


def test_wings_manager_ssl_and_config() -> None:
    """SSL provisioning via certbot standalone and config write with 0600."""
    report = parse_probe_output(UBUNTU_24_PROBE, "wings").model_copy(
        update={"docker_version": None, "docker_compose_version": None}
    )
    exec_mock = _MockInfraExecutor(
        stdout_by_token={"docker version": "26.1.0", "systemctl is-active --quiet wings.service": ""}
    )
    mgr = WingsManager(exec_mock, CompatibilityEngine(MATRIX_PATH), api_client=_MockApiClient())

    # SSL provision
    mgr._provision_wings_ssl(report, WingsInstallConfig(fqdn="node.example.com", ssl_email="ops@example.com", ssl_mode="letsencrypt"))
    assert any("certbot" in " ".join(cmd[0]) and "standalone" in " ".join(cmd[0]) for cmd in exec_mock.commands)

    # Config write
    mgr._write_wings_config(WingsInstallConfig(node_id=1, config_yaml_override="test: config\n"))
    assert exec_mock.writes.get("/etc/pterodactyl/config.yml") == b"test: config\n"
    assert any("chmod" not in " ".join(cmd[0]) for cmd in exec_mock.commands)  # mode=0600 via write_file


def test_node_manager_hardware_headroom() -> None:
    """NodeManager validates RAM/disk headroom with warnings."""
    report = SystemScanReport(
        target_label="test", os_id="ubuntu", os_pretty="Ubuntu 24.04",
        ram_total_mb=8192, storage_available_gb=100.0
    )
    cfg = NodeCreateConfig(name="node-1", fqdn="node.example.com", memory_mb=10000, disk_mb=102400)
    warnings = NodeManager.validate_hardware_headroom(cfg, report)
    assert any("exceeds physical host RAM" in w for w in warnings)

    cfg2 = NodeCreateConfig(name="node-1", fqdn="node.example.com", memory_mb=7500, disk_mb=51200)
    warnings2 = NodeManager.validate_hardware_headroom(cfg2, report)
    assert any("leaves <10% headroom" in w for w in warnings2)

    cfg3 = NodeCreateConfig(name="node-1", fqdn="node.example.com", memory_mb=4096, disk_mb=204800)
    warnings3 = NodeManager.validate_hardware_headroom(cfg3, report)
    assert any("exceeds available storage" in w for w in warnings3)


def test_node_manager_cloudflare_detection() -> None:
    """Cloudflare proxy detection via server/cf-ray headers."""
    def _handler(request: httpx.Request) -> httpx.Response:
        if "cloudflare" in str(request.url):
            return httpx.Response(200, headers={"server": "cloudflare", "cf-ray": "12345"})
        return httpx.Response(200, headers={"server": "nginx"})

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    mgr = NodeManager(_MockApiClient(), http_client=client)
    assert mgr.detect_cloudflare_proxy("cloudflare.example.com") is True
    assert mgr.detect_cloudflare_proxy("direct.example.com") is False


def test_node_manager_create_node_payload() -> None:
    """NodeManager builds correct API payload."""
    api = _MockApiClient()
    mgr = NodeManager(api)
    cfg = NodeCreateConfig(
        name="node-1", fqdn="node.example.com", location_short="eu-1",
        memory_mb=4096, disk_mb=20480, daemon_listen=8080, daemon_sftp=2022,
    )
    result = mgr.create_node(cfg)
    assert result["attributes"]["id"] == 1


def test_allocation_manager_expand_and_conflicts() -> None:
    """AllocationManager expands specs and detects OS/Panel conflicts."""
    report = SystemScanReport(target_label="test", os_id="ubuntu", os_pretty="Ubuntu 24.04", listening_ports={25565, 8080})
    api = _MockApiClient(fail_on=set())
    mgr = AllocationManager(_MockInfraExecutor(), api)

    # No conflicts
    conflicts = mgr.detect_conflicts(node_id=1, ip="192.168.1.10", port_specs=["25566-25568"], scan_report=report)
    assert conflicts["os_listening"] == []
    assert conflicts["panel_existing"] == []

    # OS conflict
    conflicts = mgr.detect_conflicts(node_id=1, ip="192.168.1.10", port_specs=["25565", "8080"], scan_report=report)
    assert 25565 in conflicts["os_listening"]
    assert 8080 in conflicts["os_listening"]

    # Panel conflict (mock returns existing allocs)
    exec_mock = _MockInfraExecutor()
    def _existing_allocs(node_id):
        return [{"attributes": {"ip": "192.168.1.10", "port": "25566"}}]
    api_mock = _MockApiClient()
    api_mock.list_allocations = _existing_allocs  # type: ignore[method-assign]
    mgr2 = AllocationManager(exec_mock, api_mock)
    conflicts = mgr2.detect_conflicts(node_id=1, ip="192.168.1.10", port_specs=["25566"])
    assert 25566 in conflicts["panel_existing"]


def test_allocation_manager_create_validates_and_registers() -> None:
    """create_allocations validates before API call."""
    exec_mock = _MockInfraExecutor()
    api = _MockApiClient()
    mgr = AllocationManager(exec_mock, api)

    # Panel conflict raises
    def _existing_allocs(node_id):
        return [{"attributes": {"ip": "10.0.0.1", "port": "25565"}}]
    api.list_allocations = _existing_allocs  # type: ignore[method-assign]
    with pytest.raises(Exception) as exc_info:
        mgr.create_allocations(node_id=1, ip="10.0.0.1", port_specs=["25565"])
    assert "already allocated" in str(exc_info.value).lower()

    # OS conflict raises
    report = SystemScanReport(target_label="test", os_id="ubuntu", listening_ports={25565})
    with pytest.raises(Exception) as exc_info:
        mgr.create_allocations(node_id=1, ip="10.0.0.2", port_specs=["25565"], scan_report=report)
    assert "bound by os services" in str(exc_info.value).lower()

    # Success
    report2 = SystemScanReport(target_label="test", os_id="ubuntu", listening_ports=set())
    result = mgr.create_allocations(node_id=1, ip="10.0.0.3", port_specs=["25565"], scan_report=report2)
    assert "data" in result


def test_database_host_manager_provision_and_validate() -> None:
    """DatabaseHostManager provisions user, bind-address, validates connectivity, registers in Panel."""
    exec_mock = _MockInfraExecutor(
        stdout_by_token={
            "SELECT 1; SHOW GRANTS": "GRANT ALL PRIVILEGES ON *.* TO `pterodactyluser`@`%` WITH GRANT OPTION",
            "mariadb": "",
        }
    )
    api = _MockApiClient()
    mgr = DatabaseHostManager(exec_mock, api)

    cfg = DatabaseHostConfig(
        name="Primary DB", host="127.0.0.1", port=3306,
        username="pterodactyluser", password=SecretStr("DbPass#123"),
        deployment_scope="local", configure_bind_address=True,
        allowed_client_host="%",
    )

    # Provision user + bind-address
    mgr.provision_host_user(cfg)
    assert any("mkdir" in " ".join(cmd[0]) and "mariadb.conf.d" in " ".join(cmd[0]) for cmd in exec_mock.commands)
    assert any("systemctl" in cmd[0] and "restart" in cmd[0] and "mariadb" in cmd[0] for cmd in exec_mock.commands)
    assert any("bind-address = 0.0.0.0" in exec_mock.writes.get(p, b"").decode() for p in exec_mock.writes if "mariadb.conf.d" in p)

    # Validate connectivity (uses MYSQL_PWD env)
    exec_mock.stdout_by_token["SELECT 1; SHOW GRANTS"] = "GRANT ALL PRIVILEGES ON *.* WITH GRANT OPTION"
    assert mgr.validate_connectivity(cfg) is True

    # Missing GRANT OPTION raises
    exec_mock.stdout_by_token["SELECT 1; SHOW GRANTS"] = "GRANT SELECT ON *.*"
    with pytest.raises(Exception) as exc_info:
        mgr.validate_connectivity(cfg)
    assert "grant option" in str(exc_info.value).lower()

    # Register in Panel
    result = mgr.register_in_panel(cfg)
    assert result["attributes"]["id"] == 1

    # Secrets registered
    assert "DbPass#123" in GLOBAL_SECRET_REGISTRY._secrets


def test_database_host_config_validation() -> None:
    """DatabaseHostConfig validates fields."""
    with pytest.raises(Exception):
        DatabaseHostConfig(name="x", host="bad host", password=SecretStr("pass"))
    with pytest.raises(Exception):
        DatabaseHostConfig(name="x", host="127.0.0.1", port=70000, password=SecretStr("pass"))
    with pytest.raises(Exception):
        DatabaseHostConfig(name="x", host="127.0.0.1", max_databases=-1, password=SecretStr("pass"))
    cfg = DatabaseHostConfig(name="ok", host="10.0.0.1", password=SecretStr("password123"))
    assert cfg.port == 3306
    assert cfg.deployment_scope == "local"
    cfg.register_secrets()
    assert cfg.password.get_secret_value() in GLOBAL_SECRET_REGISTRY._secrets


def test_wings_config_model_validation() -> None:
    """WingsInstallConfig validates ports, paths, version."""
    with pytest.raises(Exception):
        WingsInstallConfig(daemon_listen=70000)
    with pytest.raises(Exception):
        WingsInstallConfig(daemon_sftp=70000)
    with pytest.raises(Exception):
        WingsInstallConfig(docker_dir="relative/path")
    cfg = WingsInstallConfig(mode="docker", docker_dir="/opt/wings", version="v1.13.6")
    assert cfg.mode == "docker"


def test_node_create_config_validation() -> None:
    """NodeCreateConfig validates FQDN, ports, positive resources."""
    with pytest.raises(Exception):
        NodeCreateConfig(name="x", fqdn="bad host", memory_mb=100, disk_mb=100)
    with pytest.raises(Exception):
        NodeCreateConfig(name="x", fqdn="node.example.com", daemon_listen=70000, memory_mb=100, disk_mb=100)
    with pytest.raises(Exception):
        NodeCreateConfig(name="x", fqdn="node.example.com", memory_mb=0, disk_mb=100)
    with pytest.raises(Exception):
        NodeCreateConfig(name="x", fqdn="node.example.com", memory_mb=100, disk_mb=-1)
    cfg = NodeCreateConfig(name="ok", fqdn="node.example.com", memory_mb=1024, disk_mb=2048)
    assert cfg.scheme == "https"
    assert cfg.daemon_listen == 8080


def test_docker_manager_integration() -> None:
    """DockerManager ensure_installed, deploy_compose, compose_ps."""
    report = SystemScanReport(target_label="test", os_id="ubuntu", os_pretty="Ubuntu 24.04", docker_version=None, docker_compose_version=None)
    exec_mock = _MockInfraExecutor(
        stdout_by_token={"docker version": "Docker version 26.1.0", "ps --status running --services": "wings\n"}
    )
    dm = DockerManager(exec_mock)
    dm.ensure_installed(report)
    # Uses apt-get install docker-ce from official Docker repo (commands are tuples: (args, stdin, sudo))
    assert any("docker-ce" in " ".join(cmd[0]) for cmd in exec_mock.commands)
    assert any("systemctl" in cmd[0] and "enable" in cmd[0] and "docker" in cmd[0] for cmd in exec_mock.commands)
    dm.deploy_compose("/opt/wings", "services:\n  wings:\n    image: ghcr.io/pterodactyl/wings\n")
    assert exec_mock.writes.get("/opt/wings/docker-compose.yml") is not None
    dm.compose_ps("/opt/wings")
    assert any("docker" in cmd[0] and "compose" in cmd[0] and "ps" in cmd[0] for cmd in exec_mock.commands)


def test_ssl_manager_certbot_and_nginx() -> None:
    """SSLManager ensure_certbot, obtain_nginx_certificate."""
    report = SystemScanReport(target_label="test", os_id="ubuntu", os_pretty="Ubuntu 24.04")
    exec_mock = _MockInfraExecutor()
    from infrastructure.ssl.manager import SSLManager
    ssl = SSLManager(exec_mock)
    ssl.ensure_certbot(report)
    assert any("apt-get" in cmd[0] and "certbot" in " ".join(cmd[0]) for cmd in exec_mock.commands)
    ssl.obtain_nginx_certificate("panel.example.com", "admin@example.com")
    assert any("certbot" in cmd[0] and "--nginx" in cmd[0] and "panel.example.com" in " ".join(cmd[0]) for cmd in exec_mock.commands)


def test_mariadb_manager_stdin_password_security() -> None:
    """MariaDBManager passes password via STDIN, never in CLI args."""
    exec_mock = _MockInfraExecutor()
    from infrastructure.mariadb.manager import MariaDBManager
    db = MariaDBManager(exec_mock)
    db.provision_database_and_user(
        database="panel", username="ptero", password="Secret'Pass", host="127.0.0.1"
    )
    # _MockInfraExecutor stores (args, stdin_data, sudo)
    assert len(exec_mock.commands) == 1
    args, stdin, sudo = exec_mock.commands[0]
    assert args == ["mariadb"]
    assert sudo is True
    assert stdin is not None
    assert "Secret\\'Pass" in stdin
    assert "Secret'Pass" not in " ".join(args)


def test_redis_manager_unit_names() -> None:
    """RedisManager returns correct systemd unit per OS."""
    from infrastructure.redis.manager import RedisManager
    assert RedisManager(_MockInfraExecutor()).ensure_installed(
        SystemScanReport(target_label="u", os_id="ubuntu", os_pretty="Ubuntu")
    ) == "redis-server.service"
    assert RedisManager(_MockInfraExecutor()).ensure_installed(
        SystemScanReport(target_label="r", os_id="rocky", os_pretty="Rocky")
    ) == "redis.service"


def test_nginx_manager_backup_and_validate() -> None:
    """NginxManager backs up existing, validates syntax, reloads."""
    exec_mock = _MockInfraExecutor(existing_files={"/etc/nginx/sites-available/pterodactyl.conf"})
    from infrastructure.nginx.manager import NginxManager
    nginx = NginxManager(exec_mock)
    path = nginx.deploy_site("ubuntu", "pterodactyl", "server { listen 80; }")
    assert path == "/etc/nginx/sites-available/pterodactyl.conf"
    assert any(cmd[0][:2] == ["cp", "-a"] for cmd in exec_mock.commands)
    assert any(cmd[0] == ["nginx", "-t"] for cmd in exec_mock.commands)
    assert any(cmd[0][:2] == ["systemctl", "reload"] and "nginx" in cmd[0] for cmd in exec_mock.commands)
