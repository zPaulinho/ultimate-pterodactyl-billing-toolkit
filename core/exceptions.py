"""Typed exception hierarchy for HostingDeployer."""

from __future__ import annotations


class HostingDeployerError(Exception):
    """Base exception carrying structured context and remediation guidance."""

    def __init__(
        self,
        message: str,
        *,
        remediation: str | None = None,
        cause: Exception | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.remediation = remediation
        self.cause = cause

    def format_for_user(self) -> str:
        """Render a clear user-facing error message with optional remediation."""
        if self.remediation:
            return f"{self.message}\nRemediation: {self.remediation}"
        return self.message


class SecurityError(HostingDeployerError):
    """Raised on security policy violations or unsafe inputs."""


class HostKeyVerificationError(SecurityError):
    """Raised when an SSH host key is mismatched or rejected."""


class ValidationError(HostingDeployerError):
    """Raised when user input or configuration fails validation."""


class ConfigurationError(HostingDeployerError):
    """Raised when configuration files are missing or malformed."""


class ExecutionError(HostingDeployerError):
    """Raised when a local or remote command fails unexpectedly."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int | None = None,
        stderr: str = "",
        remediation: str | None = None,
    ) -> None:
        super().__init__(message, remediation=remediation)
        self.exit_code = exit_code
        self.stderr = stderr


class SSHConnectionError(ExecutionError):
    """Raised when SSH transport or authentication fails."""


class CompatibilityError(HostingDeployerError):
    """Raised when target host fails mandatory compatibility checks."""


class BackupError(HostingDeployerError):
    """Raised when creating, verifying, or restoring a backup fails."""
