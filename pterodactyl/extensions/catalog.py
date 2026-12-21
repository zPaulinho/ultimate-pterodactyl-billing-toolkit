"""Official Pterodactyl Marketplace discovery client (https://pterodactyl.io/marketplace?price=free)."""

from __future__ import annotations

import re
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from pterodactyl.extensions.models import MarketplaceExtension

# Verified sample/official v2 extensions documented in research/sources.md
_VERIFIED_BASELINE_EXTENSIONS: tuple[MarketplaceExtension, ...] = (
    MarketplaceExtension(
        id="announcements",
        name="Announcements",
        description="Panel-wide dismissible announcement banners for Pterodactyl v2.",
        author="Pterodactyl Community / Official Samples",
        price="Free",
        source_url="https://pterodactyl.io/marketplace?price=free",
        extension_type="pteroext",
        supported_panel_versions=["v2"],
        dependencies=["Pterodactyl Panel v2.0+"],
        verified_official=True,
        origin="verified-baseline",
    ),
    MarketplaceExtension(
        id="custom-buttons",
        name="Custom Buttons",
        description="Admin-defined external links and sidebar items on server pages.",
        author="Pterodactyl Community / Official Samples",
        price="Free",
        source_url="https://pterodactyl.io/marketplace?price=free",
        extension_type="pteroext",
        supported_panel_versions=["v2"],
        dependencies=["Pterodactyl Panel v2.0+"],
        verified_official=True,
        origin="verified-baseline",
    ),
    MarketplaceExtension(
        id="dark-theme",
        name="Dark Theme",
        description="Neutral alternative dark UI template built on the v2 Extension SDK.",
        author="Pterodactyl Community / Official Samples",
        price="Free",
        source_url="https://pterodactyl.io/marketplace?price=free",
        extension_type="pteroext",
        supported_panel_versions=["v2"],
        dependencies=["Pterodactyl Panel v2.0+"],
        verified_official=True,
        origin="verified-baseline",
    ),
    MarketplaceExtension(
        id="redirect",
        name="Redirect",
        description="Short-links served natively by Pterodactyl Panel v2 (e.g., /go/discord).",
        author="Pterodactyl Community / Official Samples",
        price="Free",
        source_url="https://pterodactyl.io/marketplace?price=free",
        extension_type="pteroext",
        supported_panel_versions=["v2"],
        dependencies=["Pterodactyl Panel v2.0+"],
        verified_official=True,
        origin="verified-baseline",
    ),
)

_SLUG_RE = re.compile(r"/marketplace/(?:extensions/|resources/)?([A-Za-z0-9_-]+)")


class MarketplaceCatalogClient:
    """Discovers free Pterodactyl extensions with verified baseline fallback."""

    MARKETPLACE_FREE_URL = "https://pterodactyl.io/marketplace?price=free"

    def __init__(self, http_client: httpx.Client | None = None) -> None:
        self._client = http_client

    def list_free_extensions(self, *, fetch_remote: bool = True) -> list[MarketplaceExtension]:
        """Return discovered free extensions from Pterodactyl Marketplace + verified baseline."""
        items: dict[str, MarketplaceExtension] = {
            ext.id: ext.model_copy(deep=True) for ext in _VERIFIED_BASELINE_EXTENSIONS
        }
        if not fetch_remote:
            return list(items.values())

        html = self._fetch_html(self.MARKETPLACE_FREE_URL)
        if html:
            for ext in self._parse_marketplace_html(html):
                items[ext.id] = ext
        return list(items.values())

    def _fetch_html(self, url: str) -> str | None:
        headers = {"User-Agent": "HostingDeployer/0.2", "Accept": "text/html,application/json"}
        try:
            if self._client is not None:
                resp = self._client.get(url, headers=headers, timeout=10.0)
            else:
                with httpx.Client(timeout=10.0, verify=True, follow_redirects=True) as client:
                    resp = client.get(url, headers=headers)
            if resp.status_code != 200:
                return None
            return resp.text
        except Exception:
            return None

    @classmethod
    def _parse_marketplace_html(cls, html: str) -> list[MarketplaceExtension]:
        soup = BeautifulSoup(html, "html.parser")
        discovered: list[MarketplaceExtension] = []
        seen_ids: set[str] = set()

        for anchor in soup.find_all("a", href=True):
            href = str(anchor["href"])
            match = _SLUG_RE.search(href)
            if not match:
                continue
            slug = match.group(1).lower()
            if slug in ("marketplace", "free", "login", "register") or slug in seen_ids:
                continue
            seen_ids.add(slug)

            card = anchor.find_parent(["article", "div", "li"]) or anchor
            heading = card.find(["h2", "h3", "h4"]) or anchor
            name = " ".join(heading.get_text(" ", strip=True).split()) or slug.replace("-", " ").title()
            desc_el = card.find("p")
            desc = desc_el.get_text(" ", strip=True) if desc_el else "Listed on Pterodactyl Marketplace."
            author_el = card.find(attrs={"data-author": True})
            author = author_el.get_text(strip=True) if author_el else "Marketplace Creator"

            discovered.append(
                MarketplaceExtension(
                    id=slug,
                    name=name[:80],
                    description=desc[:240],
                    author=author,
                    price="Free",
                    source_url=urljoin("https://pterodactyl.io", href),
                    extension_type="pteroext",
                    supported_panel_versions=["v2"],
                    dependencies=["Pterodactyl Panel v2.0+"],
                    verified_official=False,
                    origin="marketplace-live",
                )
            )
        return discovered
