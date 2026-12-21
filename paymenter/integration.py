"""Paymenter <-> Pterodactyl integration validation and diagnostics."""

from __future__ import annotations

from typing import Literal

import httpx
from pydantic import BaseModel

from core.exceptions import CompatibilityError, HostingDeployerError, ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator
from deployment.base import CommandExecutor
from paymenter.models import PaymenterPterodactylIntegrationConfig
from paymenter.version_manager import (
    normalize_paymenter_version,
    paymenter_supports_pterodactyl_v2,
)
from pterodactyl.api import (
    BasePterodactylApiClient,
    V2ApiAdapter,
    create_api_client,
)

# Verified Application API scopes from research/paymenter/extensions/README.md.
PTERODACTYL_REQUIRED_SCOPES: dict[str, dict[str, tuple[str, ...]]] = {
    "v1": {
        "read_write": ("Allocations", "Eggs", "Locations", "Nodes", "Servers", "Users"),
    },
    "v2": {
        "read_write": ("Allocations", "Eggs", "Locations", "Nodes", "Servers", "Users"),
        "read": ("Tags",),
    },
}

_DRIVER_RELATIVE_PATH = "extensions/Servers/Pterodactyl/Pterodactyl.php"
_CONTAINER_DRIVER_PATH = f"/app/{_DRIVER_RELATIVE_PATH}"


class IntegrationDiagnostic(BaseModel):
    """Result of a single Paymenter / Pterodactyl integration health check."""

    name: str
    ok: bool
    status: Literal["PASS", "FAIL"]
    message: str
    remediation: str | None = None


