"""Local command executor (for running directly on a supported Linux host)."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Sequence

from deployment.base import CommandExecutor, CommandResult, ensure_ok, format_command
from core.exceptions import ExecutionError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator


class LocalExecutor(CommandExecutor):
    """Executes commands locally without shell interpolation."""

    is_local: bool = True

    def __init__(
        self,
        *,
        sudo_password: str | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._sudo_password = sudo_password
        if sudo_password:
            GLOBAL_SECRET_REGISTRY.register(sudo_password)
        self._logger = logger or logging.getLogger("hosting_deployer")

    def run(
        self,
        args: Sequence[str],
        *,
        sudo: bool = False,
        read_only: bool = False,
        stdin_data: str | None = None,
        timeout: int = 120,
        check: bool = True,
    ) -> CommandResult:
        cmd = [str(a) for a in args]
        effective_stdin = stdin_data
        if sudo and hasattr(os, "geteuid") and os.geteuid() != 0:
            if self._sudo_password:
                cmd = ["sudo", "-S", "-p", "", *cmd]
                effective_stdin = f"{self._sudo_password}\n{stdin_data or ''}"
            else:
                cmd = ["sudo", "-n", *cmd]

        self._logger.debug("Local exec: %s", format_command(cmd))
        try:
            proc = subprocess.run(
                cmd,
                input=effective_stdin,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ExecutionError(
                f"Local command timed out after {timeout}s: {format_command(cmd)}",
                remediation="Verify the target service is responsive or increase timeout.",
            ) from exc
        except OSError as exc:
            raise ExecutionError(f"Failed to execute local command: {exc}") from exc

        result = CommandResult(
            command=list(args),
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
        if check:
            ensure_ok(result, f"Local command `{format_command(args)}`")
        return result

    def read_file(self, remote_path: str) -> str:
        InputValidator.validate_posix_path(remote_path)
        return Path(remote_path).read_text(encoding="utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        InputValidator.validate_posix_path(remote_path)
        target = Path(remote_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.tmp")
        temp.write_bytes(content)
        os.chmod(temp, mode)
        os.replace(temp, target)

    def file_exists(self, remote_path: str) -> bool:
        InputValidator.validate_posix_path(remote_path)
        return Path(remote_path).exists()

    def target_label(self) -> str:
        return "local"
