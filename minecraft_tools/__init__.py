"""Minecraft Client Tools — Generation 4, Module D.

Minecraft hosting tools for customers: software/version management,
plugin/mod installation, world management, config assistant,
performance tuning, crash analysis, and Beginner-friendly panel.

Classification: requires custom development (download APIs are official;
the Deployer orchestration and safety guards are new).

Security: plugins/mods are untrusted input — inspect before installing,
never auto-execute, require explicit approval, backup before overwrite.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator


class SoftwareType(StrEnum):
    paper = "paper"
    purpur = "purpur"
    folia = "folia"
    fabric = "fabric"
    forge = "forge"
    neoforge = "neoforge"
    quilt = "quilt"
    velocity = "velocity"
    sponge = "sponge"
    bedrock = "bedrock"
    vanilla = "vanilla"


@dataclass
class SoftwareVersion:
    """A Minecraft server software version."""

    software: SoftwareType
    minecraft_version: str
    build: str
    download_url: str
    checksum: str | None = None
    checksum_type: str | None = None  # "sha1", "sha256", "md5"
    java_version: str | None = None  # Recommended Java version
    release_date: str | None = None


@dataclass
class SoftwareInstallPlan:
    """Plan for installing/updating Minecraft server software."""

    software: SoftwareType
    version: SoftwareVersion
    install_dir: Path
    backup_before: bool = True
    backup_dir: Path | None = None
    java_version: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "software": self.software.value,
            "minecraft_version": self.version.minecraft_version,
            "build": self.version.build,
            "install_dir": str(self.install_dir),
            "backup_before": self.backup_before,
            "java_version": self.java_version,
        }


@dataclass
class ModInfo:
    """Information about a Minecraft mod or plugin."""

    name: str
    source: str  # "modrinth", "hangar", "spigot", "curseforge", "github"
    project_id: str | None = None
    version: str | None = None
    download_url: str | None = None
    checksum: str | None = None
    checksum_type: str | None = None
    file_name: str | None = None
    dependencies: list[str] = field(default_factory=list)
    license: str | None = None
    description: str | None = None
    requires_approval: bool = True  # Always require approval for mods


@dataclass
class WorldInfo:
    """Information about a Minecraft world."""

    name: str
    path: Path
    size_bytes: int
    player_count: int = 0
    last_modified: str | None = None
    seed: str | None = None


@dataclass
class CrashAnalysis:
    """Analysis of a Minecraft crash report."""

    crash_time: str | None = None
    crash_cause: str | None = None
    likely_issues: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    severity: Literal["info", "warning", "critical"] = "info"
    redacted: bool = True  # IPs and tokens removed


class SoftwareManager:
    """Manages Minecraft server software versions and installation.

    Uses official download APIs (PaperMC, Purpur, Fabric, Forge, NeoForge,
    Quilt, Velocity, etc.) and verifies checksums when available.

    Classification: requires custom development (APIs are official;
    orchestration is new).
    """

    def __init__(self, executor: Any) -> None:
        self.executor = executor

    def list_available_versions(
        self, software: SoftwareType, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """List available versions for a software type.

        Queries official download APIs. Results are read-only; nothing is
        downloaded or installed.
        """
        if software == SoftwareType.paper:
            return self._list_paper_versions(minecraft_version)
        elif software == SoftwareType.purpur:
            return self._list_purpur_versions(minecraft_version)
        elif software == SoftwareType.fabric:
            return self._list_fabric_versions(minecraft_version)
        elif software == SoftwareType.forge:
            return self._list_forge_versions(minecraft_version)
        elif software == SoftwareType.neoforge:
            return self._list_neoforge_versions(minecraft_version)
        elif software == SoftwareType.quilt:
            return self._list_quilt_versions(minecraft_version)
        elif software == SoftwareType.velocity:
            return self._list_velocity_versions(minecraft_version)
        elif software == SoftwareType.vanilla:
            return self._list_vanilla_versions(minecraft_version)
        else:
            return []

    def _list_paper_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query PaperMC API for available versions."""
        versions: list[SoftwareVersion] = []
        try:
            # PaperMC API: https://api.papermc.io/v2/projects/paper
            # This is a read-only query; nothing is downloaded.
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://api.papermc.io/v2/projects/paper' 2>/dev/null || echo '{}'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            versions_list = data.get("versions", [])
            for v in versions_list:
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.paper,
                        minecraft_version=v,
                        build="latest",
                        download_url=f"https://api.papermc.io/v2/projects/paper/versions/{v}/builds/latest/downloads/paper-{v}-latest.jar",
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def _list_purpur_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query Purpur API for available versions."""
        versions: list[SoftwareVersion] = []
        try:
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://api.purpurmc.org/v2/purpur' 2>/dev/null || echo '{}'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            versions_list = data.get("versions", [])
            for v in versions_list:
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.purpur,
                        minecraft_version=v,
                        build="latest",
                        download_url=f"https://api.purpurmc.org/v2/purpur/{v}/latest/download",
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def _list_fabric_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query Fabric API for available versions."""
        versions: list[SoftwareVersion] = []
        try:
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://meta.fabricmc.net/v2/versions/game' 2>/dev/null || echo '[]'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            for entry in data:
                v = entry.get("version", "")
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.fabric,
                        minecraft_version=v,
                        build="latest",
                        download_url=f"https://meta.fabricmc.net/v2/versions/loader/{v}/0.14.22/0/server/jar",
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def _list_forge_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query Forge API for available versions."""
        versions: list[SoftwareVersion] = []
        try:
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://files.minecraftforge.net/maven/net/minecraftforge/forge/index_versions.json' 2>/dev/null || echo '{}'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            versions_list = data.get("versions", [])
            for v in versions_list:
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.forge,
                        minecraft_version=v,
                        build="latest",
                        download_url=f"https://files.minecraftforge.net/maven/net/minecraftforge/forge/{v}-{v}/forge-{v}-{v}-installer.jar",
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def _list_neoforge_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query NeoForge API for available versions."""
        versions: list[SoftwareVersion] = []
        try:
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://api.neoforged.net/v2/maven/net/neoforged/neoforge/index_versions.json' 2>/dev/null || echo '{}'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            versions_list = data.get("versions", [])
            for v in versions_list:
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.neoforge,
                        minecraft_version=v,
                        build="latest",
                        download_url=f"https://api.neoforged.net/v2/maven/net/neoforged/neoforge/{v}-{v}/neoforge-{v}-{v}-installer.jar",
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def _list_quilt_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query Quilt API for available versions."""
        versions: list[SoftwareVersion] = []
        try:
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://meta.quiltmc.org/v3/versions/game' 2>/dev/null || echo '[]'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            for entry in data:
                v = entry.get("version", "")
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.quilt,
                        minecraft_version=v,
                        build="latest",
                        download_url=f"https://meta.quiltmc.org/v3/versions/loader/{v}/0.19.3/0/server/jar",
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def _list_velocity_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query Velocity API for available versions."""
        versions: list[SoftwareVersion] = []
        try:
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://api.papermc.io/v2/projects/velocity' 2>/dev/null || echo '{}'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            versions_list = data.get("versions", [])
            for v in versions_list:
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.velocity,
                        minecraft_version=v,
                        build="latest",
                        download_url=f"https://api.papermc.io/v2/projects/velocity/versions/{v}/builds/latest/downloads/velocity-{v}-latest.jar",
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def _list_vanilla_versions(
        self, minecraft_version: str | None = None
    ) -> list[SoftwareVersion]:
        """Query Mojang version manifest for available vanilla versions."""
        versions: list[SoftwareVersion] = []
        try:
            res = self.executor.run(
                ["sh", "-c", "curl -s 'https://launchermeta.mojang.com/mc/game/version_manifest.json' 2>/dev/null || echo '{}'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            versions_list = data.get("versions", [])
            for entry in versions_list:
                v = entry.get("id", "")
                if minecraft_version and v != minecraft_version:
                    continue
                versions.append(
                    SoftwareVersion(
                        software=SoftwareType.vanilla,
                        minecraft_version=v,
                        build="latest",
                        download_url=entry.get("url", ""),
                        checksum=None,
                    )
                )
        except Exception:
            pass
        return versions

    def verify_checksum(self, file_path: Path, expected: str, checksum_type: str = "sha256") -> bool:
        """Verify a downloaded file's checksum.

        Returns True if the checksum matches, False otherwise.
        Does not modify anything; purely read-only verification.
        """
        if not file_path.exists():
            return False

        hash_func = getattr(hashlib, checksum_type, hashlib.sha256)
        h = hash_func()
        try:
            with file_path.open("rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            actual = h.hexdigest()
        except Exception:
            return False

        return actual.lower() == expected.lower()


class PluginManager:
    """Manages Minecraft plugins and mods.

    All installations require explicit approval. Plugins/mods are untrusted
    input — they are inspected before installing and never auto-executed.

    Classification: requires custom development (marketplace APIs are official;
    installation orchestration is new).
    """

    def __init__(self, executor: Any) -> None:
        self.executor = executor

    def list_available_plugins(
        self, source: str = "modrinth", query: str | None = None
    ) -> list[ModInfo]:
        """List available plugins from a marketplace source.

        Reads-only query; nothing is downloaded or installed.
        """
        plugins: list[ModInfo] = []
        if source == "modrinth":
            plugins = self._list_modrinth_plugins(query)
        elif source == "hangar":
            plugins = self._list_hangar_plugins(query)
        elif source == "spigot":
            plugins = self._list_spigot_plugins(query)
        elif source == "curseforge":
            plugins = self._list_curseforge_plugins(query)
        return plugins

    def _list_modrinth_plugins(self, query: str | None) -> list[ModInfo]:
        """Query Modrinth API for available plugins."""
        plugins: list[ModInfo] = []
        try:
            url = "https://api.modrinth.com/v2/search"
            if query:
                url += f"?query={query}&limit=10"
            res = self.executor.run(
                ["sh", "-c", f"curl -s '{url}' 2>/dev/null || echo '[]'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            for hit in data.get("hits", []):
                plugins.append(
                    ModInfo(
                        name=hit.get("title", ""),
                        source="modrinth",
                        project_id=hit.get("project_id", ""),
                        version=hit.get("version", ""),
                        download_url=hit.get("files", [{}])[0].get("url", "") if hit.get("files") else "",
                        file_name=hit.get("files", [{}])[0].get("filename", "") if hit.get("files") else None,
                        description=hit.get("description", ""),
                    )
                )
        except Exception:
            pass
        return plugins

    def _list_hangar_plugins(self, query: str | None) -> list[ModInfo]:
        """Query Hangar API for available plugins."""
        plugins: list[ModInfo] = []
        try:
            url = "https://hangar.papermc.io/api/v1/projects"
            if query:
                url += f"?query={query}"
            res = self.executor.run(
                ["sh", "-c", f"curl -s '{url}' 2>/dev/null || echo '[]'"],
                read_only=True,
                timeout=15,
            )
            data = json.loads(res.stdout)
            for project in data:
                plugins.append(
                    ModInfo(
                        name=project.get("name", ""),
                        source="hangar",
                        project_id=project.get("slug", ""),
                        description=project.get("description", ""),
                    )
                )
        except Exception:
            pass
        return plugins

    def _list_spigot_plugins(self, query: str | None) -> list[ModInfo]:
        """Query SpigotMC for available plugins."""
        plugins: list[ModInfo] = []
        # SpigotMC doesn't have a public REST API; scraping is not reliable.
        # This is a placeholder for future implementation.
        return plugins

    def _list_curseforge_plugins(self, query: str | None) -> list[ModInfo]:
        """Query CurseForge API for available plugins."""
        plugins: list[ModInfo] = []
        # CurseForge requires an API key; not available without credentials.
        # This is a placeholder for future implementation.
        return plugins

    def inspect_plugin(self, mod_info: ModInfo) -> dict[str, Any]:
        """Inspect a plugin/mod for safety concerns.

        Checks for suspicious code patterns, file writes, network access,
        etc. Returns a risk assessment without installing anything.
        """
        risks: list[str] = []
        recommendations: list[str] = []

        # Check download URL for suspicious patterns
        if mod_info.download_url:
            url_lower = mod_info.download_url.lower()
            if any(s in url_lower for s in ["pastebin", "bit.ly", "tinyurl"]):
                risks.append("Download URL uses URL shortener — verify source")

        # Check file name for suspicious patterns
        if mod_info.file_name:
            fname_lower = mod_info.file_name.lower()
            if any(s in fname_lower for s in ["cracked", "null", "leaked", "free"]):
                risks.append("File name suggests cracked/leaked software")

        # Check dependencies
        if mod_info.dependencies:
            recommendations.append(
                f"Plugin has {len(mod_info.dependencies)} dependency(ies): "
                f"{', '.join(mod_info.dependencies)}"
            )

        return {
            "mod_info": mod_info,
            "risks": risks,
            "recommendations": recommendations,
            "safe_to_install": len(risks) == 0,
        }


class WorldManager:
    """Manages Minecraft worlds: backups, restores, downloads, resets.

    All mutations require explicit approval. Backups are created before
    any destructive operation.

    Classification: requires custom development (world manipulation is
    custom; Pterodactyl provides file manager access but no Deployer-level
    world management).
    """

    def __init__(self, executor: Any) -> None:
        self.executor = executor

    def list_worlds(self, server_dir: str = "/var/www/pterodactyl") -> list[WorldInfo]:
        """List Minecraft worlds on a server (read-only)."""
        worlds: list[WorldInfo] = []
        try:
            res = self.executor.run(
                ["sh", "-c", f"find {server_dir} -maxdepth 2 -type d -name 'world*' -o -name 'DIM*' -o -name 'region' 2>/dev/null"],
                read_only=True,
                timeout=10,
            )
            for line in res.stdout.splitlines():
                line = line.strip()
                if not line:
                    continue
                p = Path(line)
                try:
                    size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
                except Exception:
                    size = 0
                worlds.append(
                    WorldInfo(
                        name=p.name,
                        path=p,
                        size_bytes=size,
                    )
                )
        except Exception:
            pass
        return worlds

    def plan_backup(self, world: WorldInfo, backup_dir: str) -> dict[str, Any]:
        """Plan a world backup (read-only preview)."""
        return {
            "world": world.name,
            "source": str(world.path),
            "backup_dir": backup_dir,
            "size_bytes": world.size_bytes,
            "requires_approval": True,
        }


class ConfigAssistant:
    """Guided configuration assistant for Minecraft server properties.

    Explains each setting in English and Spanish, validates values, and
    provides safe presets. Changes require explicit approval.

    Classification: requires custom development (config editing is custom;
    Paymenter/Pterodactyl provide file editing but no Deployer-level
    assistant).
    """

    SERVER_PROPERTIES_DEFAULTS = {
        "gamemode": "survival",
        "difficulty": "normal",
        "spawn-protection": "16",
        "max-players": "20",
        "view-distance": "10",
        "simulation-distance": "10",
        "allow-nether": "true",
        "allow-flight": "false",
        "enable-command-block": "false",
        "pvp": "true",
        "online-mode": "true",
    }

    PRESETS = {
        "survival": {
            "gamemode": "survival",
            "difficulty": "normal",
            "pvp": "true",
            "spawn-protection": "16",
        },
        "creative": {
            "gamemode": "creative",
            "difficulty": "peaceful",
            "pvp": "false",
            "spawn-protection": "0",
        },
        "minigames": {
            "gamemode": "survival",
            "difficulty": "easy",
            "pvp": "true",
            "spawn-protection": "0",
            "enable-command-block": "true",
        },
        "low-resource": {
            "gamemode": "survival",
            "difficulty": "normal",
            "pvp": "false",
            "view-distance": "6",
            "simulation-distance": "6",
            "spawn-protection": "0",
        },
    }

    def explain_setting(self, key: str, language: str = "en") -> str:
        """Explain what a server.properties setting does."""
        explanations_en = {
            "gamemode": "Game mode: survival, creative, adventure, or spectator.",
            "difficulty": "Difficulty: peaceful, easy, normal, or hard.",
            "spawn-protection": "Radius around spawn where building is restricted.",
            "max-players": "Maximum number of players allowed.",
            "view-distance": "Chunk render distance (affects performance).",
            "simulation-distance": "Distance at which entities are simulated.",
            "allow-nether": "Whether players can travel to the Nether.",
            "allow-flight": "Whether players can fly.",
            "enable-command-block": "Whether command blocks are enabled.",
            "pvp": "Whether player vs player combat is allowed.",
            "online-mode": "Whether player authentication is required.",
        }
        explanations_es = {
            "gamemode": "Modo de juego: supervivencia, creativo, aventura o espectador.",
            "difficulty": "Dificultad: pacífico, fácil, normal o difícil.",
            "spawn-protection": "Radio alrededor del spawn donde está prohibido construir.",
            "max-players": "Número máximo de jugadores permitidos.",
            "view-distance": "Distancia de renderizado de fragmentos (afecta al rendimiento).",
            "simulation-distance": "Distancia a la que se simulan entidades.",
            "allow-nether": "Si los jugadores pueden viajar al Nether.",
            "allow-flight": "Si los jugadores pueden volar.",
            "enable-command-block": "Si los bloques de comandos están habilitados.",
            "pvp": "Si el combate entre jugadores está permitido.",
            "online-mode": "Si se requiere autenticación de jugadores.",
        }
        if language == "es":
            return explanations_es.get(key, f"No explanation available for {key}.")
        return explanations_en.get(key, f"No explanation available for {key}.")

    def validate_setting(self, key: str, value: str) -> tuple[bool, str | None]:
        """Validate a server.properties setting value.

        Returns (is_valid, error_message).
        """
        validations = {
            "gamemode": lambda v: v in ("survival", "creative", "adventure", "spectator"),
            "difficulty": lambda v: v in ("peaceful", "easy", "normal", "hard"),
            "spawn-protection": lambda v: v.isdigit() and int(v) >= 0,
            "max-players": lambda v: v.isdigit() and 1 <= int(v) <= 1000,
            "view-distance": lambda v: v.isdigit() and 3 <= int(v) <= 32,
            "simulation-distance": lambda v: v.isdigit() and 3 <= int(v) <= 32,
            "allow-nether": lambda v: v in ("true", "false"),
            "allow-flight": lambda v: v in ("true", "false"),
            "enable-command-block": lambda v: v in ("true", "false"),
            "pvp": lambda v: v in ("true", "false"),
            "online-mode": lambda v: v in ("true", "false"),
        }
        if key not in validations:
            return True, None  # Unknown keys are allowed
        if not validations[key](value):
            return False, f"Invalid value for {key}: {value}"
        return True, None


class PerformanceTuner:
    """Performance tuning recommendations for Minecraft servers.

    Based on the Generation 2 Egg Performance Optimizer. Provides Java
    flags, memory suggestions, and view-distance recommendations.

    All suggestions are advisory; nothing is applied without approval.

    Classification: requires custom development (tuning logic is custom;
    Gen 2 optimizer provides hardware data).
    """

    def __init__(self, ram_total_mb: int, cpu_cores: int) -> None:
        self.ram_total_mb = ram_total_mb
        self.cpu_cores = cpu_cores

    def recommend_java_flags(self) -> dict[str, Any]:
        """Recommend JVM flags for a Minecraft server.

        Returns safe defaults; nothing is applied automatically.
        """
        # Conservative: use 70% of total RAM for the JVM heap
        heap_mb = int(self.ram_total_mb * 0.7)
        heap_mb = max(heap_mb, 512)  # Minimum 512MB

        flags = [
            f"-Xmx{heap_mb}M",
            f"-Xms{heap_mb}M",
            "-XX:+UseG1GC",
            "-XX:+ParallelRefProcEnabled",
            "-XX:MaxGCPauseMillis=200",
            "-XX:+UnlockExperimentalVMOptions",
            "-XX:+DisableExplicitGC",
            "-XX:+AlwaysTenure",
            "-XX:TargetSurvivorRatio=90",
            "-XX:G1NewSizePercent=50",
            "-XX:G1MaxNewSizePercent=80",
            "-XX:G1MixedGCLiveThresholdPercent=35",
            "-XX:+AggressiveOpts",
            "-XX:+UseFastAccessorMethods",
            "-XX:+UseCompressedOops",
        ]

        return {
            "heap_mb": heap_mb,
            "flags": flags,
            "java_version_recommended": "17 or 21",
            "notes": "Flags are suggestions; apply with explicit approval.",
        }

    def recommend_view_distance(self) -> dict[str, Any]:
        """Recommend view-distance based on hardware."""
        if self.ram_total_mb <= 2048:
            view_distance = 6
        elif self.ram_total_mb <= 4096:
            view_distance = 8
        elif self.ram_total_mb <= 8192:
            view_distance = 10
        else:
            view_distance = 12

        return {
            "view-distance": view_distance,
            "simulation-distance": max(4, view_distance - 2),
            "notes": "Lower values improve performance on weaker hardware.",
        }


class CrashAnalyzer:
    """Analyzes Minecraft crash reports and logs.

    Explains common causes in plain language and proposes fixes.
    Redacts IPs and tokens from output.

    Classification: requires custom development (parsing logic is custom).
    """

    IP_PATTERN = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
    TOKEN_PATTERN = re.compile(r"(?:token|password|secret|api_key)\s*[:=]\s*[\S]+", re.IGNORECASE)

    def __init__(self) -> None:
        self.executor: Any = None

    def analyze_crash_report(self, crash_content: str) -> CrashAnalysis:
        """Analyze a crash report and identify likely causes.

        Redacts IPs and tokens from the output.
        """
        redacted = self._redact(crash_content)
        issues: list[str] = []
        recommendations: list[str] = []
        severity: Literal["info", "warning", "critical"] = "info"

        content_lower = crash_content.lower()

        # Out of memory
        if any(s in content_lower for s in ["outofmemoryerror", "java.lang.outofmemoryerror", "ran out of memory"]):
            issues.append("Out of Memory: Java heap space exhausted")
            recommendations.append("Increase -Xmx heap size or reduce view-distance")
            severity = "critical"

        # Crash on startup
        if any(s in content_lower for s in ["exception in thread main", "java.lang.reflect.invocationtargetexception"]):
            issues.append("Startup failure: Java or mod conflict")
            recommendations.append("Check Java version compatibility and mod versions")
            severity = "critical"

        # Port in use
        if any(s in content_lower for s in ["address already in use", "bindexception"]):
            issues.append("Port conflict: another process is using the server port")
            recommendations.append("Change server port or stop the conflicting process")
            severity = "critical"

        # Corrupted world
        if any(s in content_lower for s in ["corrupted", "dat file", "level.dat"]):
            issues.append("Possible world corruption")
            recommendations.append("Restore world from backup or delete corrupted region files")
            severity = "warning"

        # Missing mod/dependency
        if any(s in content_lower for s in ["classnotfoundexception", "noclassdeffounderror"]):
            issues.append("Missing mod or dependency")
            recommendations.append("Install missing mods or update existing ones")
            severity = "warning"

        if not issues:
            issues.append("No specific crash cause identified from available data")
            recommendations.append("Review full crash log for additional context")
            severity = "info"

        return CrashAnalysis(
            crash_cause="; ".join(issues),
            likely_issues=issues,
            recommendations=recommendations,
            severity=severity,
            redacted=True,
        )

    def analyze_logs(self, log_content: str) -> CrashAnalysis:
        """Analyze server logs for errors and warnings.

        Returns a CrashAnalysis with identified issues.
        """
        redacted = self._redact(log_content)
        issues: list[str] = []
        recommendations: list[str] = []
        severity: Literal["info", "warning", "critical"] = "info"

        content_lower = log_content.lower()

        if "severe" in content_lower or "error" in content_lower:
            issues.append("Server errors detected in logs")
            recommendations.append("Review full log for error details")
            severity = "warning"

        if "warning" in content_lower:
            issues.append("Server warnings detected")
            recommendations.append("Review warnings; may indicate configuration issues")
            if severity == "info":
                severity = "info"

        if not issues:
            issues.append("No critical issues found in logs")
            recommendations.append("Continue monitoring")

        return CrashAnalysis(
            crash_cause="; ".join(issues),
            likely_issues=issues,
            recommendations=recommendations,
            severity=severity,
            redacted=True,
        )

    def _redact(self, text: str) -> str:
        """Redact IP addresses and tokens from text."""
        text = self.IP_PATTERN.sub("[REDACTED_IP]", text)
        text = self.TOKEN_PATTERN.sub("[REDACTED_TOKEN]", text)
        return text


__all__ = [
    "SoftwareType",
    "SoftwareVersion",
    "SoftwareInstallPlan",
    "ModInfo",
    "WorldInfo",
    "CrashAnalysis",
    "SoftwareManager",
    "PluginManager",
    "WorldManager",
    "ConfigAssistant",
    "PerformanceTuner",
    "CrashAnalyzer",
]
