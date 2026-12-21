"""Pydantic models for Pterodactyl themes and branding settings."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from core.security import InputValidator


class ThemeMetadata(BaseModel):
    """Metadata loaded from resources/themes/<id>/theme.yaml."""

    id: str
    name: str
    version: str
    author: str
    description: str
    supported_panel_versions: list[Literal["v1", "v2"]] = Field(default_factory=lambda: ["v1", "v2"])
    preview_image: str = "preview.svg"
    css_file: str = "theme.css"
    colors: dict[str, str] = Field(default_factory=dict)
    compatibility_notes: str = ""
    theme_dir: str = ""


class BrandingConfig(BaseModel):
    """General branding & panel identity configuration."""

    company_name: str
    panel_name: str
    panel_description: str = ""
    domain: str
    timezone: str = "UTC"
    default_language: str = "en"
    logo_local_path: str | None = None
    favicon_local_path: str | None = None
    primary_color: str = "#10B981"
    accent_color: str = "#34D399"

    @field_validator("domain")
    @classmethod
    def _val_domain(cls, value: str) -> str:
        return InputValidator.validate_host(value)
