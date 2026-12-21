"""Paymenter release discovery, version parsing, and official download URLs."""

from __future__ import annotations

import re
from typing import Any

import httpx
from pydantic import BaseModel, Field

from core.exceptions import ValidationError

PAYMENTER_RELEASES_URL = "https://api.github.com/repos/Paymenter/Paymenter/releases"
PTERODACTYL_V2_MIN_PAYMENTER = (1, 6, 0)

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?$")


def parse_paymenter_version(raw: str) -> tuple[int, int, int] | None:
    """Extract (major, minor, patch) from a Paymenter release tag."""
    match = _VERSION_RE.match((raw or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def normalize_paymenter_version(raw: str) -> str:
    """Normalize a Paymenter tag to `vX.Y.Z[-suffix]` form and reject invalid tags."""
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValidationError("Paymenter version tag cannot be empty.")
    if not cleaned.startswith("v"):
        cleaned = f"v{cleaned}"
    if parse_paymenter_version(cleaned) is None:
        raise ValidationError(
            f"Invalid Paymenter release tag: {raw!r}",
            remediation="Use a semantic tag such as v1.6.1 or v1.6.0.",
        )
    return cleaned


def paymenter_supports_pterodactyl_v2(version: str) -> bool:
    """Return True only for Paymenter >= v1.6.0 (native Pterodactyl v2 support)."""
    parsed = parse_paymenter_version(version)
    return parsed is not None and parsed >= PTERODACTYL_V2_MIN_PAYMENTER


def download_url_for_version(version: str) -> str:
    """Return the official GitHub release archive URL for a Paymenter tag."""
    tag = normalize_paymenter_version(version)
    return f"https://github.com/Paymenter/Paymenter/releases/download/{tag}/paymenter.tar.gz"


class PaymenterReleaseInfo(BaseModel):
    """Verified metadata for a Paymenter release."""

    version: str = "v1.6.1"
    release_date: str = "2026-12-07"
    status: str = "stable"
    min_php: str = "8.3"
    supports_pterodactyl_v2: bool = True
    docker_image: str = "ghcr.io/paymenter/paymenter:latest"
    source: str = "verified-baseline"
    notes: list[str] = Field(default_factory=list)

    @property
    def download_url(self) -> str:
        return download_url_for_version(self.version)


# Verified baseline from research/paymenter/ and GitHub release metadata.
_VERIFIED_BASELINE = PaymenterReleaseInfo(
    version="v1.6.1",
    release_date="2026-12-07",
    status="stable",
    min_php="8.3",
    supports_pterodactyl_v2=True,
    docker_image="ghcr.io/paymenter/paymenter:latest",
    source="verified-baseline",
    notes=[
        "Native Pterodactyl Panel v2 support since v1.6.0 (requires Tags read scope).",
        "Docker image bundles PHP 8.3 FPM, Nginx, queue worker, and scheduler.",
    ],
)


class PaymenterVersionManager:
    """Queries GitHub Releases for the latest Paymenter release with safe fallback."""

    def __init__(self, http_client: httpx.Client | None = None) -> None:
        self._client = http_client

    def get_latest_release(self, *, fetch_remote: bool = True) -> PaymenterReleaseInfo:
        """Return latest stable (or prerelease fallback) Paymenter release metadata."""
        baseline = _VERIFIED_BASELINE.model_copy(deep=True)
        if not fetch_remote:
            return baseline

        releases = self._fetch_releases()
        if not releases:
            return baseline

        prerelease_candidate: dict[str, Any] | None = None
        for rel in releases:
            if rel.get("draft"):
                continue
            tag = str(rel.get("tag_name", "")).strip()
            if parse_paymenter_version(tag) is None:
                continue
            if rel.get("prerelease"):
                if prerelease_candidate is None:
                    prerelease_candidate = rel
                continue
            return self._from_github_release(rel, status="stable")

        if prerelease_candidate is not None:
            return self._from_github_release(prerelease_candidate, status="beta")
        return baseline

    def _fetch_releases(self) -> list[dict[str, Any]]:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "HostingDeployer/0.2"}
        try:
            if self._client is not None:
                resp = self._client.get(PAYMENTER_RELEASES_URL, headers=headers, timeout=8.0)
            else:
                with httpx.Client(timeout=8.0) as client:
                    resp = client.get(PAYMENTER_RELEASES_URL, headers=headers)
            if resp.status_code != 200:
                return []
            payload = resp.json()
            return payload if isinstance(payload, list) else []
        except Exception:
            return []

    @staticmethod
    def _from_github_release(rel: dict[str, Any], *, status: str) -> PaymenterReleaseInfo:
        version = normalize_paymenter_version(str(rel.get("tag_name", "")))
        published = str(rel.get("published_at", ""))[:10]
        info = PaymenterReleaseInfo(
            version=version,
            release_date=published or _VERIFIED_BASELINE.release_date,
            status=status,
            supports_pterodactyl_v2=paymenter_supports_pterodactyl_v2(version),
            source="github-api-live",
        )
        return info
