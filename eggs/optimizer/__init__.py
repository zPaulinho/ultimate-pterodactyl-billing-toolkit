"""Egg performance optimizer for resource estimation and configuration tuning."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from eggs.models import EggMetadata, OptimizationSuggestion, EggOptimizationReport

logger = logging.getLogger(__name__)

# Java version recommendations based on Minecraft version
JAVA_VERSION_MAP = {
    "1.20.4": "21",
    "1.20.1": "17",
    "1.19.4": "17",
    "1.18.2": "17",
    "1.17.1": "16",
    "1.16.5": "8",
    "1.12.2": "8",
}

# Aikar's recommended JVM flags for Minecraft
AIKAR_FLAGS = [
    "-XX:+UseG1GC",
    "-XX:+ParallelRefProcEnabled",
    "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:+DisableExplicitGC",
    "-XX:+AlwaysPreTouch",
    "-XX:G1NewSizePercent=30",
    "-XX:G1MaxNewSizePercent=40",
    "-XX:G1HeapRegionSize=8M",
    "-XX:G1ReservePercent=20",
    "-XX:G1HeapWastePercent=5",
    "-XX:G1MixedGCCountTarget=4",
    "-XX:InitiatingHeapOccupancyPercent=15",
    "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1RSetUpdatingPauseTimePercent=5",
    "-XX:SurvivorRatio=32",
    "-XX:+PerfDisableSharedMem",
    "-XX:MaxTenuringThreshold=1",
]

# Deprecated flags to avoid
DEPRECATED_FLAGS = [
    "-XX:+UseConcMarkSweepGC",
    "-XX:+CMSParallelRemarkEnabled",
    "-XX:+CMSIncrementalMode",
    "-XX:+UseParNewGC",
]

# Memory estimation formulas (MB)
BASE_MEMORY = {
    "minecraft": {
        "vanilla": {"base": 512, "per_player": 50},
        "paper": {"base": 1024, "per_player": 80},
        "fabric": {"base": 768, "per_player": 60},
        "forge": {"base": 1536, "per_player": 100},
    },
    "steam": {
        "base": 1024,
        "per_player": 100,
    },
    "applications": {
        "base": 256,
        "per_player": 20,
    },
}

CPU_ESTIMATES = {
    "minecraft": {
        "vanilla": {"base": 0.5, "per_player": 0.1},
        "paper": {"base": 0.3, "per_player": 0.05},
        "fabric": {"base": 0.4, "per_player": 0.08},
        "forge": {"base": 0.8, "per_player": 0.15},
    },
    "steam": {"base": 1.0, "per_player": 0.2},
    "applications": {"base": 0.2, "per_player": 0.05},
}

STORAGE_ESTIMATES = {
    "minecraft": {
        "vanilla": {"base_gb": 2, "per_player_gb": 0.5},
        "paper": {"base_gb": 3, "per_player_gb": 0.3},
        "fabric": {"base_gb": 2, "per_player_gb": 0.4},
        "forge": {"base_gb": 5, "per_player_gb": 1.0},
    },
    "steam": {"base_gb": 10, "per_player_gb": 1.0},
    "applications": {"base_gb": 1, "per_player_gb": 0.1},
}


@dataclass
class ResourceEstimate:
    """Estimated resource requirements."""
    min_ram_mb: int
    recommended_ram_mb: int
    max_ram_mb: int
    min_cpu_cores: float
    recommended_cpu_cores: float
    min_storage_gb: float
    recommended_storage_gb: float
    player_capacity: int
    confidence: str  # "high", "medium", "low"


class EggOptimizer:
    """Analyzes eggs and provides optimization recommendations."""

    def __init__(self, metadata: EggMetadata) -> None:
        self.metadata = metadata

    def analyze(self) -> EggOptimizationReport:
        """Full optimization analysis."""
        suggestions = []

        # Java version analysis
        java_suggestion = self._analyze_java_version()
        if java_suggestion:
            suggestions.append(java_suggestion)

        # Startup flags analysis
        startup_suggestion = self._analyze_startup_flags()
        if startup_suggestion:
            suggestions.append(startup_suggestion)

        # Docker image analysis
        docker_suggestion = self._analyze_docker_images()
        if docker_suggestion:
            suggestions.append(docker_suggestion)

        # Resource estimates
        resource_estimates = self._estimate_resources()

        return EggOptimizationReport(
            egg_name=self.metadata.name,
            java_version_analysis=java_suggestion,
            startup_flags_analysis=startup_suggestion,
            docker_image_analysis=docker_suggestion,
            resource_estimates=resource_estimates,
            suggestions=suggestions,
        )

    def _analyze_java_version(self) -> Optional[OptimizationSuggestion]:
        """Analyze and recommend Java version."""
        mc_version = self._extract_minecraft_version()
        if not mc_version:
            return None

        if mc_version in JAVA_VERSION_MAP:
            recommended = JAVA_VERSION_MAP[mc_version]
            images = [str(v) for v in self.metadata.docker_images.values()]
            has_correct_java = any(
                f"java_{recommended}" in img.lower() or f"java{recommended}" in img.lower()
                for img in images
            )
            current_images = [f"{k}: {v}" for k, v in self.metadata.docker_images.items()]

            if not has_correct_java:
                return OptimizationSuggestion(
                    category="java_version",
                    title=f"Java Version for Minecraft {mc_version}",
                    description=f"Minecraft {mc_version} runs best on Java {recommended}. "
                                f"Current images: {', '.join(current_images)}",
                    impact="high",
                    effort="low",
                    current_value=", ".join(current_images),
                    recommended_value=f"Java {recommended} (e.g., ghcr.io/pterodactyl/yolks:java_{recommended})",
                    references=[
                        "https://minecraft.wiki/wiki/Java_version",
                        "https://github.com/PaperMC/Paper#requirements",
                    ],
                )

        return None

    def _analyze_startup_flags(self) -> Optional[OptimizationSuggestion]:
        """Analyze startup command for JVM flags."""
        startup = self.metadata.startup
        if not startup or "java" not in startup.lower():
            return None

        issues = []
        recommendations = []

        # Check for deprecated flags
        for flag in DEPRECATED_FLAGS:
            if flag in startup:
                issues.append(f"Deprecated flag: {flag}")

        # Check for Aikar flags
        aikar_count = sum(1 for flag in AIKAR_FLAGS if flag in startup)
        if aikar_count < 5:
            recommendations.append("Consider using Aikar's recommended flags for better GC performance")

        # Check for MaxRAMPercentage
        if "-XX:MaxRAMPercentage" not in startup:
            recommendations.append("Add -XX:MaxRAMPercentage=95.0 for dynamic heap sizing")

        # Check for G1GC
        if "-XX:+UseG1GC" not in startup:
            recommendations.append("Add -XX:+UseG1GC for modern garbage collection")

        if issues or recommendations:
            return OptimizationSuggestion(
                category="startup_flags",
                title="JVM Startup Flags Optimization",
                description="Startup command can be optimized for better performance and stability.",
                impact="high" if issues else "medium",
                effort="low",
                current_value=startup,
                recommended_value=self._build_optimized_startup(startup),
                references=[
                    "https://aikar.co/2018/07/02/tuning-the-jvm-g1gc/",
                    "https://docs.papermc.io/paper/aikars-flags",
                ],
            )

        return None

    def _build_optimized_startup(self, current: str) -> str:
        """Build optimized startup command."""
        # Extract jar file reference
        jar_match = re.search(r'(\{\{SERVER_JARFILE\}\}|\S+\.jar)', current)
        jar = jar_match.group(1) if jar_match else "{{SERVER_JARFILE}}"

        # Build optimized command
        parts = [
            "java",
            "-Xms128M",
            "-XX:MaxRAMPercentage=95.0",
            *AIKAR_FLAGS,
            "-Dterminal.jline=false",
            "-Dterminal.ansi=true",
            "-jar", jar,
        ]
        return " ".join(parts)

    def _analyze_docker_images(self) -> Optional[OptimizationSuggestion]:
        """Analyze docker images for best practices."""
        if not self.metadata.docker_images:
            return OptimizationSuggestion(
                category="docker_images",
                title="Missing Docker Images",
                description="Egg has no docker images defined. At least one image is required.",
                impact="high",
                effort="medium",
                current_value="none",
                recommended_value="ghcr.io/pterodactyl/yolks:java_21 (or appropriate)",
                references=["https://github.com/pterodactyl/yolks"],
            )

        issues = []
        recommendations = []

        for tag, image in self.metadata.docker_images.items():
            # Check for legacy images
            is_official_ghcr = image.startswith("ghcr.io/pterodactyl/")
            if image.startswith("quay.io/pterodactyl/") or ("pterodactyl/" in image and not is_official_ghcr):
                issues.append(f"Image '{tag}' uses legacy registry: {image}")
                recommendations.append(f"Migrate '{tag}' to ghcr.io/pterodactyl/yolks equivalent")

            # Check for latest tag
            if ":latest" in image and "yolks" not in image:
                issues.append(f"Image '{tag}' uses ':latest' tag (unpredictable)")
                recommendations.append("Pin to specific version tags")

            # Check for multi-arch
            if "yolks" in image and "java_" not in image:
                recommendations.append("Consider using version-specific Java images (java_8, java_11, etc.)")

        if issues or recommendations:
            return OptimizationSuggestion(
                category="docker_images",
                title="Docker Image Optimization",
                description="Docker images can be improved for stability and performance.",
                impact="medium",
                effort="low",
                current_value=", ".join(f"{k}={v}" for k, v in self.metadata.docker_images.items()),
                recommended_value="ghcr.io/pterodactyl/yolks:java_21, java_17, java_11, java_8",
                references=["https://github.com/pterodactyl/yolks"],
            )

        return None

    def _estimate_resources(self) -> Dict[str, Any]:
        """Estimate resource requirements based on egg type and configuration."""
        category = self._determine_category()
        subcategory = self._determine_subcategory()

        # Get base estimates. Category tables are either nested per server type
        # (minecraft) or flat (steam/applications).
        base = self._lookup_estimate(BASE_MEMORY, category, subcategory, {"base": 1024, "per_player": 50})
        cpu_base = self._lookup_estimate(CPU_ESTIMATES, category, subcategory, {"base": 0.5, "per_player": 0.1})
        storage_base = self._lookup_estimate(STORAGE_ESTIMATES, category, subcategory, {"base_gb": 2, "per_player_gb": 0.5})

        # Estimate for different player counts
        estimates = {}
        for players in [1, 5, 10, 20, 32, 50, 100]:
            ram = base["base"] + base["per_player"] * players
            cpu = cpu_base["base"] + cpu_base["per_player"] * players
            storage = storage_base["base_gb"] + storage_base["per_player_gb"] * players

            estimates[f"{players}_players"] = {
                "ram_mb": int(min(ram, 65536)),  # Cap at 64GB
                "cpu_cores": round(cpu, 2),
                "storage_gb": round(storage, 1),
            }

        # Determine recommended player capacity based on typical server
        if category == "minecraft":
            recommended_players = 20
        elif category == "steam":
            recommended_players = 32
        else:
            recommended_players = 10

        recommended = estimates[f"{recommended_players}_players"]

        return {
            "category": category,
            "subcategory": subcategory,
            "player_scaling": estimates,
            "recommended": {
                "players": recommended_players,
                "ram_mb": recommended["ram_mb"],
                "cpu_cores": recommended["cpu_cores"],
                "storage_gb": recommended["storage_gb"],
            },
            "minimum": estimates["1_players"],
            "maximum": estimates["100_players"],
            "notes": self._get_estimation_notes(category, subcategory),
        }

    @staticmethod
    def _lookup_estimate(table: Dict[str, Any], category: str, subcategory: str, fallback: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve nested (per server type) or flat category estimate tables."""
        category_table = table.get(category)
        if not isinstance(category_table, dict):
            return dict(fallback)
        if "base" in category_table or "base_gb" in category_table:
            return dict(category_table)
        sub = category_table.get(subcategory)
        if isinstance(sub, dict):
            return dict(sub)
        return dict(fallback)

    def _determine_category(self) -> str:
        """Determine egg category from metadata."""
        name_lower = self.metadata.name.lower()
        desc_lower = self.metadata.description.lower()

        def has_keyword(*keywords: str) -> bool:
            for keyword in keywords:
                if re.search(rf"\b{re.escape(keyword)}\b", name_lower) or re.search(
                    rf"\b{re.escape(keyword)}\b", desc_lower
                ):
                    return True
            return False

        if has_keyword("minecraft", "paper", "fabric", "forge", "spigot", "bukkit"):
            return "minecraft"
        if has_keyword("steam", "srcds", "csgo", "tf2", "gmod", "ark", "rust"):
            return "steam"
        return "applications"

    def _determine_subcategory(self) -> str:
        """Determine egg subcategory."""
        name_lower = self.metadata.name.lower()
        desc_lower = self.metadata.description.lower()

        if "paper" in name_lower or "paper" in desc_lower:
            return "paper"
        if "fabric" in name_lower or "fabric" in desc_lower:
            return "fabric"
        if "forge" in name_lower or "forge" in desc_lower:
            return "forge"
        if any(kw in name_lower for kw in ["vanilla", "minecraft server"]):
            return "vanilla"
        return "vanilla"

    def _extract_minecraft_version(self) -> Optional[str]:
        """Extract Minecraft version from egg metadata."""
        # Check variables for MINECRAFT_VERSION
        for var in self.metadata.variables:
            if var.env_variable == "MINECRAFT_VERSION":
                return var.default_value if var.default_value != "latest" else None

        # Check description for version
        version_pattern = r"(1\.\d+(?:\.\d+)?)"
        match = re.search(version_pattern, self.metadata.description)
        if match:
            return match.group(1)

        # Check docker images for version hints
        for tag in self.metadata.docker_images:
            if "1." in tag:
                match = re.search(r"(1\.\d+(?:\.\d+)?)", tag)
                if match:
                    return match.group(1)

        return None

    def _get_estimation_notes(self, category: str, subcategory: str) -> List[str]:
        notes = []
        if category == "minecraft":
            if subcategory == "forge":
                notes.append("Forge modpacks require significantly more RAM (2-4GB base + 100MB/player)")
            elif subcategory == "paper":
                notes.append("Paper is optimized; can handle more players per GB than vanilla")
        elif category == "steam":
            notes.append("Steam games vary widely; check specific game requirements")
        return notes


