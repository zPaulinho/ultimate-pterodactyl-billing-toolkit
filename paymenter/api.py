"""Paymenter REST API client (`/api`, Bearer token, JSON:API query conventions)."""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import SecretStr

from core.exceptions import HostingDeployerError, ValidationError
from core.security import GLOBAL_SECRET_REGISTRY


class PaymenterApiError(HostingDeployerError):
    """Raised when a Paymenter API request fails."""


class PaymenterApiClient:
    """Minimal authenticated JSON:API client for Paymenter.

    Endpoint availability differs between admin/client resources across Paymenter
    releases; callers pass paths verified against the installed release's API docs
    (e.g. `admin/invoices`, `admin/users`) or a full `/api/...` path.
    """

    def __init__(
        self,
        base_url: str,
        token: SecretStr,
        *,
        http_client: httpx.Client | None = None,
        timeout: float = 15.0,
    ) -> None:
        cleaned = base_url.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValidationError("Paymenter base URL must start with http:// or https://.")
        if cleaned.endswith("/api"):
            cleaned = cleaned[: -len("/api")]
        self.base_url = cleaned
        self._token = token
        GLOBAL_SECRET_REGISTRY.register(token.get_secret_value())
        self._external_client = http_client
        self._timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token.get_secret_value()}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _normalize_path(path: str) -> str:
        cleaned = path.strip()
        if not cleaned:
            raise ValidationError("Paymenter API path cannot be empty.")
        if cleaned.startswith("/api/"):
            return cleaned
        if cleaned.startswith("api/"):
            return f"/{cleaned}"
        return f"/api/{cleaned.lstrip('/')}"

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute an authenticated request and return the decoded JSON payload."""
        api_path = self._normalize_path(path)
        url = f"{self.base_url}{api_path}"
        try:
            if self._external_client is not None:
                resp = self._external_client.request(
                    method.upper(),
                    url,
                    headers=self._headers(),
                    params=params,
                    json=json_body,
                    timeout=self._timeout,
                )
            else:
                with httpx.Client(timeout=self._timeout, verify=True) as client:
                    resp = client.request(
                        method.upper(),
                        url,
                        headers=self._headers(),
                        params=params,
                        json=json_body,
                    )
        except httpx.HTTPError as exc:
            raise PaymenterApiError(
                GLOBAL_SECRET_REGISTRY.redact(
                    f"Failed to reach Paymenter API at {url}: {exc}"
                ),
                remediation="Verify the Paymenter URL, DNS resolution, and TLS certificate.",
                cause=exc,
            ) from exc

        if resp.status_code >= 400:
            snippet = GLOBAL_SECRET_REGISTRY.redact(resp.text[:300])
            raise PaymenterApiError(
                f"Paymenter API {method.upper()} {api_path} returned HTTP {resp.status_code}: {snippet}",
                remediation="Verify the API token, resource path, and permissions.",
            )
        if resp.status_code == 204 or not resp.content:
            return {}
        try:
            payload = resp.json()
        except ValueError as exc:
            raise PaymenterApiError(
                f"Paymenter API {method.upper()} {api_path} returned a non-JSON response.",
                remediation="Verify you are targeting a Paymenter installation with the REST API enabled.",
                cause=exc,
            ) from exc
        return payload if isinstance(payload, dict) else {"data": payload}

    def list_resource(
        self,
        resource: str,
        *,
        page: int | None = None,
        per_page: int | None = None,
        sort: str | None = None,
        include: str | None = None,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """GET a JSON:API resource with pagination, sorting, includes, and filters."""
        params: dict[str, Any] = {}
        if page is not None:
            params["page"] = page
        if per_page is not None:
            params["per_page"] = per_page
        if sort:
            params["sort"] = sort
        if include:
            params["include"] = include
        for key, value in (filters or {}).items():
            params[f"filter[{key}]"] = value
        return self.request("GET", resource, params=params or None)
