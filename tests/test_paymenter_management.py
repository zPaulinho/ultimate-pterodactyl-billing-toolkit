"""Tests for Paymenter integration diagnostics, API client, themes, and extensions."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from core.exceptions import CompatibilityError, SecurityError, ValidationError
from core.security import GLOBAL_SECRET_REGISTRY
from deployment.base import CommandExecutor, CommandResult
from paymenter.api import PaymenterApiClient, PaymenterApiError
from paymenter.extensions import PaymenterExtensionManager
from paymenter.integration import PaymenterIntegrationManager
from paymenter.models import PaymenterPterodactylIntegrationConfig
from paymenter.themes import PaymenterThemeManager


class _ManagementExecutor(CommandExecutor):
    is_local = False

    def __init__(
        self,
        *,
        existing_files: set[str] | None = None,
        stdout_by_token: dict[str, str] | None = None,
    ) -> None:
        self.commands: list[list[str]] = []
        self.existing_files = set(existing_files or ())
        self.stdout_by_token = stdout_by_token or {}

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        joined = " ".join(cmd)
        for token, stdout in self.stdout_by_token.items():
            if token in joined:
                return CommandResult(command=cmd, exit_code=0, stdout=stdout, stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return ""

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        self.existing_files.add(remote_path)

    def file_exists(self, remote_path: str) -> bool:
        return remote_path in self.existing_files

    def target_label(self) -> str:
        return "root@203.0.113.30:22"


def _integration(panel_version: str = "v2", key: str = "ptla_livekey1234567890") -> PaymenterPterodactylIntegrationConfig:
    return PaymenterPterodactylIntegrationConfig(
        panel_version=panel_version,  # type: ignore[arg-type]
        panel_url="https://panel.example.com",
        api_key=SecretStr(key),
    )


def test_paymenter_integration_scopes_and_version_gate() -> None:
    assert PaymenterIntegrationManager.required_scopes("v1") == {
        "read_write": ("Allocations", "Eggs", "Locations", "Nodes", "Servers", "Users")
    }
    v2_scopes = PaymenterIntegrationManager.required_scopes("v2")
    assert v2_scopes["read_write"] == ("Allocations", "Eggs", "Locations", "Nodes", "Servers", "Users")
    assert v2_scopes["read"] == ("Tags",)

    old_mgr = PaymenterIntegrationManager(
        _ManagementExecutor(),
        install_dir="/var/www/paymenter",
        paymenter_version="v1.5.9",
    )
    old_mgr.assert_panel_supported("v1")
    with pytest.raises(CompatibilityError):
        old_mgr.assert_panel_supported("v2")

    new_mgr = PaymenterIntegrationManager(
        _ManagementExecutor(),
        install_dir="/var/www/paymenter",
        paymenter_version="v1.6.0",
    )
    new_mgr.assert_panel_supported("v2")
    compat = new_mgr.check_panel_version_compatibility("v2")
    assert compat.ok is True and compat.status == "PASS"
    assert "Tags" in compat.message


def test_paymenter_integration_local_and_docker_diagnostics() -> None:
    driver_path = "/var/www/paymenter/extensions/Servers/Pterodactyl/Pterodactyl.php"
    native_exec = _ManagementExecutor(existing_files={driver_path})
    native = PaymenterIntegrationManager(
        native_exec,
        install_dir="/var/www/paymenter",
        web_user="www-data",
        paymenter_version="v1.6.1",
    )
    diagnostics = native.run_all_diagnostics()
    assert [d.name for d in diagnostics] == ["Queue worker", "Pterodactyl driver", "Storage permissions"]
    assert all(d.ok and d.status == "PASS" for d in diagnostics)
    assert any("systemctl" in cmd and "paymenter.service" in cmd for cmd in native_exec.commands)
    assert any(cmd[0] == "runuser" and "test" in cmd and "-w" in cmd for cmd in native_exec.commands)

    docker_exec = _ManagementExecutor(
        stdout_by_token={"ps --status running --services": "paymenter\n"}
    )
    docker = PaymenterIntegrationManager(
        docker_exec,
        install_dir="/srv/paymenter",
        paymenter_version="v1.6.1",
        docker_project_dir="/srv/paymenter",
    )
    docker_diags = docker.run_all_diagnostics()
    assert all(d.ok for d in docker_diags)
    assert any("docker" in cmd and "ps" in cmd for cmd in docker_exec.commands)
    assert any("su-exec" in cmd and "test -w" in " ".join(cmd) for cmd in docker_exec.commands)

    # Failing queue unit surfaces actionable remediation.
    failing_exec = _ManagementExecutor(existing_files={driver_path})
    failing_exec.run = lambda args, **kwargs: CommandResult(  # type: ignore[method-assign]
        command=list(args), exit_code=3, stdout="", stderr="inactive"
    )
    failing = PaymenterIntegrationManager(failing_exec, install_dir="/var/www/paymenter")
    queue_diag = failing.check_queue_worker()
    assert queue_diag.ok is False and queue_diag.status == "FAIL"
    assert queue_diag.remediation and "systemctl enable --now paymenter.service" in queue_diag.remediation


def test_paymenter_integration_api_validation_and_redaction() -> None:
    key = "ptla_supersecretkey987654321"
    seen_paths: list[str] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {key}"
        seen_paths.append(request.url.path)
        return httpx.Response(200, json={"data": []})

    mgr = PaymenterIntegrationManager(
        _ManagementExecutor(),
        paymenter_version="v1.6.1",
    )
    diag = mgr.check_api_connection(
        _integration("v2", key),
        http_client=httpx.Client(transport=httpx.MockTransport(_ok_handler)),
    )
    assert diag.ok is True and diag.status == "PASS"
    assert seen_paths == [
        "/api/application/locations",
        "/api/application/nodes",
        "/api/application/users",
        "/api/application/eggs",
    ]
    assert key not in diag.message
    assert key not in GLOBAL_SECRET_REGISTRY.redact(f"attempt with {key}")

    def _forbidden_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text=f"Forbidden for token {key}")

    failure = mgr.check_api_connection(
        _integration("v2", key),
        http_client=httpx.Client(transport=httpx.MockTransport(_forbidden_handler)),
    )
    assert failure.ok is False and failure.status == "FAIL"
    assert key not in failure.message
    assert failure.remediation and "Allocations" in failure.remediation and "Tags" in failure.remediation

    # Blocked before any HTTP call when Paymenter is too old for Panel v2.
    called = {"count": 0}

    def _must_not_call(request: httpx.Request) -> httpx.Response:
        called["count"] += 1
        return httpx.Response(500)

    old_mgr = PaymenterIntegrationManager(_ManagementExecutor(), paymenter_version="v1.5.9")
    blocked = old_mgr.check_api_connection(
        _integration("v2", key),
        http_client=httpx.Client(transport=httpx.MockTransport(_must_not_call)),
    )
    assert blocked.ok is False
    assert called["count"] == 0


def test_paymenter_api_client_json_api_and_error_redaction() -> None:
    token = "pay_secret_token_12345"

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/admin/invoices"
        assert request.url.params.get("page") == "2"
        assert request.url.params.get("per_page") == "10"
        assert request.url.params.get("sort") == "-created_at"
        assert request.url.params.get("include") == "user"
        assert request.url.params.get("filter[status]") == "paid"
        assert request.headers["Authorization"] == f"Bearer {token}"
        return httpx.Response(200, json={"data": [{"id": "inv_1"}]})

    client = PaymenterApiClient(
        "https://billing.example.com/api",
        SecretStr(token),
        http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
    )
    payload = client.list_resource(
        "admin/invoices",
        page=2,
        per_page=10,
        sort="-created_at",
        include="user",
        filters={"status": "paid"},
    )
    assert payload == {"data": [{"id": "inv_1"}]}

    def _error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text=f"server error leaking {token}")

    err_client = PaymenterApiClient(
        "https://billing.example.com",
        SecretStr(token),
        http_client=httpx.Client(transport=httpx.MockTransport(_error_handler)),
    )
    with pytest.raises(PaymenterApiError) as exc_info:
        err_client.request("GET", "admin/invoices")
    assert token not in exc_info.value.message

    def _html_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    bad_client = PaymenterApiClient(
        "https://billing.example.com",
        SecretStr(token),
        http_client=httpx.Client(transport=httpx.MockTransport(_html_handler)),
    )
    with pytest.raises(PaymenterApiError):
        bad_client.request("GET", "admin/invoices")


def test_paymenter_theme_scaffold_build_and_restore() -> None:
    executor = _ManagementExecutor(
        stdout_by_token={
            "ls -1": "default\nnebula-dark\n",
            "node --version": "v22.11.0\n",
        }
    )
    themes = PaymenterThemeManager(executor, "/var/www/paymenter", web_user="www-data")

    assert themes.list_themes() == ["default", "nebula-dark"]
    created = themes.create_theme("Nebula Dark", "Antonio <ops@example.com>")
    assert created == "nebula-dark"
    joined = [" ".join(cmd) for cmd in executor.commands]
    assert any("app:theme:create -- nebula-dark" in line and "Antonio" in line for line in joined)
    assert any(cmd[:2] == ["chown", "-R"] and "www-data:www-data" in cmd for cmd in executor.commands)

    themes.build_theme("Nebula Dark")
    joined = [" ".join(cmd) for cmd in executor.commands]
    assert any("npm install && npm run build nebula-dark" in line for line in joined)

    themes.restore_default_theme()
    assert any("app:settings:change theme default" in " ".join(cmd) for cmd in executor.commands)

    with pytest.raises(ValidationError):
        themes.create_theme("Invalid/Theme!", "Author")
    with pytest.raises(ValidationError):
        themes.create_theme("valid-theme", "bad\ncontrol")

    # Native builds require Node.js v22+.
    old_node_exec = _ManagementExecutor(stdout_by_token={"node --version": "v20.11.0\n"})
    old_node = PaymenterThemeManager(old_node_exec, "/var/www/paymenter")
    with pytest.raises(CompatibilityError):
        old_node.build_theme("nebula-dark")


def test_paymenter_theme_docker_commands() -> None:
    executor = _ManagementExecutor()
    themes = PaymenterThemeManager(
        executor,
        "/srv/paymenter",
        web_user="nginx",
        docker=True,
    )
    themes.create_theme("Nebula Dark", "Antonio")
    themes.build_theme("nebula-dark")
    joined = [" ".join(cmd) for cmd in executor.commands]
    compose = "/srv/paymenter/docker-compose.yml"
    assert any(
        "docker compose -f /srv/paymenter/docker-compose.yml exec -T paymenter php artisan app:theme:create -- nebula-dark Antonio"
        in line
        for line in joined
    )
    assert any(
        f"docker compose -f {compose} --profile build run --rm asset-builder npm install" == line
        for line in joined
    )
    assert any(
        f"docker compose -f {compose} --profile build run --rm asset-builder npm run build nebula-dark" == line
        for line in joined
    )
    assert any("chown -R nginx:nginx /app/themes/nebula-dark" in line for line in joined)


def test_paymenter_extension_zip_approval_backup_and_traversal_guard() -> None:
    executor = _ManagementExecutor(
        stdout_by_token={"unzip -Z1": "Paymenter.php\ncomposer.json\n"}
    )
    extensions = PaymenterExtensionManager(executor, "/var/www/paymenter", web_user="www-data")

    # Explicit approval is mandatory.
    with pytest.raises(SecurityError):
        extensions.install_from_zip("/tmp/pterodactyl.zip", "server", "Pterodactyl")

    approvals: list[tuple[str, str, str]] = []

    def _approve(folder: str, name: str, archive: str) -> bool:
        approvals.append((folder, name, archive))
        return True

    target = extensions.install_from_zip(
        "/tmp/pterodactyl.zip",
        "server",
        "Pterodactyl",
        approve_callback=_approve,
    )
    assert target == "/var/www/paymenter/extensions/Servers/Pterodactyl"
    assert approvals == [("Servers", "Pterodactyl", "/tmp/pterodactyl.zip")]
    joined = [" ".join(cmd) for cmd in executor.commands]
    assert any("unzip -o -q /tmp/pterodactyl.zip -d /var/www/paymenter/extensions/Servers/Pterodactyl" in line for line in joined)
    assert any("chown -R www-data:www-data /var/www/paymenter/extensions/Servers/Pterodactyl" in line for line in joined)

    # Existing extension target is backed up before overwrite.
    existing_exec = _ManagementExecutor(
        existing_files={"/var/www/paymenter/extensions/Servers/Pterodactyl"},
        stdout_by_token={"unzip -Z1": "Paymenter.php\n"},
    )
    existing = PaymenterExtensionManager(existing_exec, "/var/www/paymenter")
    existing.install_from_zip(
        "/tmp/pterodactyl.zip",
        "servers",
        "Pterodactyl",
        approve_callback=_approve,
    )
    tar_cmds = [cmd for cmd in existing_exec.commands if cmd[0] == "tar" and cmd[1] == "-czf"]
    assert len(tar_cmds) == 1
    assert "/var/backups/paymenter-ext-Pterodactyl-" in tar_cmds[0][2]
    assert tar_cmds[0][-1] == "Servers/Pterodactyl"

    # Path traversal entries are rejected before approval/execution.
    approvals.clear()
    traversal_exec = _ManagementExecutor(
        stdout_by_token={"unzip -Z1": "../evil.php\n"}
    )
    traversal = PaymenterExtensionManager(traversal_exec, "/var/www/paymenter")
    with pytest.raises(SecurityError):
        traversal.install_from_zip(
            "/tmp/evil.zip",
            "gateway",
            "Evil",
            approve_callback=_approve,
        )
    assert approvals == []

    with pytest.raises(ValidationError):
        extensions.install_from_zip("/tmp/x.zip", "unknown-category", "Name", approve_callback=_approve)
    with pytest.raises(ValidationError):
        extensions.install_from_zip("/tmp/x.zip", "server", "bad name", approve_callback=_approve)


def test_paymenter_extension_install_hook_and_disable() -> None:
    executor = _ManagementExecutor()
    extensions = PaymenterExtensionManager(executor, "/var/www/paymenter")
    extensions.install_hook("Servers", "Pterodactyl")
    extensions.disable("Pterodactyl")
    joined = [" ".join(cmd) for cmd in executor.commands]
    assert any("php artisan app:extension:install server Pterodactyl" in line for line in joined)
    assert any("php artisan app:extension:disable Pterodactyl" in line for line in joined)
