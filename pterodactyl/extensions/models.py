"""Pydantic models for Pterodactyl Marketplace extensions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MarketplaceExtension(BaseModel):
    """Metadata describing a Pterodactyl extension or addon."""

    id: str
    name: str
    description: str
    author: str
    price: str = "Free"
    source_url: str
    download_url: str | None = None
    extension_type: Literal["pteroext", "manual_archive"] = "pteroext"
    supported_panel_versions: list[Literal["v1", "v2"]] = Field(default_factory=lambda: ["v2"])
    dependencies: list[str] = Field(default_factory=list)
    verified_official: bool = False
    origin: Literal["marketplace-live", "verified-baseline", "user-supplied"] = "verified-baseline"
