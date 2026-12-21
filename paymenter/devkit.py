"""Paymenter Extension & Automation Dev Kit (Generation 3, Phase 3i, §15).

Scaffolding generator for Paymenter extensions and themes following the
verified official structure, local dev environment helpers, lint/test/packaging
helpers, extension manifest validation, and a CLI/JSON scripting interface for
headless CI/cron. Optional Discord bot/webhook integration.

Classification: scaffolding and dev env helpers reuse officially documented
Paymenter commands (`app:extension:create`, `app:theme:create`, Docker Compose);
the Dev Kit orchestration itself is custom development.

Nothing here invents Paymenter APIs; all extension/theme structure follows the
official documentation.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import InputValidator

_EXTENSION_MANIFEST_FIELDS = {
    "name",
    "description",
    "version",
    "author",
}

_EXTENSION_TYPE_RE = re.compile(r"^(server|gateway|other)$")


class DevEnvProfile(StrEnum):
    docker = "docker"
    native = "native"


class ScaffoldType(StrEnum):
    extension = "extension"
    theme = "theme"


@dataclass
class ExtensionManifest:
    """Validated Paymenter extension manifest (extension.json equivalent)."""

    name: str
    description: str
    version: str
    author: str
    type: Literal["server", "gateway", "other"] = "other"
    url: str | None = None
    icon: str | None = None
    extension_id: str | None = None
    required_fields: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "author": self.author,
            "type": self.type,
        }
        if self.url:
            data["url"] = self.url
        if self.icon:
            data["icon"] = self.icon
        if self.extension_id:
            data["extensionId"] = self.extension_id
        return data


@dataclass
class ScaffoldResult:
    """Result of scaffolding an extension or theme."""

    kind: ScaffoldType
    name: str
    path: Path
    files_created: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)


class DevKit:
    """Extension & Automation Dev Kit for Paymenter.

    Provides scaffolding, local dev environment helpers, manifest validation
    and a headless CLI/JSON interface.
    """

    def __init__(
        self,
        *,
        project_root: Path | None = None,
        docker_compose_file: str | None = None,
    ) -> None:
        self.project_root = project_root or Path.cwd()
        self.docker_compose_file = docker_compose_file

    # ------------------------------------------------------------------
    # Scaffolding
    # ------------------------------------------------------------------

    def scaffold(
        self,
        kind: ScaffoldType,
        name: str,
        *,
        author: str = "Deployer",
        output_dir: Path | None = None,
    ) -> ScaffoldResult:
        """Scaffold a Paymenter extension or theme following the official structure.

        For extensions this mirrors `php artisan app:extension:create`;
        for themes it mirrors `php artisan app:theme:create`.
        """
        target = output_dir or self.project_root
        target = Path(InputValidator.validate_posix_path(str(target)))

        if kind == ScaffoldType.extension:
            return self._scaffold_extension(target, name, author)
        return self._scaffold_theme(target, name, author)

    def _scaffold_extension(
        self, target: Path, name: str, author: str
    ) -> ScaffoldResult:
        cleaned = name.strip()
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]{0,63}$", cleaned):
            raise ValidationError(
                f"Invalid extension name: {name!r}",
                remediation="Use letters, digits and underscore, starting with a letter.",
            )

        ext_dir = target / "extensions" / "Others" / cleaned
        ext_dir.mkdir(parents=True, exist_ok=True)

        files: list[str] = []

        # Extension main class
        main_php = f"""<?php

namespace Paymenter\\Extensions\\Others\\{cleaned};

use App\\Attributes\\ExtensionMeta;
use App\\Classes\\Extension\\Extension;

#[ExtensionMeta(
    name: '{cleaned}',
    description: 'A {cleaned} extension',
    version: '1.0.0',
    author: '{author}',
)]
class {cleaned} extends Extension
{{
    public function boot()
    {{
        // Register routes, views, middleware, policies, permissions, navigation
    }}
}}
"""
        (ext_dir / f"{cleaned}.php").write_text(main_php, encoding="utf-8")
        files.append(str((ext_dir / f"{cleaned}.php").relative_to(target)))

        # Extension manifest (JSON)
        manifest = ExtensionManifest(
            name=cleaned,
            description=f"A {cleaned} extension",
            version="1.0.0",
            author=author,
            type="other",
        )
        manifest_path = ext_dir / "extension.json"
        manifest_path.write_text(
            json.dumps(manifest.to_dict(), indent=2), encoding="utf-8"
        )
        files.append(str(manifest_path.relative_to(target)))

        # composer.json stub
        composer = {
            "name": f"vendor/{cleaned}",
            "description": f"A {cleaned} Paymenter extension",
            "type": "library",
            "authors": [{"name": author}],
            "require": {},
            "autoload": {"psr-4": {f"Paymenter\\\\Extensions\\\\Others\\\\{cleaned}\\\\": "."}},
        }
        composer_path = ext_dir / "composer.json"
        composer_path.write_text(json.dumps(composer, indent=2), encoding="utf-8")
        files.append(str(composer_path.relative_to(target)))

        return ScaffoldResult(
            kind=ScaffoldType.extension,
            name=cleaned,
            path=ext_dir,
            files_created=files,
            next_steps=[
                f"Review {manifest_path} and adjust metadata.",
                f"Implement hooks in {ext_dir / f'{cleaned}.php'} (boot, installed, uninstalled).",
                "Install via the Paymenter admin panel (Extensions → Upload Extension) or php artisan app:extension:install.",
            ],
        )

    def _scaffold_theme(
        self, target: Path, name: str, author: str
    ) -> ScaffoldResult:
        slug = re.sub(r"\s+", "-", name.strip().lower())
        if not re.match(r"^[a-z0-9][a-z0-9-]{0,63}$", slug):
            raise ValidationError(
                f"Invalid theme name: {name!r}",
                remediation="Use letters, digits and hyphens, starting with a letter.",
            )

        theme_dir = target / "themes" / slug
        theme_dir.mkdir(parents=True, exist_ok=True)

        files: list[str] = []

        # theme.php
        theme_php = f"""<?php

