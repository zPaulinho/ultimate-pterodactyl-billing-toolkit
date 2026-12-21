"""Base CommandExecutor protocol and DryRunExecutor wrapper."""

from __future__ import annotations

import logging
import shlex
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Sequence

from core.exceptions import ExecutionError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator


@dataclass(frozen=True)
class CommandResult:
    """Result of executing a command locally or over SSH."""

    command: list[str]
    exit_code: int
    stdout: str
    stderr: str
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


class CommandExecutor(ABC):
    """Abstract execution target (local Linux or remote Linux via SSH)."""

    is_local: bool = False

    @abstractmethod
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
        """Execute a command safely using an argument list."""

    @abstractmethod
    def read_file(self, remote_path: str) -> str:
        """Read UTF-8 file contents from the target machine."""

    @abstractmethod
    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        """Write bytes to a file on the target machine with explicit permissions."""

    @abstractmethod
    def file_exists(self, remote_path: str) -> bool:
        """Return True if a file or directory exists on the target machine."""

    @abstractmethod
    def target_label(self) -> str:
        """Return human-readable target identifier for logs/UI."""


def format_command(args: Sequence[str]) -> str:
    """Quote an argument sequence into a POSIX-safe command string."""
    return " ".join(shlex.quote(str(arg)) for arg in args)


class DryRunExecutor(CommandExecutor):
    """Wraps a real CommandExecutor, running read-only probes and simulating writes."""

    def __init__(self, inner: CommandExecutor, logger: logging.Logger | None = None) -> None:
        self._inner = inner
        self._logger = logger or logging.getLogger("hosting_deployer")
        self.is_local = inner.is_local
        self.planned_operations: list[str] = []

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
        if read_only:
            return self._inner.run(
                args,
                sudo=sudo,
                read_only=True,
                stdin_data=stdin_data,
                timeout=timeout,
                check=check,
            )

        rendered = GLOBAL_SECRET_REGISTRY.redact(format_command(args))
        prefix = "sudo " if sudo else ""
        op = f"[DRY-RUN] EXEC {prefix}{rendered}"
        self.planned_operations.append(op)
        self._logger.info(op)
        return CommandResult(
            command=list(args),
            exit_code=0,
            stdout="",
            stderr="",
            dry_run=True,
        )

    def read_file(self, remote_path: str) -> str:
        InputValidator.validate_posix_path(remote_path)
        return self._inner.read_file(remote_path)

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        InputValidator.validate_posix_path(remote_path)
        op = f"[DRY-RUN] WRITE {remote_path} ({len(content)} bytes, mode={oct(mode)})"
        self.planned_operations.append(op)
        self._logger.info(op)

    def file_exists(self, remote_path: str) -> bool:
        InputValidator.validate_posix_path(remote_path)
        return self._inner.file_exists(remote_path)

    def target_label(self) -> str:
        return f"{self._inner.target_label()} (dry-run)"


def ensure_ok(result: CommandResult, context: str) -> CommandResult:
    """Raise ExecutionError with redacted stderr if command failed."""
    if not result.ok:
        redacted_stderr = GLOBAL_SECRET_REGISTRY.redact(result.stderr.strip())
        raise ExecutionError(
            f"{context} failed with exit code {result.exit_code}: {redacted_stderr or 'no stderr'}",
            exit_code=result.exit_code,
            stderr=redacted_stderr,
        )
    return result