class PaymenterIntegrationManager:
    """Validates the built-in Pterodactyl driver, queue worker, permissions, and API."""

    def __init__(
        self,
        executor: CommandExecutor,
        *,
        install_dir: str = "/var/www/paymenter",
        web_user: str = "www-data",
        paymenter_version: str = "v1.6.1",
        docker_project_dir: str | None = None,
    ) -> None:
        self.executor = executor
        self.install_dir = InputValidator.validate_posix_path(install_dir)
        self.web_user = InputValidator.validate_username(web_user)
        self.paymenter_version = normalize_paymenter_version(paymenter_version)
        self.docker_project_dir = (
            InputValidator.validate_posix_path(docker_project_dir)
            if docker_project_dir
            else None
        )

    @staticmethod
    def required_scopes(panel_version: Literal["v1", "v2"]) -> dict[str, tuple[str, ...]]:
        """Return required Pterodactyl Application API scopes for a Panel version."""
        try:
            return {
                access: tuple(scopes)
                for access, scopes in PTERODACTYL_REQUIRED_SCOPES[panel_version].items()
            }
        except KeyError as exc:
            raise ValidationError(f"Unsupported Pterodactyl panel version: {panel_version!r}") from exc

    def assert_panel_supported(self, panel_version: Literal["v1", "v2"]) -> None:
        """Block Panel v2 integration on Paymenter releases older than v1.6.0."""
        if panel_version == "v2" and not paymenter_supports_pterodactyl_v2(self.paymenter_version):
            raise CompatibilityError(
                f"Paymenter {self.paymenter_version} does not support Pterodactyl Panel v2; "
                "Panel v2 requires Paymenter >= v1.6.0 (removed /api/application/nests).",
                remediation="Upgrade Paymenter to v1.6.0+ or connect it to a Pterodactyl Panel v1.",
            )

    @property
    def _is_docker(self) -> bool:
        return self.docker_project_dir is not None

    @property
    def _compose_path(self) -> str:
        assert self.docker_project_dir is not None
        return f"{self.docker_project_dir.rstrip('/')}/docker-compose.yml"

    def check_queue_worker(self) -> IntegrationDiagnostic:
        """Verify paymenter.service (native) or the Paymenter container (Docker)."""
        if self._is_docker:
            res = self.executor.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    self._compose_path,
                    "ps",
                    "--status",
                    "running",
                    "--services",
                ],
                sudo=True,
                read_only=True,
                check=False,
            )
            ok = res.ok and "paymenter" in res.stdout.split()
            return IntegrationDiagnostic(
                name="Queue worker",
                ok=ok,
                status="PASS" if ok else "FAIL",
                message=(
                    "Paymenter Docker container is running; queue worker is supervised "
                    "inside the container."
                    if ok
                    else "Paymenter Docker container is not reported as running."
                ),
                remediation=None
                if ok
                else "Run `docker compose up -d` and inspect container logs.",
            )

        res = self.executor.run(
            ["systemctl", "is-active", "--quiet", "paymenter.service"],
            sudo=True,
            read_only=True,
            check=False,
        )
        return IntegrationDiagnostic(
            name="Queue worker",
            ok=res.ok,
            status="PASS" if res.ok else "FAIL",
            message=(
                "paymenter.service is active (queue:work running)."
                if res.ok
                else "paymenter.service is inactive; server provisioning/suspension jobs stay queued."
            ),
            remediation=None
            if res.ok
            else "Run `systemctl enable --now paymenter.service` and inspect journalctl.",
        )

    def check_driver(self) -> IntegrationDiagnostic:
        """Verify the built-in Pterodactyl server driver exists in the installation."""
        if self._is_docker:
            res = self.executor.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    self._compose_path,
                    "exec",
                    "-T",
                    "paymenter",
                    "test",
                    "-f",
                    _CONTAINER_DRIVER_PATH,
                ],
                sudo=True,
                read_only=True,
                check=False,
            )
            ok = res.ok
            location = _CONTAINER_DRIVER_PATH
        else:
            location = f"{self.install_dir.rstrip('/')}/{_DRIVER_RELATIVE_PATH}"
            ok = self.executor.file_exists(location)
        return IntegrationDiagnostic(
            name="Pterodactyl driver",
            ok=ok,
            status="PASS" if ok else "FAIL",
            message=(
                f"Built-in Pterodactyl server driver found at {location}."
                if ok
                else f"Built-in Pterodactyl server driver missing at {location}; integration cannot be assumed."
            ),
            remediation=None
            if ok
            else "Restore the official Paymenter release extensions/Servers/Pterodactyl directory.",
        )

    def check_storage_permissions(self) -> IntegrationDiagnostic:
        """Verify the web-server user can write to paymenter/storage."""
        if self._is_docker:
            res = self.executor.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    self._compose_path,
                    "exec",
                    "-T",
                    "paymenter",
                    "su-exec",
                    "nginx",
                    "test",
                    "-w",
                    "/app/storage",
                ],
                sudo=True,
                read_only=True,
                check=False,
            )
            owner = "nginx"
        else:
            res = self.executor.run(
                [
                    "runuser",
                    "-u",
                    self.web_user,
                    "--",
                    "test",
                    "-w",
                    f"{self.install_dir.rstrip('/')}/storage",
                ],
                sudo=True,
                read_only=True,
                check=False,
            )
            owner = self.web_user
        return IntegrationDiagnostic(
            name="Storage permissions",
            ok=res.ok,
            status="PASS" if res.ok else "FAIL",
            message=(
                f"storage/ is writable by {owner}."
                if res.ok
                else f"storage/ is not writable by {owner}; a common cause of silent provisioning failures."
            ),
            remediation=None
            if res.ok
            else f"Run `chown -R {owner}:{owner} {self.install_dir.rstrip('/')}/storage` and `chmod -R 755`.",
        )

    def check_panel_version_compatibility(
        self,
        panel_version: Literal["v1", "v2"],
    ) -> IntegrationDiagnostic:
        """Validate the Paymenter version against the targeted Pterodactyl Panel version."""
        try:
            self.assert_panel_supported(panel_version)
        except CompatibilityError as exc:
            return IntegrationDiagnostic(
                name="Panel version compatibility",
                ok=False,
                status="FAIL",
                message=exc.message,
                remediation=exc.remediation,
            )
        extra = " (also requires Tags read scope)" if panel_version == "v2" else ""
        return IntegrationDiagnostic(
            name="Panel version compatibility",
            ok=True,
            status="PASS",
            message=f"Paymenter {self.paymenter_version} supports Pterodactyl Panel {panel_version}{extra}.",
        )

    def check_api_connection(
        self,
        integration: PaymenterPterodactylIntegrationConfig,
        *,
        http_client: httpx.Client | None = None,
    ) -> IntegrationDiagnostic:
        """Validate Pterodactyl Application API reachability using read-only GET calls."""
        compat = self.check_panel_version_compatibility(integration.panel_version)
        if not compat.ok:
            return compat
        try:
            client: BasePterodactylApiClient = create_api_client(
                integration.panel_version,
                integration.panel_url,
                integration.api_key,
                http_client=http_client,
            )
            client.list_locations()
            client.list_nodes()
            client.list_users()
            if isinstance(client, V2ApiAdapter):
                client.list_eggs()
        except HostingDeployerError as exc:
            message = GLOBAL_SECRET_REGISTRY.redact(exc.message)
            if exc.remediation:
                message = f"{message} ({GLOBAL_SECRET_REGISTRY.redact(exc.remediation)})"
            return IntegrationDiagnostic(
                name="Pterodactyl API",
                ok=False,
                status="FAIL",
                message=message,
                remediation=(
                    "Verify panel_url, the ptla_ Application API key, and read/write scopes: "
                    + ", ".join(PTERODACTYL_REQUIRED_SCOPES[integration.panel_version]["read_write"])
                    + (
                        "; read: Tags"
                        if integration.panel_version == "v2"
                        else ""
                    )
                    + "."
                ),
            )
        except Exception as exc:  # pragma: no cover - defensive redaction boundary
            return IntegrationDiagnostic(
                name="Pterodactyl API",
                ok=False,
                status="FAIL",
                message=GLOBAL_SECRET_REGISTRY.redact(f"Unexpected API validation error: {exc}"),
            )
        scopes = self.required_scopes(integration.panel_version)
        scope_text = ", ".join(scopes["read_write"])
        if "read" in scopes:
            scope_text += f"; read: {', '.join(scopes['read'])}"
        return IntegrationDiagnostic(
            name="Pterodactyl API",
            ok=True,
            status="PASS",
            message=(
                f"Pterodactyl Panel {integration.panel_version} Application API reachable at "
                f"{integration.panel_url}. Required key scopes: {scope_text}."
            ),
        )

    def assert_api_connection(
        self,
        integration: PaymenterPterodactylIntegrationConfig,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        """Raise CompatibilityError when the Pterodactyl API validation fails."""
        diag = self.check_api_connection(integration, http_client=http_client)
        if not diag.ok:
            raise CompatibilityError(diag.message, remediation=diag.remediation)

    def run_all_diagnostics(
        self,
        *,
        integration: PaymenterPterodactylIntegrationConfig | None = None,
        http_client: httpx.Client | None = None,
        include_api: bool = True,
    ) -> list[IntegrationDiagnostic]:
        """Run local service/driver/storage checks plus optional API validation."""
        diagnostics = [
            self.check_queue_worker(),
            self.check_driver(),
            self.check_storage_permissions(),
        ]
        if integration is not None:
            diagnostics.append(self.check_panel_version_compatibility(integration.panel_version))
            if include_api:
                diagnostics.append(self.check_api_connection(integration, http_client=http_client))
        return diagnostics
