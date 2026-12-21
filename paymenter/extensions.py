"""Paymenter extension archive installation, disabling, and safety checks."""

from __future__ import annotations

import re
import shlex
from datetime import datetime, timezone
from typing import Callable

from core.exceptions import SecurityError, ValidationError
from core.security import InputValidator
from deployment.base import CommandExecutor

_EXT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_CATEGORY_FOLDERS = {
    "server": "Servers",
    "servers": "Servers",
    "gateway": "Gateways",
    "gateways": "Gateways",
    "other": "Others",
    "others": "Others",
}
_CATEGORY_CLI_TYPES = {"Servers": "server", "Gateways": "gateway", "Others": "other"}


class PaymenterExtensionManager:
    """Manages Paymenter extensions extracted into `extensions/{Category}/{Name}/`."""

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
    def normalize_category(category: str) -> str:
        """Map user-friendly category names to official extension folders."""
        folder = _CATEGORY_FOLDERS.get(category.strip().lower())
        if folder is None:
            raise ValidationError(
                f"Unsupported Paymenter extension category: {category!r}",
                remediation="Use one of: server, gateway, other (or Servers/Gateways/Others).",
            )
        return folder

    @staticmethod
    def validate_name(name: str) -> str:
        """Validate the exact PSR-4 extension class/folder name (e.g. Pterodactyl)."""
        cleaned = name.strip()
        if not _EXT_NAME_RE.match(cleaned):
            raise ValidationError(
                f"Invalid Paymenter extension name: {name!r}",
                remediation="Use the exact extension folder/class name (letters, digits, underscore).",
            )
        return cleaned

    def _compose_path(self) -> str:
        return f"{self.install_dir.rstrip('/')}/docker-compose.yml"

    def _is_dry_run(self) -> bool:
        return "dry-run" in self.executor.target_label()

    def _run_artisan(self, args: list[str], *, timeout: int = 180) -> str:
        if self.docker:
            res = self.executor.run(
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
            return res.stdout
        q_dir = shlex.quote(self.install_dir.rstrip("/"))
        command = " ".join(shlex.quote(arg) for arg in args)
        res = self.executor.run(
            ["sh", "-c", f"cd {q_dir} && php artisan {command}"],
            sudo=True,
            timeout=timeout,
        )
        return res.stdout

    def validate_zip_entries(self, zip_path: str) -> list[str]:
        """List archive members and reject absolute paths or traversal entries."""
        safe_zip = InputValidator.validate_posix_path(zip_path)
        res = self.executor.run(["unzip", "-Z1", safe_zip], read_only=True, timeout=60)
        entries = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        if not entries:
            raise ValidationError(f"Extension archive is empty or unreadable: {zip_path}")
        for entry in entries:
            normalized = entry.replace("\\", "/")
            parts = normalized.split("/")
            if normalized.startswith("/") or ".." in parts:
                raise SecurityError(
                    f"Unsafe path in extension archive: {entry!r}",
                    remediation="Archive members must stay inside the extension directory (no absolute paths or '..').",
                )
        return entries

    def install_from_zip(
        self,
        zip_path: str,
        category: str,
        name: str,
        *,
        approve_callback: Callable[[str, str, str], bool] | None = None,
    ) -> str:
        """Back up any existing extension, validate, extract, and set ownership."""
        folder = self.normalize_category(category)
        safe_name = self.validate_name(name)
        safe_zip = InputValidator.validate_posix_path(zip_path)
        self.validate_zip_entries(safe_zip)

        if approve_callback is None or not approve_callback(folder, safe_name, safe_zip):
            raise SecurityError(
                f"Installation of Paymenter extension '{safe_name}' aborted: explicit user approval required.",
                remediation="Review the extension source and archive contents before approving.",
            )

        base = self.install_dir.rstrip("/")
        target_dir = f"{base}/extensions/{folder}/{safe_name}"
        if self.executor.file_exists(target_dir):
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_archive = f"/var/backups/paymenter-ext-{safe_name}-{stamp}.tar.gz"
            self.executor.run(["mkdir", "-p", "/var/backups"], sudo=True)
            self.executor.run(
                ["tar", "-czf", backup_archive, "-C", f"{base}/extensions", f"{folder}/{safe_name}"],
                sudo=True,
            )

        self.executor.run(["mkdir", "-p", target_dir], sudo=True)
        self.executor.run(
            ["unzip", "-o", "-q", safe_zip, "-d", target_dir],
            sudo=True,
            timeout=120,
        )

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
                    f"/app/extensions/{folder}/{safe_name}",
                ],
                sudo=True,
            )
        else:
            self.executor.run(
                ["chown", "-R", f"{self.web_user}:{self.web_user}", target_dir],
                sudo=True,
            )

        if not self._is_dry_run():
            self.executor.run(["test", "-d", target_dir], read_only=True)
        return target_dir

    def install_hook(self, category: str, name: str) -> str:
        """Run the verified `app:extension:install {type} {name}` installation hook."""
        folder = self.normalize_category(category)
        safe_name = self.validate_name(name)
        return self._run_artisan(
            ["app:extension:install", _CATEGORY_CLI_TYPES[folder], safe_name]
        )

    def disable(self, name: str) -> None:
        """Disable an extension via verified `app:extension:disable {name}`."""
        safe_name = self.validate_name(name)
        self._run_artisan(["app:extension:disable", safe_name])