class StartupOptimizer:
    """Optimizes startup commands for specific workloads."""

    @staticmethod
    def optimize_for_minecraft(
        mc_version: str,
        server_type: str = "paper",
        max_ram_gb: int = 4,
    ) -> str:
        """Generate an optimized Minecraft JVM startup command.

        Aikar's flags are safe for any Java server jar (vanilla, Paper, Fabric,
        Forge); ``server_type``/``mc_version``/``max_ram_gb`` are accepted for
        call-site compatibility and future per-loader tuning but no unverified
        loader-specific flags are injected. Heap sizing is delegated to the
        container via ``-XX:MaxRAMPercentage``.
        """
        _ = (mc_version, server_type, max_ram_gb)  # documented as informational
        flags = [
            "java",
            "-Xms128M",
            "-XX:MaxRAMPercentage=95.0",
            *AIKAR_FLAGS,
            "-Dterminal.jline=false",
            "-Dterminal.ansi=true",
            "-jar",
            "{{SERVER_JARFILE}}",
        ]
        return " ".join(flags)

    @staticmethod
    def optimize_for_java_app(
        main_class: str,
        max_ram_gb: int = 2,
        extra_args: List[str] = None,
    ) -> str:
        """Generate optimized Java application startup."""
        flags = [
            "java",
            "-Xms128M",
            f"-XX:MaxRAMPercentage=90.0",
            "-XX:+UseG1GC",
            "-XX:MaxGCPauseMillis=100",
            "-Dfile.encoding=UTF-8",
        ]
        if extra_args:
            flags.extend(extra_args)
        flags.extend(["-cp", "{{CLASSPATH}}", main_class])
        return " ".join(flags)


