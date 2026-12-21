"""High-level remote deployment helper built on CommandExecutor."""

from __future__ import annotations

from deployment.base import CommandExecutor
from core.exceptions import ExecutionError


class RemoteTargetHelper:
    """Validates connectivity, privileges, and performs safe file operations."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def test_connectivity(self) -> str:
        """Run a lightweight echo probe and return target hostname."""
        result = self.executor.run(["uname", "-n"], read_only=True)
        return result.stdout.strip()

    def check_privileges(self) -> bool:
        """Return True if root or passwordless/configured sudo succeeds."""
        id_res = self.executor.run(["id", "-u"], read_only=True, check=False)
        if id_res.ok and id_res.stdout.strip() == "0":
            return True
        sudo_res = self.executor.run(["id", "-u"], sudo=True, read_only=True, check=False)
        return sudo_res.ok and sudo_res.stdout.strip() == "0"

    def ensure_directory(self, path: str, mode: str = "0755") -> None:
        """Create a directory safely on the target host."""
        res = self.executor.run(["mkdir", "-p", path], sudo=True, check=False)
        if not res.ok:
            raise ExecutionError(
                f"Failed to create directory {path}: {res.stderr}",
                exit_code=res.exit_code,
            )
        self.executor.run(["chmod", mode, path], sudo=True)