return [
    'name' => '{name}',
    'author' => '{author}',
    'url' => null,
    'config' => [
        [
            'name' => 'primary_color',
            'label' => 'Primary Color',
            'type' => 'color',
            'default' => '#3b82f6',
            'description' => 'Primary brand color.',
            'required' => true,
        ],
    ],
];
"""
        (theme_dir / "theme.php").write_text(theme_php, encoding="utf-8")
        files.append(str((theme_dir / "theme.php").relative_to(target)))

        # views directory
        views_dir = theme_dir / "views"
        views_dir.mkdir(exist_ok=True)
        files.append(str((views_dir).relative_to(target)))

        # resources
        resources_dir = theme_dir / "resources" / "css"
        resources_dir.mkdir(parents=True, exist_ok=True)
        (resources_dir / "app.css").write_text("/* Custom theme styles */\n", encoding="utf-8")
        files.append(str((resources_dir / "app.css").relative_to(target)))

        # vite.config.js
        vite = f"""import {{ defineConfig }} from 'vite';

export default defineConfig({{
    build: {{
        outDir: 'dist',
        rollupOptions: {{
            input: {{
                app: '{target / theme_dir / "resources" / "css" / "app.css"}',
            }},
        }},
    }},
}});
"""
        (theme_dir / "vite.config.js").write_text(vite, encoding="utf-8")
        files.append(str((theme_dir / "vite.config.js").relative_to(target)))

        return ScaffoldResult(
            kind=ScaffoldType.theme,
            name=slug,
            path=theme_dir,
            files_created=files,
            next_steps=[
                f"Edit {theme_dir / 'theme.php'} to customize colors and branding.",
                f"Run `npm install && npm run build {slug}` to compile assets.",
                "Activate via `php artisan app:settings:change theme <slug>`.",
            ],
        )

    # ------------------------------------------------------------------
    # Manifest validation
    # ------------------------------------------------------------------

    def validate_manifest(self, manifest: dict[str, Any]) -> list[str]:
        """Validate an extension manifest dict. Returns list of issues (empty = valid)."""
        issues: list[str] = []
        for field_name in _EXTENSION_MANIFEST_FIELDS:
            if field_name not in manifest:
                issues.append(f"Missing required field: {field_name}")
        if "version" in manifest:
            if not re.match(r"^\d+\.\d+\.\d+", str(manifest["version"])):
                issues.append("Invalid version format; use semver (e.g. 1.0.0)")
        if "type" in manifest and manifest["type"] not in ("server", "gateway", "other"):
            issues.append(f"Invalid extension type: {manifest['type']}")
        if "extensionId" in manifest:
            ext_id = str(manifest["extensionId"])
            if not re.match(r"^[A-Za-z0-9_-]{1,64}$", ext_id):
                issues.append("Invalid extensionId format")
        return issues

    def load_manifest(self, path: Path) -> dict[str, Any]:
        """Load and validate a manifest JSON file."""
        path = Path(path)
        if not path.exists():
            raise ValidationError(f"Manifest file not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValidationError("Manifest must be a JSON object.")
        issues = self.validate_manifest(data)
        if issues:
            raise ValidationError(
                f"Manifest validation failed: {'; '.join(issues)}",
                remediation="Fix the manifest fields listed above.",
            )
        return data

    # ------------------------------------------------------------------
    # Local dev environment helpers
    # ------------------------------------------------------------------

    def dev_env_status(self) -> dict[str, Any]:
        """Return the status of the local dev environment (Docker or native)."""
        status: dict[str, Any] = {
            "profile": DevEnvProfile.docker if self.docker_compose_file else DevEnvProfile.native,
            "docker_available": False,
            "compose_available": False,
            "node_available": False,
            "composer_available": False,
        }
        try:
            subprocess.run(["docker", "--version"], capture_output=True, timeout=5)
            status["docker_available"] = True
        except Exception:
            pass
        try:
            subprocess.run(
                ["docker", "compose", "version"], capture_output=True, timeout=5
            )
            status["compose_available"] = True
        except Exception:
            pass
        try:
            subprocess.run(["node", "--version"], capture_output=True, timeout=5)
            status["node_available"] = True
        except Exception:
            pass
        try:
            subprocess.run(["composer", "--version"], capture_output=True, timeout=5)
            status["composer_available"] = True
        except Exception:
            pass
        return status

    def dev_env_up(self, *, detach: bool = True) -> dict[str, Any]:
        """Bring up the local dev environment via Docker Compose (if configured)."""
        if not self.docker_compose_file:
            raise ValidationError(
                "No Docker Compose file configured for dev environment.",
                remediation="Set docker_compose_file when creating the DevKit.",
            )
        compose_file = Path(self.docker_compose_file)
        if not compose_file.exists():
            raise ValidationError(
                f"Docker Compose file not found: {compose_file}",
            )
        cmd = ["docker", "compose", "-f", str(compose_file), "up"]
        if detach:
            cmd.append("-d")
        completed = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return {
            "command": " ".join(cmd),
            "returncode": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }

    # ------------------------------------------------------------------
    # Lint / test / packaging helpers
    # ------------------------------------------------------------------

    def lint_extension(self, path: Path) -> dict[str, Any]:
        """Run basic lint checks on an extension directory (PHP syntax + manifest)."""
        path = Path(path)
        issues: list[str] = []
        files_checked = 0
        for php_file in path.rglob("*.php"):
            files_checked += 1
            try:
                completed = subprocess.run(
                    ["php", "-l", str(php_file)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if completed.returncode != 0:
                    issues.append(f"{php_file}: {completed.stdout.strip()}")
            except FileNotFoundError:
                issues.append("php binary not found; skipping syntax lint")
                break
        manifest_path = path / "extension.json"
        if manifest_path.exists():
            try:
                self.load_manifest(manifest_path)
            except ValidationError as exc:
                issues.append(f"extension.json: {exc.message}")
        else:
            issues.append("Missing extension.json manifest")
        return {
            "path": str(path),
            "files_checked": files_checked,
            "issues": issues,
            "passed": len(issues) == 0,
        }

    def package_extension(self, path: Path, output: Path | None = None) -> Path:
        """Package an extension directory into a ZIP for Paymenter marketplace upload."""
        import zipfile

        path = Path(path)
        if not path.exists():
            raise ValidationError(f"Extension path not found: {path}")
        output = output or (path.parent / f"{path.name}.zip")
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
            for file in path.rglob("*"):
                if file.is_file():
                    zf.write(file, file.relative_to(path))
        return output

    # ------------------------------------------------------------------
    # Headless CLI / JSON interface
    # ------------------------------------------------------------------

    def cli_json(self, command: str, *args: str) -> dict[str, Any]:
        """Execute a DevKit command headless and return JSON output.

        Suitable for CI/cron invocation. All output is JSON; secrets are never
        included.
        """
        result: dict[str, Any] = {
            "command": command,
            "args": list(args),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "ok": False,
            "data": None,
            "error": None,
        }
        try:
            if command == "scaffold":
                kind = ScaffoldType(args[0])
                name = args[1]
                author = args[2] if len(args) > 2 else "Deployer"
                scaffold_result = self.scaffold(kind, name, author=author)
                result["ok"] = True
                result["data"] = {
                    "kind": scaffold_result.kind,
                    "name": scaffold_result.name,
                    "path": str(scaffold_result.path),
                    "files_created": scaffold_result.files_created,
                    "next_steps": scaffold_result.next_steps,
                }
            elif command == "validate-manifest":
                manifest = self.load_manifest(Path(args[0]))
                result["ok"] = True
                result["data"] = {"manifest": manifest}
            elif command == "dev-env-status":
                result["ok"] = True
                result["data"] = self.dev_env_status()
            elif command == "lint-extension":
                result["ok"] = True
                result["data"] = self.lint_extension(Path(args[0]))
            elif command == "list-commands":
                result["ok"] = True
                result["data"] = {
                    "commands": [
                        "scaffold <extension|theme> <name> [author]",
                        "validate-manifest <path>",
                        "dev-env-status",
                        "lint-extension <path>",
                        "package-extension <path> [output]",
                    ]
                }
            else:
                result["error"] = f"Unknown command: {command}"
        except Exception as exc:  # pragma: no cover - defensive boundary
            result["error"] = str(exc)
        return result

    def cli_json_string(self, command: str, *args: str) -> str:
        """Convenience: cli_json as a JSON string."""
        return json.dumps(self.cli_json(command, *args), indent=2)


__all__ = [
    "DevEnvProfile",
    "ScaffoldType",
    "ExtensionManifest",
    "ScaffoldResult",
    "DevKit",
]
