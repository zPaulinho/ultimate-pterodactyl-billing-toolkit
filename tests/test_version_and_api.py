"""Tests for PterodactylVersionManager and version-separated API adapters."""

from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr

from pterodactyl.api import PterodactylApiError, V1ApiAdapter, V2ApiAdapter, create_api_client
from pterodactyl.version_manager import PterodactylVersionManager


def test_version_manager_live_and_offline_fallback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "pterodactyl/panel" in str(request.url):
            return httpx.Response(
                200,
                json=[
                    {"tag_name": "v2.0.1", "published_at": "2026-12-15T10:00:00Z", "prerelease": False, "draft": False},
                    {"tag_name": "v1.12.1", "published_at": "2026-12-10T10:00:00Z", "prerelease": False, "draft": False},
                ],
            )
        return httpx.Response(
            200,
            json=[
                {"tag_name": "v1.13.7", "published_at": "2026-12-12T10:00:00Z", "prerelease": False, "draft": False}
            ],
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    mgr = PterodactylVersionManager(http_client=client)
    versions = mgr.get_available_versions(fetch_remote=True)
    assert versions["v1"].version == "v1.12.1"
    assert versions["v1"].source == "github-api-live"
    assert versions["v2"].version == "v2.0.1"
    assert versions["wings"].version == "v1.13.7"

    offline = PterodactylVersionManager().get_available_versions(fetch_remote=False)
    assert offline["v1"].version == "v1.12.0"
    assert offline["v2"].version == "v2.0.0"
    assert offline["wings"].version == "v1.13.6"
    assert (
        PterodactylVersionManager.download_url_for_panel("v1.12.0")
        == "https://github.com/pterodactyl/panel/releases/download/v1.12.0/panel.tar.gz"
    )


def test_api_adapters_v1_vs_v2_headers_and_endpoints() -> None:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.url.path == "/api/application/nests" and request.url.host == "panel.example.com":
            return httpx.Response(200, json={"data": [{"attributes": {"id": 1}}]})
        if request.url.path == "/api/application/eggs" and request.url.host == "panel2.example.com":
            return httpx.Response(200, json={"data": [{"attributes": {"id": 5}}]})
        return httpx.Response(404, text="Not Found")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    v1 = create_api_client("v1", "https://panel.example.com/", SecretStr("ptla_secret_v1"), http_client=client)
    assert isinstance(v1, V1ApiAdapter)
    assert v1.list_nests() == [{"attributes": {"id": 1}}]
    assert seen_requests[-1].headers["Accept"] == "Application/vnd.pterodactyl.v1+json"

    v2 = create_api_client("v2", "https://panel2.example.com", SecretStr("ptla_secret_v2"), http_client=client)
    assert isinstance(v2, V2ApiAdapter)
    assert v2.list_eggs() == [{"attributes": {"id": 5}}]
    assert seen_requests[-1].headers["Accept"] == "application/json"

    with pytest.raises(PterodactylApiError):
        v2.request("GET", "/api/application/nests")
