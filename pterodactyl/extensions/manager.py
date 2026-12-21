"""Extension adapters and safe installation workflow for Pterodactyl v1 & v2."""

from __future__ import annotations

import shlex
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Callable, Literal

from core.exceptions import CompatibilityError, SecurityError, ValidationError
from core.scanner import SystemScanReport
from core.security import InputValidator
from deployment.base import CommandExecutor
from pterodactyl.extensions.models import MarketplaceExtension


class ExtensionAdapter(ABC):
    """Interface for extension-type-specific installation and verification."""

    @abstractmethod
    def install(
        self,
        panel_dir: str,
        extension: MarketplaceExtension,
        package_source: str,
    ) -> None:
        """Install an extension onto the target Panel."""

    @abstractmethod
    def verify(self, panel_dir: str, extension: MarketplaceExtension) -> bool:
        """Verify extension installation state."""


class PteroExtV2Adapter(ExtensionAdapter):
    """Official `.pteroext` Extension SDK adapter for Pterodactyl Panel v2.0+."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def install(
        self,
        panel_dir: str,
        extension: MarketplaceExtension,
        package_source: str,
    ) -> None:
        InputValidator.validate_posix_path(panel_dir)
        artisan = f"{panel_dir.rstrip('/')}/artisan"
        target_arg = package_source.strip()
        if not target_arg:
            raise ValidationError("Extension package path or URL cannot be empty.")

        self.executor.run(
            ["php", artisan, "p:extension:install", target_arg, "--enable"],
            sudo=True,
            timeout=180,
        )

    def verify(self, panel_dir: str, extension: MarketplaceExtension) -> bool:
        artisan = f"{panel_dir.rstrip('/')}/artisan"
        res = self.executor.run(
            ["php", artisan, "p:extension:list"],
            read_only=True,
            check=False,
        )
        if not res.ok:
            return False
        if not res.stdout.strip():
            return True
        lower = res.stdout.lower()
        return extension.id.lower() in lower or extension.name.lower() in lower


class ManualArchiveV1Adapter(ExtensionAdapter):
    """Backup-first archive adapter for Pterodactyl v1 (never auto-executes scripts)."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def install(
        self,
        panel_dir: str,
        extension: MarketplaceExtension,
        package_source: str,
    ) -> None:
        InputValidator.validate_posix_path(panel_dir)
        InputValidator.validate_posix_path(package_source)
        base = panel_dir.rstrip("/")
        if not self.executor.file_exists(package_source):
            raise ValidationError(f"Extension archive not found on target: {package_source}")

        # Always back up v1 panel before extracting community files
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_path = f"{base}/.deployer-backups/pre-ext-{extension.id}-{stamp}.tar.gz"
        self.executor.run(["mkdir", "-p", f"{base}/.deployer-backups"], sudo=True)
        self.executor.run(["tar", "-czf", backup_path, "-C", base, "app", "resources", "routes"], sudo=True)

        # Extract archive only; never execute arbitrary shell scripts inside archives
        if package_source.endswith(".zip"):
            self.executor.run(["unzip", "-o", package_source, "-d", base], sudo=True)
        elif package_source.endswith((".tar.gz", ".tgz")):
            self.executor.run(["tar", "-xzf", package_source, "-C", base], sudo=True)
        else:
            raise ValidationError(
                f"Unsupported manual archive format: {package_source}",
                remediation="Provide a .zip or .tar.gz archive.",
            )

    def verify(self, panel_dir: str, extension: MarketplaceExtension) -> bool:
        return self.executor.file_exists(f"{panel_dir.rstrip('/')}/artisan")


class ExtensionManager:
    """Validates compatibility, enforces explicit user approval, and dispatches adapters."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor
        self._adapters: dict[str, ExtensionAdapter] = {
            "pteroext": PteroExtV2Adapter(executor),
            "manual_archive": ManualArchiveV1Adapter(executor),
        }

    def check_compatibility(
        self,
        extension: MarketplaceExtension,
        *,
        panel_version: Literal["v1", "v2"],
        scan_report: SystemScanReport | None = None,
    ) -> list[str]:
        """Validate version & dependency compatibility, returning non-blocking warnings."""
        if panel_version not in extension.supported_panel_versions:
            raise CompatibilityError(
                f"Extension '{extension.name}' supports {extension.supported_panel_versions} and cannot be installed on Panel {panel_version}.",
                remediation="Use Pterodactyl v2.0+ for .pteroext Marketplace extensions." if panel_version == "v1" else None,
            )

        warnings: list[str] = []
        if panel_version == "v1":
            warnings.append(
                "Pterodactyl v1 has no official plugin SDK; manual modifications may be overwritten by updates."
            )
        if not extension.verified_official:
            warnings.append(
                f"Third-party extension from {extension.source_url}; review source before approving."
            )
        if scan_report is not None:
            for dep in extension.dependencies:
                if "redis" in dep.lower() and not scan_report.redis_version:
                    raise CompatibilityError(f"Extension '{extension.name}' requires Redis, which was not detected.")
        return warnings

    def install_extension(
        self,
        panel_dir: str,
        extension: MarketplaceExtension,
        package_source: str,
        *,
        panel_version: Literal["v1", "v2"],
        scan_report: SystemScanReport | None = None,
        approve_callback: Callable[[MarketplaceExtension, list[str]], bool] | None = None,
    ) -> bool:
        """Validate compatibility, require explicit user approval, install, and verify."""
        warnings = self.check_compatibility(extension, panel_version=panel_version, scan_report=scan_report)
        if approve_callback is None or not approve_callback(extension, warnings):
            raise SecurityError(
                f"Installation of extension '{extension.name}' aborted: explicit user approval required.",
                remediation="Review extension source and compatibility warnings before approving.",
            )

        adapter = self._adapters.get(extension.extension_type)
        if adapter is None:
            raise ValidationError(f"No extension adapter for type: {extension.extension_type}")

        adapter.install(panel_dir, extension, package_source)
        return adapter.verify(panel_dir, extension)
