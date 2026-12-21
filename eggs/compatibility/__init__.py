"""Egg compatibility analyzer for Pterodactyl v1/v2."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set
from dataclasses import dataclass

from eggs.models import (
    EggMetadata,
    EggVariable,
    VariableType,
    CompatibilityStatus,
    CompatibilityReport,
    OptimizationSuggestion,
)

# v1 vs v2 schema differences
V1_ONLY_FIELDS = {
    "script",  # v1 used single script field
    "environment",  # v1 environment variables format
}

V2_REQUIRED_FIELDS = {
    "docker_images",
    "startup",
    "config",
    "scripts",
    "variables",
}

DOCKER_IMAGE_PATTERNS = {
    "v1_legacy": [
        r"quay\.io/pterodactyl/.*",
        r"pterodactyl/.*:debian",
        r"pterodactyl/.*:ubuntu",
    ],
    "v2_recommended": [
        r"ghcr\.io/pterodactyl/yolks:.*",
        r"ghcr\.io/pterodactyl/installers:.*",
    ],
}

JAVA_VERSION_MAP = {
    # Minecraft version -> recommended Java version
    "1.20.4": "21",
    "1.20.1": "17",
    "1.19.4": "17",
    "1.18.2": "17",
    "1.17.1": "16",
    "1.16.5": "8",
    "1.12.2": "8",
}

STARTUP_FLAG_PATTERNS = {
    "deprecated": [
        r"-XX:\+UseConcMarkSweepGC",  # Deprecated in Java 14+
        r"-XX:\+CMSParallelRemarkEnabled",
        r"-XX:ParallelGCThreads=\d+",  # Better to let JVM decide
    ],
    "recommended": [
        r"-XX:\+UseG1GC",
        r"-XX:\+UnlockExperimentalVMOptions",
        r"-XX:MaxRAMPercentage=\d+\.?\d*",
        r"-Dterminal\.jline=false",
        r"-Dterminal\.ansi=true",
    ],
    "aikar": [
        r"-XX:\+UseG1GC",
        r"-XX:\+ParallelRefProcEnabled",
        r"-XX:MaxGCPauseMillis=200",
        r"-XX:\+UnlockExperimentalVMOptions",
        r"-XX:\+DisableExplicitGC",
        r"-XX:\+AlwaysPreTouch",
        r"-XX:G1NewSizePercent=30",
        r"-XX:G1MaxNewSizePercent=40",
        r"-XX:G1HeapRegionSize=8M",
        r"-XX:G1ReservePercent=20",
        r"-XX:G1HeapWastePercent=5",
        r"-XX:G1MixedGCCountTarget=4",
        r"-XX:InitiatingHeapOccupancyPercent=15",
        r"-XX:G1MixedGCLiveThresholdPercent=90",
        r"-XX:G1RSetUpdatingPauseTimePercent=5",
        r"-XX:SurvivorRatio=32",
        r"-XX:\+PerfDisableSharedMem",
        r"-XX:MaxTenuringThreshold=1",
    ],
}


@dataclass
class CompatibilityIssue:
    severity: str  # "error", "warning", "info"
    category: str
    message: str
    location: str
    fix_suggestion: Optional[str] = None


class EggCompatibilityAnalyzer:
    """Analyzes egg compatibility between Pterodactyl v1 and v2."""

    def __init__(self, metadata: EggMetadata) -> None:
        self.metadata = metadata

    def analyze(self, target_version: str = "v2") -> CompatibilityReport:
        """Full compatibility analysis."""
        if target_version == "v1":
            return self._analyze_for_v1()
        return self._analyze_for_v2()

    def _analyze_for_v2(self) -> CompatibilityReport:
        issues = []
        warnings = []
        recommendations = []
        migration_steps = []

        # Check metadata version (PTDL_v2 is expected; v1 eggs need migration)
        version = self.metadata.egg_format_version()
        if version == "PTDL_v1":
            issues.append("Egg uses legacy metadata version PTDL_v1 (expected PTDL_v2)")
            migration_steps.append("Update meta.version to PTDL_v2")
        elif version is None:
            warnings.append("Egg metadata does not declare meta.version (assumed PTDL_v2)")
        elif version != "PTDL_v2":
            issues.append(f"Egg uses unsupported metadata version: {version} (expected PTDL_v2)")
            migration_steps.append("Update meta.version to PTDL_v2")

        # Check docker images
        self._check_docker_images(issues, warnings, recommendations, migration_steps)

        # Check startup command
        self._check_startup(issues, warnings, recommendations)

        # Check config
        self._check_config(issues, warnings)

        # Check scripts
        self._check_scripts(issues, warnings, migration_steps)

        # Check variables
        self._check_variables(issues, warnings)

        # Check features
        self._check_features(issues, warnings)

        # Determine overall status
        status = CompatibilityStatus.COMPATIBLE
        if issues:
            status = CompatibilityStatus.INCOMPATIBLE
        elif warnings:
            status = CompatibilityStatus.NEEDS_MIGRATION

        recommendations.append("Test egg thoroughly on Panel v2 before production deployment")
        recommendations.append("Consider using ghcr.io/pterodactyl/yolks images for better compatibility")

        return CompatibilityReport(
            egg_name=self.metadata.name,
            panel_version="v2",
            status=status,
            issues=issues,
            warnings=warnings,
            recommendations=recommendations,
            migration_steps=migration_steps,
        )

    def _analyze_for_v1(self) -> CompatibilityReport:
        """Analyze compatibility with Panel v1 (legacy)."""
        issues = []
        warnings = []
        recommendations = []
        migration_steps = []

        warnings.append("Panel v1 is end-of-life. Consider migrating to v2.")

        if self.metadata.egg_format_version() == "PTDL_v2":
            issues.append("Egg format is PTDL_v2, which is not compatible with Panel v1")
            migration_steps.append("Export the egg as PTDL_v1 or migrate the Panel to v2")

        if self.metadata.docker_images:
            for tag, image in self.metadata.docker_images.items():
                if "ghcr.io/pterodactyl/yolks" in image or "ghcr.io/pterodactyl/installers" in image:
                    warnings.append(f"Image '{tag}' uses v2 ghcr.io images, may not work on v1")

        if self.metadata.scripts and self.metadata.scripts.installation:
            script = self.metadata.scripts.installation.script
            if "PTDL_v2" in script:
                issues.append("Installation script references PTDL_v2 format, incompatible with v1")
                migration_steps.append("Rewrite installation script for PTDL_v2 format")

        status = CompatibilityStatus.COMPATIBLE
        if issues:
            status = CompatibilityStatus.INCOMPATIBLE
        elif warnings:
            status = CompatibilityStatus.NEEDS_MIGRATION

        return CompatibilityReport(
            egg_name=self.metadata.name,
            panel_version="v1",
            status=status,
            issues=issues,
            warnings=warnings,
            recommendations=recommendations,
            migration_steps=migration_steps,
        )

    def _check_docker_images(
        self,
        issues: List[str],
        warnings: List[str],
        recommendations: List[str],
        migration_steps: List[str],
    ) -> None:
        if not self.metadata.docker_images:
            issues.append("No docker images defined")
            return

        has_yolks = False
        has_legacy = False

        for tag, image in self.metadata.docker_images.items():
            # Check for v2 recommended images
            for pattern in DOCKER_IMAGE_PATTERNS["v2_recommended"]:
                if re.search(pattern, image):
                    has_yolks = True
                    break

            # Check for legacy images
            for pattern in DOCKER_IMAGE_PATTERNS["v1_legacy"]:
                if re.search(pattern, image):
                    has_legacy = True
                    warnings.append(f"Docker image '{tag}' uses legacy image: {image}")
                    migration_steps.append(f"Update '{tag}' to use ghcr.io/pterodactyl/yolks equivalent")
                    break

        if not has_yolks and not has_legacy:
            warnings.append("No recognized yolks images found; consider migrating to ghcr.io/pterodactyl/yolks")
            recommendations.append("Use official yolks images for better maintenance and security")

        if has_legacy and not has_yolks:
            migration_steps.append("Migrate all docker images to ghcr.io/pterodactyl/yolks equivalents")

    def _check_startup(
        self,
        issues: List[str],
        warnings: List[str],
        recommendations: List[str],
    ) -> None:
        startup = self.metadata.startup

        if not startup or not startup.strip():
            issues.append("Startup command is empty")
            return

        # Check for deprecated Java flags
        for pattern in STARTUP_FLAG_PATTERNS["deprecated"]:
            if re.search(pattern, startup):
                warnings.append(f"Startup uses deprecated JVM flag: {pattern}")

        # Check for recommended flags
        has_g1gc = re.search(r"-XX:\+UseG1GC", startup)
        has_ram_pct = re.search(r"-XX:MaxRAMPercentage=\d+", startup)
        has_aikar = any(re.search(p, startup) for p in STARTUP_FLAG_PATTERNS["aikar"])

        if not has_g1gc:
            recommendations.append("Consider adding -XX:+UseG1GC for better GC performance")
        if not has_ram_pct:
            recommendations.append("Consider adding -XX:MaxRAMPercentage=95.0 for dynamic heap sizing")

        # Detect Minecraft version for Java version recommendation
        mc_version = self._extract_minecraft_version()
        if mc_version and mc_version in JAVA_VERSION_MAP:
            java_ver = JAVA_VERSION_MAP[mc_version]
            if f"java_{java_ver}" not in str(self.metadata.docker_images):
                recommendations.append(
                    f"Minecraft {mc_version} detected: recommend Java {java_ver} "
                    f"(ensure docker_images includes Java {java_ver} variant)"
                )

    def _extract_minecraft_version(self) -> Optional[str]:
        """Extract the Minecraft version from variables, description or image tags."""
        for var in self.metadata.variables:
            if var.env_variable == "MINECRAFT_VERSION":
                value = (var.default_value or "").strip()
                if value and value.lower() != "latest":
                    return value
        match = re.search(r"\b(1\.\d+(?:\.\d+)?)\b", self.metadata.description or "")
        if match:
            return match.group(1)
        for tag in self.metadata.docker_images:
            match = re.search(r"(1\.\d+(?:\.\d+)?)", tag)
            if match:
                return match.group(1)
        return None

    def _check_config(self, issues: List[str], warnings: List[str]) -> None:
        config = self.metadata.config

        # Check startup config
        if config.startup.done_marker:
            if "For help, type" not in config.startup.done_marker:
                warnings.append("Startup done_marker should contain 'For help, type' pattern")

        # Check logs config
        if config.logs and config.logs != "{}":
            try:
                parsed_logs = json.loads(config.logs)
                if not isinstance(parsed_logs, (dict, list)):
                    warnings.append("Logs config should be a JSON object or array")
            except Exception:
                warnings.append("Logs config is not valid JSON")

    def _check_scripts(
        self,
        issues: List[str],
        warnings: List[str],
        migration_steps: List[str],
    ) -> None:
        if not self.metadata.scripts or not self.metadata.scripts.installation:
            warnings.append("No installation script defined")
            return

        script = self.metadata.scripts.installation.script
        container = self.metadata.scripts.installation.container
        entrypoint = self.metadata.scripts.installation.entrypoint

        # Check for PTDL version in script
        if "PTDL_v1" in script:
            issues.append("Installation script references PTDL_v1 format")
            migration_steps.append("Rewrite installation script for PTDL_v2 format")

        # Check for dangerous patterns
        dangerous = [
            (r"curl\s+.*\|\s*(bash|sh)", "Pipe to shell - security risk"),
            (r"wget\s+.*\|\s*(bash|sh)", "Pipe to shell - security risk"),
            (r"eval\s+\$", "Eval with variable - security risk"),
        ]
        for pattern, desc in dangerous:
            if re.search(pattern, script, re.IGNORECASE):
                warnings.append(f"Installation script: {desc}")

        # Check container image
        if not container or not container.startswith("ghcr.io/pterodactyl/installers:"):
            warnings.append(f"Installer container '{container}' may not be v2 compatible")

        if not entrypoint or entrypoint not in ("ash", "bash", "sh"):
            warnings.append(f"Unexpected entrypoint: {entrypoint}")

    def _check_variables(self, issues: List[str], warnings: List[str]) -> None:
        env_vars = set()
        for var in self.metadata.variables:
            # Check for duplicate env_variables
            if var.env_variable in env_vars:
                issues.append(f"Duplicate env_variable: {var.env_variable}")
            env_vars.add(var.env_variable)

            # Naming convention
            if not re.match(r"^[A-Z_][A-Z0-9_]*$", var.env_variable):
                warnings.append(f"Variable '{var.name}' env_variable should be UPPER_SNAKE_CASE")

            # Validation rules
            if var.field_type == VariableType.SELECT:
                if not var.rules.enum or len(var.rules.enum) == 0:
                    warnings.append(f"Select variable '{var.name}' has no enum values")
            elif var.field_type == VariableType.NUMBER:
                if var.rules.min_value is None and var.rules.max_value is None:
                    warnings.append(f"Number variable '{var.name}' should have min/max values")

    def _check_features(self, issues: List[str], warnings: List[str]) -> None:
        features = self.metadata.features

        if "eula" in features:
            # EULA handling is automatic in v2
            pass

        if "java_version" in features:
            # Check if docker images support multiple Java versions
            java_images = [tag for tag in self.metadata.docker_images if "java" in tag.lower()]
            if not java_images:
                warnings.append("Egg declares java_version feature but no Java docker images found")


class EggMigrationHelper:
    """Helps migrate eggs from v1 to v2 format."""

    @staticmethod
    def migrate_metadata(v1_metadata: Dict[str, Any]) -> Dict[str, Any]:
        """Convert v1 egg metadata to v2 format."""
        v2 = v1_metadata.copy()

        # Update meta
        v2["meta"] = {
            "version": "PTDL_v2",
            "update_url": v1_metadata.get("meta", {}).get("update_url"),
        }

        # Convert script to scripts.installation
        if "script" in v2:
            v2["scripts"] = {
                "installation": {
                    "script": v2.pop("script"),
                    "container": "ghcr.io/pterodactyl/installers:alpine",
                    "entrypoint": "ash",
                }
            }

        # Ensure docker_images is dict
        if "docker_images" in v2 and isinstance(v2["docker_images"], list):
            v2["docker_images"] = {f"default_{i}": img for i, img in enumerate(v2["docker_images"])}

        # Ensure startup is string
        if "startup" in v2 and not isinstance(v2["startup"], str):
            v2["startup"] = str(v2["startup"])

        # Ensure config has required fields with Panel's string representation.
        if "config" not in v2 or not isinstance(v2.get("config"), dict):
            v2["config"] = {
                "files": "{}",
                "startup": json.dumps({"done": ")"}),
                "logs": "{}",
                "stop": "stop",
            }

        # Convert variables format
        if "variables" in v2:
            new_vars = []
            for var in v2["variables"]:
                if isinstance(var, dict):
                    # Ensure required fields
                    var.setdefault("field_type", "text")
                    var.setdefault("rules", {})
                    new_vars.append(var)
            v2["variables"] = new_vars

        return v2

    @staticmethod
    def suggest_docker_image_migration(image: str) -> Optional[str]:
        """Suggest yolks equivalent for legacy image."""
        migrations = {
            "pterodactyl/java": "ghcr.io/pterodactyl/yolks:java_17",
            "pterodactyl/java:8": "ghcr.io/pterodactyl/yolks:java_8",
            "pterodactyl/java:11": "ghcr.io/pterodactyl/yolks:java_11",
            "pterodactyl/java:16": "ghcr.io/pterodactyl/yolks:java_16",
            "pterodactyl/java:17": "ghcr.io/pterodactyl/yolks:java_17",
            "pterodactyl/java:21": "ghcr.io/pterodactyl/yolks:java_21",
            "pterodactyl/python": "ghcr.io/pterodactyl/yolks:python_3.11",
            "pterodactyl/nodejs": "ghcr.io/pterodactyl/yolks:nodejs_18",
            "pterodactyl/steamcmd": "ghcr.io/pterodactyl/steamcmd:latest",
        }
        return migrations.get(image)


class EggDiff:
    """Compare two egg versions and generate diff."""

    @staticmethod
    def diff(old: EggMetadata, new: EggMetadata) -> Dict[str, Any]:
        """Generate diff between two egg metadata."""
        diff = {
            "added": [],
            "removed": [],
            "modified": [],
            "docker_images": EggDiff._diff_dict(old.docker_images, new.docker_images),
            "variables": EggDiff._diff_variables(old.variables, new.variables),
            "startup_changed": old.startup != new.startup,
            "config_changed": old.config != new.config,
        }
        return diff

    @staticmethod
    def _diff_dict(old: Dict, new: Dict) -> Dict:
        return {
            "added": {k: v for k, v in new.items() if k not in old},
            "removed": {k: v for k, v in old.items() if k not in new},
            "modified": {k: {"old": old[k], "new": new[k]} for k in old if k in new and old[k] != new[k]},
        }

    @staticmethod
    def _diff_variables(old: List[EggVariable], new: List[EggVariable]) -> Dict:
        old_map = {v.env_variable: v for v in old}
        new_map = {v.env_variable: v for v in new}

        return {
            "added": [v for k, v in new_map.items() if k not in old_map],
            "removed": [v for k, v in old_map.items() if k not in new_map],
            "modified": [
                {"env_variable": k, "old": old_map[k].model_dump(), "new": new_map[k].model_dump()}
                for k in old_map if k in new_map and old_map[k] != new_map[k]
            ],
        }