"""Theme Studio data models."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from enum import Enum


class ThemeCategory(str, Enum):
    """Theme categories."""
    DARK = "dark"
    LIGHT = "light"
    GAMING = "gaming"
    PROFESSIONAL = "professional"
    HIGH_CONTRAST = "high_contrast"
    CUSTOM = "custom"


class ColorScheme(BaseModel):
    """Complete color scheme for a theme."""
    primary: str = "#3b82f6"
    primary_hover: str = "#2563eb"
    secondary: str = "#64748b"
    background: str = "#ffffff"
    surface: str = "#f8fafc"
    surface_hover: str = "#f1f5f9"
    text_primary: str = "#0f172a"
    text_secondary: str = "#475569"
    border: str = "#e2e8f0"
    accent: str = "#3b82f6"
    success: str = "#10b981"
    warning: str = "#f59e0b"
    error: str = "#ef4444"


class ThemeMetadata(BaseModel):
    """Theme metadata."""
    name: str
    description: str = ""
    category: ThemeCategory = ThemeCategory.CUSTOM
    author: str = "Custom"
    version: str = "1.0.0"
    compatible_versions: List[str] = Field(default_factory=lambda: ["v1", "v2"])
    colors: ColorScheme = Field(default_factory=ColorScheme)
    preview_image: Optional[str] = None


class Theme(BaseModel):
    """Complete theme with metadata and CSS."""
    id: str
    metadata: ThemeMetadata
    css_files: Dict[str, str] = Field(default_factory=dict)
    builtin: bool = False
    path: Optional[Path] = None

    model_config = ConfigDict(arbitrary_types_allowed=True)


class BrandingConfig(BaseModel):
    """Branding configuration for theme."""
    company_name: Optional[str] = None
    logo_url: Optional[HttpUrl] = None
    favicon_url: Optional[HttpUrl] = None
    primary_color: Optional[str] = None
    tagline: Optional[str] = None


class Palette(BaseModel):
    """Color palette with metadata."""
    id: str
    name: str
    description: str = ""
    colors: List[str] = Field(default_factory=list)
    category: str = "general"
    author: str = "Custom"
    source: str = "custom"


class ThemePreview(BaseModel):
    """Theme preview data."""
    theme_id: str
    screenshot_urls: List[str] = Field(default_factory=list)
    color_swatches: List[str] = Field(default_factory=list)
    typography_sample: str = ""