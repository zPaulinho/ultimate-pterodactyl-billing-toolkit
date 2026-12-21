"""Paymenter theme scaffolding, asset builds, and default-theme recovery."""

from __future__ import annotations

import re
import shlex
from typing import Any

from core.exceptions import CompatibilityError, ValidationError
from core.security import InputValidator
from deployment.base import CommandExecutor

_THEME_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_NODE_MAJOR_RE = re.compile(r"v?(\d+)\.\d+")


class PaymenterThemeManager:
    """Wraps verified Paymenter theme Artisan and npm build commands."""

    def __init__(
        self,
        executor: CommandExecutor,
        install_dir: str,
        *,
        web_user: str = "www-data",
        docker: bool = False,
    ) -> None:
        self.executor = executor
        self.install_dir = InputValidator.validate_posix_path(install_dir)
        self.web_user = InputValidator.validate_username(web_user)
        self.docker = docker

    @staticmethod
    def normalize_theme_name(name: str) -> str:
        """Lowercase/kebab-case a theme name as `app:theme:create` does."""
        slug = re.sub(r"\s+", "-", name.strip().lower())
        if not _THEME_NAME_RE.match(slug):
            raise ValidationError(
                f"Invalid Paymenter theme name: {name!r}",
                remediation="Use letters, digits, spaces, or hyphens (max 64 chars).",
            )
        return slug

    @staticmethod
    def validate_author(author: str) -> str:
        """Validate author text (passed as a quoted argument, never interpolated)."""
        cleaned = author.strip()
        if not cleaned or len(cleaned) > 120 or any(ord(ch) < 32 for ch in cleaned):
            raise ValidationError("Theme author must be 1-120 printable characters.")
        return cleaned

    def list_themes(self) -> list[str]:
        """List theme directories under `<install_dir>/themes`."""
        q_dir = shlex.quote(self.install_dir.rstrip("/"))
        res = self.executor.run(
            ["sh", "-c", f"ls -1 {q_dir}/themes 2>/dev/null || true"],
            read_only=True,
            check=False,
        )
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]

    def _compose_path(self) -> str:
        return f"{self.install_dir.rstrip('/')}/docker-compose.yml"

    def _run_artisan(self, args: list[str], *, timeout: int = 180) -> None:
        if self.docker:
            self.executor.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    self._compose_path(),
                    "exec",
                    "-T",
                    "paymenter",
                    "php",
                    "artisan",
                    *args,
                ],
                sudo=True,
                timeout=timeout,
            )
            return
        q_dir = shlex.quote(self.install_dir.rstrip("/"))
        command = " ".join(shlex.quote(arg) for arg in args)
        self.executor.run(["sh", "-c", f"cd {q_dir} && php artisan {command}"], sudo=True, timeout=timeout)

    def _chown_theme(self, theme: str) -> None:
        if self.docker:
            self.executor.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    self._compose_path(),
                    "exec",
                    "-T",
                    "paymenter",
                    "chown",
                    "-R",
                    "nginx:nginx",
                    f"/app/themes/{theme}",
                ],
                sudo=True,
            )
        else:
            self.executor.run(
                [
                    "chown",
                    "-R",
                    f"{self.web_user}:{self.web_user}",
                    f"{self.install_dir.rstrip('/')}/themes/{theme}",
                ],
                sudo=True,
            )

    def ensure_node_22(self) -> None:
        """Require Node.js v22+ before native theme/extension asset builds."""
        res = self.executor.run(["node", "--version"], read_only=True, check=False)
        match = _NODE_MAJOR_RE.search(res.stdout.strip()) if res.ok else None
        if match is None:
            raise CompatibilityError(
                "Node.js v22+ is required to build Paymenter themes/extensions natively.",
                remediation="Install Node.js 22+ or use a Docker deployment with the asset-builder profile.",
            )
        major = int(match.group(1))
        if major < 22:
            raise CompatibilityError(
                f"Node.js v{major} detected; Paymenter asset builds require Node.js v22+.",
                remediation="Upgrade Node.js to v22 or newer.",
            )

    def create_theme(self, name: str, author: str) -> str:
        """Scaffold a theme with verified `app:theme:create {name} {author}`."""
        theme = self.normalize_theme_name(name)
        safe_author = self.validate_author(author)
        self._run_artisan(["app:theme:create", "--", theme, safe_author])
        self._chown_theme(theme)
        return theme

    def build_theme(self, name: str, *, timeout: int = 600) -> None:
        """Compile theme frontend assets (`npm install && npm run build <theme>`)."""
        theme = self.normalize_theme_name(name)
        if self.docker:
            compose = self._compose_path()
            self.executor.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    compose,
                    "--profile",
                    "build",
                    "run",
                    "--rm",
                    "asset-builder",
                    "npm",
                    "install",
                ],
                sudo=True,
                timeout=timeout,
            )
            self.executor.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    compose,
                    "--profile",
                    "build",
                    "run",
                    "--rm",
                    "asset-builder",
                    "npm",
                    "run",
                    "build",
                    theme,
                ],
                sudo=True,
                timeout=timeout,
            )
            self._chown_theme(theme)
            return

        self.ensure_node_22()
        q_dir = shlex.quote(self.install_dir.rstrip("/"))
        script = f"cd {q_dir} && npm install && npm run build {shlex.quote(theme)}"
        self.executor.run(["sh", "-c", script], sudo=True, timeout=timeout)
        self._chown_theme(theme)

    def restore_default_theme(self) -> None:
        """Recover from broken themes via `app:settings:change theme default`."""
        self._run_artisan(["app:settings:change", "theme", "default"])
