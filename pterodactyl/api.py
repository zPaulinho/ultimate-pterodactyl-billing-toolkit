"""Version-aware Pterodactyl Application API client (strictly separating v1 and v2)."""

from __future__ import annotations

from typing import Any, Literal

import httpx
from pydantic import SecretStr

from core.exceptions import HostingDeployerError
from core.security import GLOBAL_SECRET_REGISTRY


class PterodactylApiError(HostingDeployerError):
    """Raised when a Pterodactyl API request fails."""


class BasePterodactylApiClient:
    """Shared HTTPX client with strict TLS verification and secret-safe auth."""

    accept_header: str = "application/json"

    def __init__(
        self,
        panel_url: str,
        api_key: SecretStr,
        *,
        http_client: httpx.Client | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.panel_url = panel_url.rstrip("/")
        self._api_key = api_key
        GLOBAL_SECRET_REGISTRY.register(api_key.get_secret_value())
        self._external_client = http_client
        self._timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key.get_secret_value()}",
            "Content-Type": "application/json",
            "Accept": self.accept_header,
        }

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.panel_url}{path}"
        try:
            if self._external_client is not None:
                resp = self._external_client.request(
                    method, url, headers=self._headers(), json=json_body, params=params, timeout=self._timeout
                )
            else:
                with httpx.Client(timeout=self._timeout, verify=True) as client:
                    resp = client.request(
                        method, url, headers=self._headers(), json=json_body, params=params
                    )
        except httpx.HTTPError as exc:
            raise PterodactylApiError(
                f"Failed to reach Pterodactyl API at {url}: {exc}",
                remediation="Verify Panel URL, DNS resolution, and TLS certificate validity.",
                cause=exc,
            ) from exc

        if resp.status_code >= 400:
            raise PterodactylApiError(
                f"Pterodactyl API {method} {path} returned HTTP {resp.status_code}: {resp.text[:300]}"
            )
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    # Shared Application API endpoints across v1 and v2
    def list_locations(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/locations").get("data", [])

    def create_location(self, short_code: str, description: str) -> dict[str, Any]:
        return self.request(
            "POST",
            "/api/application/locations",
            json_body={"short": short_code, "long": description},
        )

    def list_nodes(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/nodes").get("data", [])

    def create_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/application/nodes", json_body=payload)

    def get_node_configuration(self, node_id: int) -> dict[str, Any]:
        return self.request("GET", f"/api/application/nodes/{node_id}/configuration")

    def list_allocations(self, node_id: int) -> list[dict[str, Any]]:
        return self.request("GET", f"/api/application/nodes/{node_id}/allocations").get("data", [])

    def create_allocations(self, node_id: int, ip: str, ports: list[str]) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/application/nodes/{node_id}/allocations",
            json_body={"ip": ip, "ports": ports},
        )

    def list_database_hosts(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/database-hosts").get("data", [])

    def create_database_host(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/application/database-hosts", json_body=payload)

    def list_users(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/users").get("data", [])


class V1ApiAdapter(BasePterodactylApiClient):
    """Pterodactyl Panel v1.x Application API adapter."""

    accept_header = "Application/vnd.pterodactyl.v1+json"

    def list_nests(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/nests").get("data", [])

    def list_eggs(self, nest_id: int) -> list[dict[str, Any]]:
        return self.request("GET", f"/api/application/nests/{nest_id}/eggs").get("data", [])


class V2ApiAdapter(BasePterodactylApiClient):
    """Pterodactyl Panel v2.0 Application API adapter (uses /eggs and Tags instead of /nests)."""

    accept_header = "application/json"

    def list_eggs(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/application/eggs").get("data", [])


def create_api_client(
    version_line: Literal["v1", "v2"],
    panel_url: str,
    api_key: SecretStr,
    *,
    http_client: httpx.Client | None = None,
) -> BasePterodactylApiClient:
    """Factory returning the version-appropriate Pterodactyl API adapter."""
    if version_line == "v1":
        return V1ApiAdapter(panel_url, api_key, http_client=http_client)
    return V2ApiAdapter(panel_url, api_key, http_client=http_client)
