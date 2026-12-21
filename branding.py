"""Branding configuration for Ultimate Pterodactyl & Billing Toolkit (UPBT).

All user-facing names, versions, and URLs are defined here once. No other
module may hardcode product names, URLs, or versions. User-facing strings
are localized in localization/en.yaml and localization/es.yaml.
"""

from __future__ import annotations

# Project identity
FULL_NAME = "Ultimate Pterodactyl & Billing Toolkit"
SHORT_NAME = "UPBT"
REPO_SLUG = "ultimate-pterodactyl-billing-toolkit"
CLI_COMMAND = "upbt"
PYTHON_PACKAGE = "upbt"

# Version
VERSION = "0.1.0-alpha"

# URLs
REPO_URL = "https://github.com/autoptero/ultimate-pterodactyl-billing-toolkit"
ISSUES_URL = f"{REPO_URL}/issues"
DISCUSSIONS_URL = f"{REPO_URL}/discussions"
DOCS_URL = f"{REPO_URL}/docs"

# Tagline
TAGLINE_EN = "Ultimate Pterodactyl & Billing Toolkit"
TAGLINE_ES = "Kit universal de facturación y alojamiento para Pterodactyl y Paymenter"


# CLI branding
PROG_NAME = "upbt"
DESCRIPTION = "Ultimate Pterodactyl & Billing Toolkit - Universal hosting and billing deployer for Pterodactyl Panel, Wings, and Paymenter."


def full_name(language: str = "en") -> str:
    """Return the full product name in the given language."""
    return FULL_NAME


def short_name(language: str = "en") -> str:
    """Return the short product name in the given language."""
    return SHORT_NAME


def cli_command() -> str:
    """Return the CLI command name."""
    return CLI_COMMAND


def python_package() -> str:
    """Return the Python package name."""
    return PYTHON_PACKAGE


def version() -> str:
    """Return the current version."""
    return VERSION


def repo_url() -> str:
    """Return the repository URL."""
    return REPO_URL


def issues_url() -> str:
    """Return the issues URL."""
    return ISSUES_URL


def discussions_url() -> str:
    """Return the discussions URL."""
    return DISCUSSIONS_URL


def docs_url() -> str:
    """Return the documentation URL."""
    return DOCS_URL


def tagline(language: str = "en") -> str:
    """Return the tagline in the given language."""
    if language == "es":
        return TAGLINE_ES
    return TAGLINE_EN


def cli_banner(language: str = "en") -> str:
    """Return the CLI banner text."""
    return f"{FULL_NAME} v{VERSION} - {tagline(language)}"


def header(language: str = "en") -> str:
    """Return a header line for reports and docs."""
    return f"{FULL_NAME} - {version()}\n{repo_url()}"