class DockerImageOptimizer:
    """Optimizes Docker image selection for eggs."""

    YOLKS_MAPPING = {
        "java_8": "ghcr.io/pterodactyl/yolks:java_8",
        "java_11": "ghcr.io/pterodactyl/yolks:java_11",
        "java_17": "ghcr.io/pterodactyl/yolks:java_17",
        "java_21": "ghcr.io/pterodactyl/yolks:java_21",
        "python_3.11": "ghcr.io/pterodactyl/yolks:python_3.11",
        "nodejs_18": "ghcr.io/pterodactyl/yolks:nodejs_18",
        "nodejs_20": "ghcr.io/pterodactyl/yolks:nodejs_20",
        "deno": "ghcr.io/pterodactyl/yolks:deno",
        "steamcmd": "ghcr.io/pterodactyl/steamcmd:latest",
        "ubuntu": "ghcr.io/pterodactyl/yolks:ubuntu",
        "alpine": "ghcr.io/pterodactyl/yolks:alpine",
    }

    @classmethod
    def suggest_images(cls, egg: EggMetadata) -> Dict[str, str]:
        """Suggest optimal docker images for egg."""
        suggestions = {}

        # Detect primary runtime
        runtimes = set()
        for var in egg.variables:
            if var.env_variable in ("JAVA_VERSION", "PYTHON_VERSION", "NODE_VERSION"):
                runtimes.add(var.default_value.lower())

        if not runtimes:
            # Infer from startup command
            startup = egg.startup.lower()
            if "java" in startup:
                runtimes.add("java")
            if "python" in startup:
                runtimes.add("python")
            if "node" in startup:
                runtimes.add("node")

        # Add suggestions
        for runtime in runtimes:
            if runtime.startswith("java"):
                ver = runtime.replace("java", "").replace("_", "")
                if ver in ("8", "11", "17", "21"):
                    suggestions[f"Java {ver}"] = cls.YOLKS_MAPPING[f"java_{ver}"]
            elif runtime.startswith("python"):
                suggestions["Python 3.11"] = cls.YOLKS_MAPPING["python_3.11"]
            elif runtime.startswith("node"):
                suggestions["Node.js 18"] = cls.YOLKS_MAPPING["nodejs_18"]

        # Always add steamcmd if steam game
        if any(kw in egg.name.lower() for kw in ["steam", "srcds", "csgo", "tf2", "ark"]):
            suggestions["SteamCMD"] = cls.YOLKS_MAPPING["steamcmd"]

        return suggestions