"""Egg importer for downloading, validating, and installing eggs into Pterodactyl Panel.

Security model:
  * Installation scripts are never executed here; they are only statically
    inspected for dangerous patterns.
  * Every import/overwrite requires explicit user approval unless the caller
    opted into ``auto_approve=True``.
  * Overwriting an existing egg first stores a backup of the remote egg; on a
    failed update the backup is restored through the Panel API.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from eggs.models import (
    CompatibilityReport,
    CompatibilityStatus,
    EggMetadata,
    EggRepositoryEntry,
    EggVariable,
    VariableRule,
    VariableType,
)
from eggs.repository import EggRepositoryError, SyncEggRepositoryClient
from pterodactyl.api import BasePterodactylApiClient

logger = logging.getLogger(__name__)

DANGEROUS_PATTERNS = [
    (r"curl\s+.*\|\s*(bash|sh)", "Pipe to shell execution"),
    (r"wget\s+.*\|\s*(bash|sh)", "Pipe to shell execution"),
    (r"eval\s+\$", "Eval with variable"),
    (r"exec\s+\$", "Exec with variable"),
    (r"source\s+/dev/stdin", "Source from stdin"),
    (r"bash\s+<\s*\(", "Process substitution with bash"),
    (r"sh\s+<\s*\(", "Process substitution with sh"),
    (r"rm\s+-rf\s+/(\s|$)", "Recursive delete of root"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:", "Fork bomb"),
]

DOWNLOAD_URL_PATTERN = r"https?://[^\s\"'`)]+"

DEFAULT_BACKUP_DIR = Path.home() / ".local" / "share" / "hosting-deployer" / "backups" / "eggs"
MAX_SCRIPT_BYTES = 512 * 1024  # refuse absurdly large scripts for analysis


@dataclass
class ImportResult:
    """Result of egg import operation."""

    success: bool
    egg_id: Optional[int] = None
    egg_name: str = ""
    message: str = ""
    warnings: List[str] = field(default_factory=list)
    compatibility: Optional[CompatibilityReport] = None
    backup_path: Optional[str] = None
    rollback_performed: bool = False
    updated_existing: bool = False


@dataclass
class ScriptAnalysis:
    """Analysis of installation script."""

    safe: bool
    issues: List[str]
    warnings: List[str]
    downloads: List[str]
    commands: List[str]


class EggImporter:
    """Downloads, validates, and imports eggs into Pterodactyl Panel."""

    def __init__(
        self,
        api_client: BasePterodactylApiClient,
        repository_client: Optional[SyncEggRepositoryClient] = None,
        approval_callback: Optional[Callable[[EggMetadata, List[str]], bool]] = None,
        *,
        auto_approve: bool = False,
        backup_dir: Optional[Path] = None,
    ) -> None:
        self.api_client = api_client
        self.repository = repository_client or SyncEggRepositoryClient()
        self.approval_callback = approval_callback
        self.auto_approve = auto_approve
        self.backup_dir = Path(backup_dir) if backup_dir is not None else DEFAULT_BACKUP_DIR

    # -- repository import --------------------------------------------------
    def import_from_repository(
        self,
        egg_name: str,
        category: Optional[str] = None,
        nest_id: Optional[int] = None,
        force: bool = False,
    ) -> ImportResult:
        """Import an egg from the official repository."""
        if not egg_name or not egg_name.strip():
            return ImportResult(success=False, egg_name=egg_name, message="Egg name is required")
        filter_kwargs: Dict[str, Any] = {"query": egg_name, "limit": 5}
        if category:
            filter_kwargs["category"] = category
        try:
            entries = self.repository.search_eggs(**filter_kwargs)
        except EggRepositoryError as exc:
            return ImportResult(success=False, egg_name=egg_name, message=f"Repository error: {exc}")
        except Exception as exc:  # network/transport errors surface as failure
            logger.warning("Repository search failed: %s", exc)
            return ImportResult(success=False, egg_name=egg_name, message=f"Repository error: {exc}")

        if not entries:
            return ImportResult(
                success=False,
                egg_name=egg_name,
                message=f"Egg '{egg_name}' not found in repository",
            )

        # Prefer an exact (case-insensitive) name match, then fall back to the
        # best-ranked search hit.
        entry: EggRepositoryEntry = next(
            (e for e in entries if e.name.lower() == egg_name.strip().lower()),
            entries[0],
        )

        try:
            metadata = self.repository.get_egg_metadata(entry)
        except Exception as exc:
            return ImportResult(success=False, egg_name=entry.name, message=f"Failed to fetch egg metadata: {exc}")

        return self.import_egg(metadata, nest_id=nest_id, force=force)

    # -- direct import ------------------------------------------------------
    def _check_approval(self, metadata: EggMetadata, warnings: List[str]) -> tuple[bool, str]:
        if self.auto_approve:
            return True, ""
        if self.approval_callback is None:
            return False, "Import cancelled: user approval required"
        try:
            approved = bool(self.approval_callback(metadata, list(warnings)))
        except Exception as exc:
            logger.warning("Approval callback failed: %s", exc)
            return False, f"Import cancelled: approval callback error: {exc}"
        if not approved:
            return False, "Import cancelled: user declined approval"
        return True, ""

    def import_egg(
        self,
        metadata: EggMetadata,
        nest_id: Optional[int] = None,
        force: bool = False,
    ) -> ImportResult:
        """Import egg with full validation, approval and Panel API registration."""
        validation = self.validate_egg(metadata)
        if not validation["valid"] and not force:
            return ImportResult(
                success=False,
                egg_name=metadata.name,
                message=f"Egg validation failed: {', '.join(validation['errors'])}",
                warnings=validation["warnings"],
            )

        compatibility = self.check_compatibility(metadata)
        script_analysis = self.analyze_installation_script(metadata)
        if script_analysis.issues and not force:
            return ImportResult(
                success=False,
                egg_name=metadata.name,
                message=f"Installation script has security issues: {', '.join(script_analysis.issues)}",
                warnings=script_analysis.warnings,
                compatibility=compatibility,
            )

        all_warnings = list(dict.fromkeys(validation.get("warnings", []) + script_analysis.warnings + compatibility.warnings))

        # Approval is requested before any remote state is inspected or changed.
        approved, reason = self._check_approval(metadata, all_warnings)
        if not approved:
            return ImportResult(
                success=False,
                egg_name=metadata.name,
                message=reason,
                warnings=all_warnings,
                compatibility=compatibility,
            )

        existing = self.find_existing_egg_details(metadata.name)
        if existing and not force:
            return ImportResult(
                success=False,
                egg_name=metadata.name,
                message=(
                    f"Egg '{metadata.name}' already exists (ID: {existing['id']}). "
                    "Use force=True to overwrite."
                ),
                warnings=all_warnings,
                compatibility=compatibility,
            )

        payload = metadata.to_panel_payload()
        try:
            if existing and force:
                backup_path = self._backup_existing_egg(existing)
                try:
                    self._update_egg_in_panel(existing, payload)
                except Exception as update_exc:
                    rollback_ok = self._rollback_update(existing, backup_path)
                    logger.error("Egg update failed for %s: %s", metadata.name, update_exc)
                    return ImportResult(
                        success=False,
                        egg_id=existing["id"],
                        egg_name=metadata.name,
                        message=(
                            f"Panel API update error: {update_exc}. "
                            + ("Backup restored." if rollback_ok else "Rollback failed; restore backup manually.")
                        ),
                        warnings=all_warnings,
                        compatibility=compatibility,
                        backup_path=str(backup_path),
                        rollback_performed=rollback_ok,
                    )
                return ImportResult(
                    success=True,
                    egg_id=existing["id"],
                    egg_name=metadata.name,
                    message=f"Egg '{metadata.name}' updated successfully",
                    warnings=all_warnings,
                    compatibility=compatibility,
                    backup_path=str(backup_path),
                    updated_existing=True,
                )

            egg_id = self.create_egg_in_panel(metadata, nest_id, payload=payload)
            return ImportResult(
                success=True,
                egg_id=egg_id,
                egg_name=metadata.name,
                message=f"Egg '{metadata.name}' imported successfully",
                warnings=all_warnings,
                compatibility=compatibility,
            )
        except Exception as exc:
            logger.error("Failed to create egg in Panel: %s", exc)
            return ImportResult(
                success=False,
                egg_name=metadata.name,
                message=f"Panel API error: {exc}",
                warnings=all_warnings,
                compatibility=compatibility,
            )

    # -- validation ---------------------------------------------------------
    def validate_egg(self, metadata: EggMetadata) -> Dict[str, Any]:
        """Validate egg metadata structure (schema + basic sanity)."""
        errors: List[str] = []
        warnings: List[str] = []

        if not metadata.name or not metadata.name.strip():
            errors.append("Egg name is required")
        if not metadata.author:
            warnings.append("Author not specified")
        if not metadata.description:
            warnings.append("Description is empty")

        fmt = metadata.egg_format_version()
        if fmt and fmt not in ("PTDL_v1", "PTDL_v2"):
            errors.append(f"Unsupported egg format version: {fmt}")

        if not metadata.docker_images:
            errors.append("At least one docker image is required")
        else:
            for tag, image in metadata.docker_images.items():
                if not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}(/|$)", str(image), re.IGNORECASE):
                    warnings.append(f"Docker image '{tag}' does not use an explicit registry: {image}")
                elif not str(image).startswith(("ghcr.io/", "docker.io/", "quay.io/")):
                    warnings.append(f"Docker image '{tag}' uses non-standard registry: {image}")

        if not metadata.startup or not metadata.startup.strip():
            errors.append("Startup command is required")

        seen_env: set[str] = set()
        for var in metadata.variables:
            if not var.env_variable:
                errors.append(f"Variable '{var.name}' missing env_variable")
            elif not re.match(r"^[A-Z_][A-Z0-9_]*$", var.env_variable):
                warnings.append(f"Variable '{var.name}' env_variable should be uppercase with underscores")
            if var.env_variable in seen_env:
                errors.append(f"Duplicate env_variable: {var.env_variable}")
            seen_env.add(var.env_variable)
            if var.field_type == VariableType.SELECT and not (var.rules.enum or []):
                warnings.append(f"Select variable '{var.name}' has no enum values")

        if metadata.scripts and metadata.scripts.installation:
            script_analysis = self.analyze_installation_script(metadata)
            if script_analysis.issues:
                warnings.extend(script_analysis.issues)

        return {"valid": len(errors) == 0, "errors": errors, "warnings": warnings}

    # -- script static analysis ---------------------------------------------
    def analyze_installation_script(self, metadata: EggMetadata) -> ScriptAnalysis:
        """Statically analyze the installation script for security issues."""
        issues: List[str] = []
        warnings: List[str] = []
        downloads: List[str] = []
        commands: List[str] = []

        if not metadata.scripts or not metadata.scripts.installation:
            return ScriptAnalysis(True, [], [], [], [])

        script = metadata.scripts.installation.script or ""
        if len(script.encode("utf-8", errors="ignore")) > MAX_SCRIPT_BYTES:
            issues.append("Installation script exceeds analysis size limit")
            return ScriptAnalysis(False, issues, ["Script truncated for analysis"], [], [])

        for line_no, line in enumerate(script.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for pattern, description in DANGEROUS_PATTERNS:
                if re.search(pattern, stripped, re.IGNORECASE):
                    issues.append(f"{description} (line {line_no}): {pattern}")

        for match in re.findall(DOWNLOAD_URL_PATTERN, script):
            if match not in downloads:
                downloads.append(match)
        for match in re.findall(r"git\s+clone\s+([^\s]+)", script):
            url = match.strip("'\"")
            if url not in downloads:
                downloads.append(url)

        command_pattern = (
            r"^\s*(?:sudo\s+)?(apt-get|apt|apk|yum|dnf|pip3?|npm|composer|mkdir|chmod|chown|cp|mv|rm|"
            r"tar|unzip|git|curl|wget)\b"
        )
        for line in script.splitlines():
            match = re.match(command_pattern, line.strip(), re.IGNORECASE)
            if match:
                commands.append(match.group(1).lower())

        return ScriptAnalysis(
            safe=len(issues) == 0,
            issues=issues,
            warnings=warnings,
            downloads=downloads,
            commands=sorted(set(commands)),
        )

    # -- compatibility (lightweight; full analyzer lives in eggs.compatibility)
    def check_compatibility(self, metadata: EggMetadata, panel_version: str = "v2") -> CompatibilityReport:
        """Check egg compatibility with Panel version."""
        issues: List[str] = []
        warnings: List[str] = []
        recommendations: List[str] = []
        migration_steps: List[str] = []

        fmt = metadata.egg_format_version()
        if panel_version == "v2":
            if fmt and fmt != "PTDL_v2":
                issues.append(f"Egg format {fmt} is not PTDL_v2")
                migration_steps.append("Migrate egg export to PTDL_v2 format")
            for tag, image in metadata.docker_images.items():
                img = str(image)
                if "pterodactyl/yolks" not in img and not img.startswith(("ghcr.io/pterodactyl/", "quay.io/pterodactyl/")):
                    warnings.append(f"Docker image '{tag}' may not be v2 optimized: {image}")
            for var in metadata.variables:
                if var.field_type == VariableType.SELECT and not (var.rules.enum or []):
                    warnings.append(f"Select variable '{var.name}' has no enum values")
            recommendations.append("Test egg on Panel v2 before production deployment")
        elif panel_version == "v1":
            if fmt == "PTDL_v2":
                issues.append("Egg format PTDL_v2 is not compatible with Panel v1")
                migration_steps.append("Export egg as PTDL_v1 or migrate the Panel")
        else:
            issues.append(f"Unsupported panel version: {panel_version}")

        status = CompatibilityStatus.COMPATIBLE
        if issues:
            status = CompatibilityStatus.INCOMPATIBLE
        elif warnings:
            status = CompatibilityStatus.NEEDS_MIGRATION

        return CompatibilityReport(
            egg_name=metadata.name,
            panel_version=panel_version,  # type: ignore[arg-type]
            status=status,
            issues=issues,
            warnings=warnings,
            recommendations=recommendations,
            migration_steps=migration_steps,
        )

    # -- Panel API helpers --------------------------------------------------
    def find_existing_egg(self, name: str) -> Optional[int]:
        """Check if egg already exists in Panel; returns its id or None."""
        details = self.find_existing_egg_details(name)
        return int(details["id"]) if details else None

    def find_existing_egg_details(self, name: str) -> Optional[Dict[str, Any]]:
        """Locate an installed egg by exact name across all nests."""
        if not name or self.api_client is None:
            return None
        try:
            nests = self.api_client.request("GET", "/api/application/nests")
            for nest in nests.get("data", []):
                nest_attrs = nest.get("attributes", {})
                nest_id = nest_attrs.get("id")
                if not nest_id:
                    continue
                eggs_in_nest = self.api_client.request("GET", f"/api/application/nests/{nest_id}/eggs")
                for egg in eggs_in_nest.get("data", []):
                    attrs = egg.get("attributes", {})
                    if attrs.get("name") == name and attrs.get("id") is not None:
                        return {"id": attrs["id"], "nest_id": nest_id, "attributes": attrs}
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Could not check existing eggs: %s", exc)
        return None

    def _backup_existing_egg(self, existing: Dict[str, Any]) -> Path:
        """Persist a 0600 backup of the remote egg before overwriting it."""
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.backup_dir, 0o700)
        except OSError:
            pass
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(existing.get("attributes", {}).get("name") or "egg"))[:64]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = self.backup_dir / f"{safe_name}-{existing['id']}-{stamp}.json"
        payload = json.dumps(existing, indent=2, sort_keys=True, default=str)
        tmp = backup_path.with_name(backup_path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, backup_path)
        return backup_path

    def _update_egg_in_panel(self, existing: Dict[str, Any], payload: Dict[str, Any]) -> int:
        nest_id = existing["nest_id"]
        egg_id = existing["id"]
        self.api_client.request(
            "PATCH",
            f"/api/application/nests/{nest_id}/eggs/{egg_id}",
            json_body=payload,
        )
        logger.info("Updated egg '%s' (ID %s)", payload.get("name"), egg_id)
        return int(egg_id)

    def _rollback_update(self, existing: Dict[str, Any], backup_path: Path) -> bool:
        """Attempt to restore the previous egg definition from the backup."""
        try:
            backup = json.loads(backup_path.read_text(encoding="utf-8"))
            attrs = backup.get("attributes", backup)
            restore_payload = {
                "name": attrs.get("name", ""),
                "description": attrs.get("description", ""),
                "docker_images": attrs.get("docker_images", {}),
                "startup": attrs.get("startup", ""),
                "config": attrs.get("config", {}),
                "scripts": attrs.get("scripts", {}),
                "variables": attrs.get("variables", []),
            }
            self._update_egg_in_panel(existing, restore_payload)
            return True
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Rollback failed: %s", exc)
            return False

    def create_egg_in_panel(
        self,
        metadata: EggMetadata,
        nest_id: Optional[int] = None,
        *,
        payload: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Create egg in Pterodactyl Panel via API."""
        if nest_id is None:
            nest_id = self._find_or_create_nest(metadata)
        body = payload if payload is not None else metadata.to_panel_payload()
        response = self.api_client.request(
            "POST",
            f"/api/application/nests/{nest_id}/eggs",
            json_body=body,
        )
        egg_id = (response.get("attributes") or {}).get("id")
        if egg_id is None:
            raise Exception("Failed to get egg ID from response")
        logger.info("Created egg '%s' with ID %s", metadata.name, egg_id)
        return int(egg_id)

    def _find_or_create_nest(self, metadata: EggMetadata) -> int:
        """Find or create the default nest used for imported eggs."""
        nest_name = "Imported Eggs"
        nests = self.api_client.request("GET", "/api/application/nests")
        for nest in nests.get("data", []):
            attrs = nest.get("attributes", {})
            if attrs.get("name") == nest_name and attrs.get("id") is not None:
                return int(attrs["id"])
        response = self.api_client.request(
            "POST",
            "/api/application/nests",
            json_body={"name": nest_name, "description": "Auto-created nest for imported eggs"},
        )
        nest_id = (response.get("attributes") or {}).get("id")
        if nest_id is None:
            raise Exception("Failed to create nest")
        return int(nest_id)


class EggValidator:
    """Standalone egg validator for pre-import checks."""

    @staticmethod
    def validate_json(json_str: str) -> Dict[str, Any]:
        """Validate egg JSON structure."""
        try:
            data = json.loads(json_str)
            if not isinstance(data, dict):
                return {"valid": False, "errors": ["Egg JSON must be an object"], "warnings": []}
            metadata = EggMetadata.model_validate(data)
            importer = EggImporter(None)  # type: ignore[arg-type]
            return importer.validate_egg(metadata)
        except Exception as exc:
            return {"valid": False, "errors": [str(exc)], "warnings": []}

    @staticmethod
    def validate_file(file_path: Path) -> Dict[str, Any]:
        """Validate egg from file."""
        try:
            content = Path(file_path).read_text(encoding="utf-8")
            return EggValidator.validate_json(content)
        except Exception as exc:
            return {"valid": False, "errors": [str(exc)], "warnings": []}
