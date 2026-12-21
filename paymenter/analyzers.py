"""Local reference environment analyzer (Generation 3, Phase 3k, §17).

Read-only analyzer for the local Pterodactyl v2 reference environment
(`/Users/antonio/Ptero`) and any local Paymenter installation. Inspects
structure, Docker Compose, .env key NAMES only (never values), web server,
DB/Redis, queues, scheduler, customizations and scripts.

Security rules:
- Never copy or record secret VALUES from .env or any credentials file.
- Never modify the reference environment.
- If the reference is inaccessible, report that instead of inventing findings.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator

_ENV_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")
_DOCKER_COMPOSE_SERVICE_RE = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")


@dataclass
class ReferenceFile:
    """A file observed in the reference environment (metadata only)."""

    path: str
    size_bytes: int
    is_config: bool
    is_secret: bool


@dataclass
class DockerComposeSummary:
    """Summary of a docker-compose.yml (services, images, volumes)."""

    services: list[str] = field(default_factory=list)
    images: dict[str, str] = field(default_factory=dict)
    volumes: list[str] = field(default_factory=list)
    networks: list[str] = field(default_factory=list)


@dataclass
class ReferenceAnalysis:
    """Read-only analysis result for a reference environment."""

    environment: Literal["pterodactyl", "paymenter", "unknown"]
    root_path: str
    exists: bool
    files: list[ReferenceFile] = field(default_factory=list)
    docker_compose: DockerComposeSummary | None = None
    env_keys: list[str] = field(default_factory=list)  # NAMES only, never values
    web_server: str | None = None
    database: dict[str, Any] = field(default_factory=dict)
    redis: dict[str, Any] = field(default_factory=dict)
    queues: dict[str, Any] = field(default_factory=dict)
    scheduler: dict[str, Any] = field(default_factory=dict)
    customizations: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "environment": self.environment,
            "root_path": self.root_path,
            "exists": self.exists,
            "files": [
                {
                    "path": f.path,
                    "size_bytes": f.size_bytes,
                    "is_config": f.is_config,
                    "is_secret": f.is_secret,
                }
                for f in self.files
            ],
            "docker_compose": (
                {
                    "services": self.docker_compose.services,
                    "images": self.docker_compose.images,
                    "volumes": self.docker_compose.volumes,
                    "networks": self.docker_compose.networks,
                }
                if self.docker_compose
                else None
            ),
            "env_keys": list(self.env_keys),
            "web_server": self.web_server,
            "database": self.database,
            "redis": self.redis,
            "queues": self.queues,
            "scheduler": self.scheduler,
            "customizations": list(self.customizations),
            "scripts": list(self.scripts),
            "notes": list(self.notes),
        }


class ReferenceEnvironmentAnalyzer:
    """Read-only analyzer for local reference environments.

    Intended for `/Users/antonio/Ptero` (Pterodactyl v2) and any local
    Paymenter installation. Never reads secret values, never modifies files.
    """

    # Filenames that are configuration (not secret values).
    _CONFIG_FILENAMES = {
        "docker-compose.yml",
        "docker-compose.yaml",
        "docker-compose.override.yml",
        "nginx.conf",
        "apache2.conf",
        "php.ini",
        "www.conf",
        ".env.example",
    }

    # Filenames that likely hold secrets (we record NAMES only, never values).
    _SECRET_FILENAMES = {
        ".env",
        ".env.production",
        ".env.local",
        "secrets.json",
        "credentials.json",
    }

    def __init__(self, root_path: str | Path) -> None:
        self.root_path = Path(root_path)

    def analyze(self) -> ReferenceAnalysis:
        """Analyze the reference environment read-only."""
        analysis = ReferenceAnalysis(
            environment=self._detect_environment(),
            root_path=str(self.root_path),
            exists=self.root_path.exists(),
        )
        if not analysis.exists:
            analysis.notes.append(
                f"Reference environment not found at {self.root_path}; "
                "provide diagnostic output or files instead of inventing findings."
            )
            return analysis

        # Inventory files (metadata only).
        analysis.files = self._inventory_files()

        # Docker Compose.
        analysis.docker_compose = self._analyze_docker_compose()

        # .env key names only (never values).
        analysis.env_keys = self._collect_env_key_names()

        # Web server, DB, Redis, queues, scheduler.
        analysis.web_server = self._detect_web_server()
        analysis.database = self._detect_database()
        analysis.redis = self._detect_redis()
        analysis.queues = self._detect_queues()
        analysis.scheduler = self._detect_scheduler()

        # Customizations and scripts.
        analysis.customizations = self._detect_customizations()
        analysis.scripts = self._detect_scripts()

        return analysis

    # ------------------------------------------------------------------
    # Detection helpers (read-only)
    # ------------------------------------------------------------------

    def _detect_environment(self) -> Literal["pterodactyl", "paymenter", "unknown"]:
        if (self.root_path / "artisan").exists():
            # Distinguish Pterodactyl vs Paymenter by composer.json name or
            # distinctive directories.
            if (self.root_path / "public" / "index.php").exists():
                # Could be either; check for Paymenter-specific artisan commands.
                composer = self.root_path / "composer.json"
                if composer.exists():
                    try:
                        data = json.loads(composer.read_text(encoding="utf-8"))
                        name = str(data.get("name", ""))
                        if "paymenter" in name.lower():
                            return "paymenter"
                    except (json.JSONDecodeError, OSError):
                        pass
                # Default: Pterodactyl-like Laravel app.
                return "pterodactyl"
            return "pterodactyl"
        return "unknown"

    def _inventory_files(self) -> list[ReferenceFile]:
        files: list[ReferenceFile] = []
        if not self.root_path.exists():
            return files
        for item in self.root_path.rglob("*"):
            if not item.is_file():
                continue
            # Skip vendor and node_modules (too large, not relevant).
            if any(part in ("vendor", "node_modules", ".git") for part in item.parts):
                continue
            rel = item.relative_to(self.root_path)
            name = item.name.lower()
            is_config = name in self._CONFIG_FILENAMES
            is_secret = name in self._SECRET_FILENAMES
            try:
                size = item.stat().st_size
            except OSError:
                size = 0
            files.append(
                ReferenceFile(
                    path=str(rel),
                    size_bytes=size,
                    is_config=is_config,
                    is_secret=is_secret,
                )
            )
        return sorted(files, key=lambda f: f.path)

    def _analyze_docker_compose(self) -> DockerComposeSummary | None:
        compose = self.root_path / "docker-compose.yml"
        if not compose.exists():
            compose = self.root_path / "docker-compose.yaml"
        if not compose.exists():
            return None
        try:
            text = compose.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
        summary = DockerComposeSummary()
        current_service: str | None = None
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            # Service detection: `  servicename:` at indent 2.
            m = _DOCKER_COMPOSE_SERVICE_RE.match(line)
            if m:
                current_service = m.group(1)
                summary.services.append(current_service)
                continue
            if current_service and "image:" in stripped:
                img = stripped.split("image:", 1)[1].strip().strip('"').strip("'")
                summary.images[current_service] = img
            if "volumes:" in stripped and current_service:
                # naive volume detection
                pass
        return summary

    def _collect_env_key_names(self) -> list[str]:
        """Collect .env key NAMES only, never values."""
        keys: list[str] = []
        for env_name in self._SECRET_FILENAMES:
            env_path = self.root_path / env_name
            if not env_path.exists():
                continue
            try:
                text = env_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                m = _ENV_KEY_RE.match(line)
                if m:
                    keys.append(m.group(1))
        # Never include secret values; register key names as non-secret metadata.
        for key in keys:
            GLOBAL_SECRET_REGISTRY.register(f"env-key-name:{key}")
        return sorted(set(keys))

    def _detect_web_server(self) -> str | None:
        nginx_conf = self.root_path / "nginx.conf"
        apache_conf = self.root_path / "apache2.conf"
        if nginx_conf.exists():
            return "nginx"
        if apache_conf.exists():
            return "apache"
        # Check docker compose for web server image.
        dc = self._analyze_docker_compose()
        if dc:
            for svc, img in dc.images.items():
                if "nginx" in img.lower():
                    return "nginx"
                if "apache" in img.lower() or "httpd" in img.lower():
                    return "apache"
        return None

    def _detect_database(self) -> dict[str, Any]:
        info: dict[str, Any] = {"detected": False}
        # Docker compose hints.
        dc = self._analyze_docker_compose()
        if dc:
            for svc, img in dc.images.items():
                if "mariadb" in img.lower() or "mysql" in img.lower():
                    info["detected"] = True
                    info["server"] = "mariadb" if "mariadb" in img.lower() else "mysql"
                    info["image"] = img
                    info["source"] = "docker-compose"
                    break
        # Local config hints.
        if (self.root_path / "config" / "database.php").exists():
            info["detected"] = True
            info["config_file"] = "config/database.php"
        return info

    def _detect_redis(self) -> dict[str, Any]:
        info: dict[str, Any] = {"detected": False}
        dc = self._analyze_docker_compose()
        if dc:
            for svc, img in dc.images.items():
                if "redis" in img.lower():
                    info["detected"] = True
                    info["image"] = img
                    info["source"] = "docker-compose"
                    break
        return info

    def _detect_queues(self) -> dict[str, Any]:
        info: dict[str, Any] = {"detected": False}
        # Queue worker hints.
        if (self.root_path / "app" / "Console" / "Commands").exists():
            info["detected"] = True
            info["source"] = "artisan-commands-directory"
        dc = self._analyze_docker_compose()
        if dc:
            for svc, img in dc.images.items():
                if "queue" in svc.lower() or "worker" in svc.lower():
                    info["detected"] = True
                    info["service"] = svc
        return info

    def _detect_scheduler(self) -> dict[str, Any]:
        info: dict[str, Any] = {"detected": False}
        # Laravel scheduler is typically defined in routes/console.php or
        # app/Console/Kernel.php.
        for kernel in ("app/Console/Kernel.php", "routes/console.php"):
            if (self.root_path / kernel).exists():
                info["detected"] = True
                info["kernel_file"] = kernel
                break
        return info

    def _detect_customizations(self) -> list[str]:
        customizations: list[str] = []
        # Common customization directories.
        for custom_dir in ("themes", "extensions", "resources/views", "config"):
            path = self.root_path / custom_dir
            if path.exists() and any(path.iterdir()):
                customizations.append(custom_dir)
        return customizations

    def _detect_scripts(self) -> list[str]:
        scripts: list[str] = []
        scripts_dir = self.root_path / "scripts"
        if scripts_dir.exists():
            for item in scripts_dir.iterdir():
                if item.is_file():
                    scripts.append(str(item.relative_to(self.root_path)))
        return sorted(scripts)


__all__ = [
    "ReferenceFile",
    "DockerComposeSummary",
    "ReferenceAnalysis",
    "ReferenceEnvironmentAnalyzer",
]
