"""Dynamic version discovery and metadata for Pterodactyl Panel v1, v2, and Wings."""

from __future__ import annotations

from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from core.exceptions import HostingDeployerError


class ReleaseInfo(BaseModel):
    """Official release metadata for a Pterodactyl component."""

    major_line: Literal["v1", "v2", "wings"]
    version: str
    release_date: str
    status: Literal["stable", "beta", "maintenance"]
    supported_os: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    deployment_methods: list[str] = Field(default_factory=list)
    docker_compatible: bool = True
    wings_compatibility: str
    known_limitations: list[str] = Field(default_factory=list)
    source: str = "verified-baseline"


# Verified baseline records from research/pterodactyl/ (2026-12-18).
_VERIFIED_BASELINES: dict[str, ReleaseInfo] = {
    "v1": ReleaseInfo(
        major_line="v1",
        version="v1.12.0",
        release_date="2026-01-06",
        status="maintenance",
        supported_os=[
            "Ubuntu 22.04 LTS, 24.04 LTS",
            "Debian 11, 12, 13",
            "RHEL / Rocky / AlmaLinux 8, 9",
        ],
        dependencies=[
            "PHP 8.2 or 8.3 (+ cli, openssl, gd, mysql, PDO, mbstring, tokenizer, bcmath, xml, curl, zip, fpm)",
            "MariaDB >= 10.2 or MySQL >= 5.7.22 (8+ recommended)",
            "Redis, Nginx/Apache, Composer v2",
        ],
        deployment_methods=["standard (native)", "docker", "remote (ssh)", "advanced"],
        docker_compatible=True,
        wings_compatibility="Wings v1.11.x – v1.13.6",
        known_limitations=[
            "No official plugin/extension SDK (.pteroext is v2 only).",
            "Cannot upgrade in-place to v2 via p:upgrade; requires parallel v2 migration.",
        ],
    ),
    "v2": ReleaseInfo(
        major_line="v2",
        version="v2.0.0",
        release_date="2026-12-01",
        status="stable",
        supported_os=[
            "Ubuntu 22.04 LTS, 24.04 LTS, 26.04 LTS",
            "Debian 12, 13",
            "RHEL/Fedora via Docker",
        ],
        dependencies=[
            "PHP 8.3 or 8.4 (+ intl and standard Laravel extensions)",
            "MariaDB 10.11 / 11+ or MySQL 8 / 9 (PostgreSQL/SQLite unsupported)",
            "Redis, Nginx, Composer v2",
        ],
        deployment_methods=["standard (native)", "docker", "remote (ssh)", "advanced"],
        docker_compatible=True,
        wings_compatibility="Wings v1.13.6",
        known_limitations=[
            "Breaking API change: /api/application/nests removed in favor of /api/application/eggs + Tags.",
            "Paymenter >= v1.6.0 required for billing integration.",
        ],
    ),
    "wings": ReleaseInfo(
        major_line="wings",
        version="v1.13.6",
        release_date="2026-12-01",
        status="stable",
        supported_os=[
            "Ubuntu 22.04 LTS, 24.04 LTS, 26.04 LTS",
            "Debian 11, 12, 13",
            "RHEL / Rocky / AlmaLinux 8, 9",
        ],
        dependencies=["Docker Engine", "curl", "KVM / bare metal virtualization"],
        deployment_methods=["systemd (native)", "docker", "remote (ssh)"],
        docker_compatible=True,
        wings_compatibility="Compatible with both Panel v1 and Panel v2",
        known_limitations=[
            "OpenVZ / unprivileged LXC unsupported without nested virtualization.",
            "Linux kernel < 6.1 requires swapaccount=1 in GRUB.",
        ],
    ),
}


class PterodactylVersionManager:
    """Queries GitHub Releases API for official Pterodactyl versions with safe fallback."""

    PANEL_RELEASES_URL = "https://api.github.com/repos/pterodactyl/panel/releases"
    WINGS_RELEASES_URL = "https://api.github.com/repos/pterodactyl/wings/releases"

    def __init__(self, http_client: httpx.Client | None = None) -> None:
        self._client = http_client

    def get_available_versions(self, *, fetch_remote: bool = True) -> dict[str, ReleaseInfo]:
        """Return latest verified ReleaseInfo keyed by 'v1', 'v2', and 'wings'."""
        results = {k: v.model_copy(deep=True) for k, v in _VERIFIED_BASELINES.items()}
        if not fetch_remote:
            return results

        panel_releases = self._fetch_github_releases(self.PANEL_RELEASES_URL)
        if panel_releases:
            self._apply_latest_matching(results["v1"], panel_releases, prefix="v1.")
            self._apply_latest_matching(results["v2"], panel_releases, prefix="v2.")

        wings_releases = self._fetch_github_releases(self.WINGS_RELEASES_URL)
        if wings_releases:
            self._apply_latest_matching(results["wings"], wings_releases, prefix="v1.")

        return results

    def _fetch_github_releases(self, url: str) -> list[dict[str, Any]]:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "HostingDeployer/0.2"}
        try:
            if self._client is not None:
                resp = self._client.get(url, headers=headers, timeout=8.0)
            else:
                with httpx.Client(timeout=8.0) as client:
                    resp = client.get(url, headers=headers)
            if resp.status_code != 200:
                return []
            payload = resp.json()
            return payload if isinstance(payload, list) else []
        except Exception:
            return []

    @staticmethod
    def _apply_latest_matching(
        target: ReleaseInfo,
        releases: list[dict[str, Any]],
        *,
        prefix: str,
    ) -> None:
        for rel in releases:
            if rel.get("draft"):
                continue
            tag = str(rel.get("tag_name", "")).strip()
            if not tag.startswith(prefix):
                continue
            published = str(rel.get("published_at", ""))[:10]
            is_pre = bool(rel.get("prerelease"))
            target.version = tag
            if published:
                target.release_date = published
            if is_pre:
                target.status = "beta"
            elif target.major_line == "v2":
                target.status = "stable"
            target.source = "github-api-live"
            return

    @staticmethod
    def download_url_for_panel(version: str) -> str:
        """Return official GitHub release archive URL for a panel tag."""
        tag = version if version.startswith("v") else f"v{version}"
        if not tag.startswith(("v1.", "v2.")):
            raise HostingDeployerError(f"Unsupported Pterodactyl version tag: {version}")
        return f"https://github.com/pterodactyl/panel/releases/download/{tag}/panel.tar.gz"
