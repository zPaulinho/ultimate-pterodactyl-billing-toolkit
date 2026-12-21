"""SSH remote executor supporting Paramiko and OpenSSH fallback."""

from __future__ import annotations

import base64
import logging
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Sequence

from core.configuration_manager import TargetConnectionConfig
from core.exceptions import HostKeyVerificationError, SSHConnectionError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator, KnownHostsManager
from deployment.base import CommandExecutor, CommandResult, ensure_ok, format_command

try:
    import paramiko  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - tested via fallback and mock
    paramiko = None


class SSHExecutor(CommandExecutor):
    """Remote Linux executor over SSH with strict host-key verification."""

    is_local: bool = False

    def __init__(
        self,
        config: TargetConnectionConfig,
        *,
        known_hosts_manager: KnownHostsManager | None = None,
        approve_host_key: Callable[[str, int, str, str], bool] | None = None,
        logger: logging.Logger | None = None,
        prefer_openssh: bool = False,
    ) -> None:
        config.register_secrets()
        self.config = config
        self.known_hosts = known_hosts_manager or KnownHostsManager()
        self.approve_host_key = approve_host_key
        self._logger = logger or logging.getLogger("hosting_deployer")
        self._prefer_openssh = prefer_openssh
        self._client: Any = None

    def connect(self) -> None:
        """Establish and verify the SSH connection."""
        if paramiko is not None and not self._prefer_openssh:
            self._connect_paramiko()
            return
        self._verify_host_via_openssh()

    def close(self) -> None:
        """Close active SSH transport if open."""
        if self._client is not None:
            self._client.close()
            self._client = None

    def _connect_paramiko(self) -> None:
        if self._client is not None:
            return
        assert paramiko is not None

        manager = self.known_hosts
        approve_cb = self.approve_host_key
        target_host = self.config.host
        target_port = self.config.port

        class _StrictPolicy(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, client: Any, hostname: str, key: Any) -> None:
                key_b64 = base64.b64encode(key.asbytes()).decode("ascii")
                manager.verify_or_trust(
                    target_host,
                    target_port,
                    key.get_name(),
                    key_b64,
                    approve_callback=approve_cb,
                )

        client = paramiko.SSHClient()
        if self.known_hosts.path.exists():
            client.load_host_keys(str(self.known_hosts.path))
        client.set_missing_host_key_policy(_StrictPolicy())

        connect_kwargs: dict[str, Any] = {
            "hostname": self.config.host,
            "port": self.config.port,
            "username": self.config.username,
            "timeout": 15,
            "allow_agent": self.config.auth_method == "agent",
            "look_for_keys": self.config.auth_method in ("agent", "key"),
        }
        if self.config.key_path:
            connect_kwargs["key_filename"] = self.config.key_path
        if self.config.key_passphrase is not None:
            connect_kwargs["passphrase"] = self.config.key_passphrase.get_secret_value()
        if self.config.password is not None:
            connect_kwargs["password"] = self.config.password.get_secret_value()

        try:
            client.connect(**connect_kwargs)
        except HostKeyVerificationError:
            raise
        except Exception as exc:
            raise SSHConnectionError(
                f"Failed to connect via SSH to {self.config.username}@{self.config.host}:{self.config.port}: {exc}",
                remediation="Verify host reachability, SSH port, username, and key/password credentials.",
            ) from exc

        self._client = client

    def _verify_host_via_openssh(self) -> None:
        if shutil.which("ssh") is None:
            raise SSHConnectionError(
                "Neither Paramiko nor system `ssh` client is available.",
                remediation="Install Paramiko (`pip install paramiko`) or OpenSSH client.",
            )
        existing = self.known_hosts.lookup(self.config.host, self.config.port)
        if existing:
            return
        if shutil.which("ssh-keyscan") is None:
            raise HostKeyVerificationError(
                f"Host {self.config.host}:{self.config.port} is not in {self.known_hosts.path} "
                "and `ssh-keyscan` is unavailable to inspect its fingerprint.",
                remediation=f"Add the verified host key to {self.known_hosts.path} or install paramiko.",
            )
        scan = subprocess.run(
            ["ssh-keyscan", "-p", str(self.config.port), "-T", "10", self.config.host],
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )
        if scan.returncode != 0 or not scan.stdout.strip():
            raise SSHConnectionError(
                f"Unable to retrieve SSH host key from {self.config.host}:{self.config.port}.",
                stderr=scan.stderr,
            )
        for line in scan.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 3 and not line.startswith("#"):
                self.known_hosts.verify_or_trust(
                    self.config.host,
                    self.config.port,
                    parts[1],
                    parts[2],
                    approve_callback=self.approve_host_key,
                )
                return
        raise HostKeyVerificationError(
            f"No valid SSH host key returned by {self.config.host}:{self.config.port}."
        )

    def _build_remote_command(self, args: Sequence[str], sudo: bool) -> tuple[str, str | None]:
        quoted = format_command(args)
        if not sudo or self.config.username == "root":
            return quoted, None
        sudo_pw = (
            self.config.sudo_password.get_secret_value()
            if self.config.sudo_password is not None
            else (self.config.password.get_secret_value() if self.config.password else None)
        )
        if sudo_pw:
            return f"sudo -S -p '' {quoted}", f"{sudo_pw}\n"
        return f"sudo -n {quoted}", None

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
        self.connect()
        remote_cmd, sudo_prefix = self._build_remote_command(args, sudo)
        combined_stdin = f"{sudo_prefix or ''}{stdin_data or ''}" or None

        self._logger.debug("SSH exec (%s): %s", self.target_label(), format_command(args))

        if self._client is not None:
            result = self._run_paramiko(args, remote_cmd, combined_stdin, timeout)
        else:
            result = self._run_openssh(args, remote_cmd, combined_stdin, timeout)

        if check:
            ensure_ok(result, f"Remote command `{format_command(args)}`")
        return result

    def _run_paramiko(
        self,
        args: Sequence[str],
        remote_cmd: str,
        stdin_data: str | None,
        timeout: int,
    ) -> CommandResult:
        stdin, stdout, stderr = self._client.exec_command(remote_cmd, timeout=timeout)
        if stdin_data is not None:
            stdin.write(stdin_data)
            stdin.flush()
        stdin.channel.shutdown_write()
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        exit_code = stdout.channel.recv_exit_status()
        return CommandResult(command=list(args), exit_code=exit_code, stdout=out, stderr=err)

    def _openssh_base_args(self) -> list[str]:
        base = [
            "ssh",
            "-p",
            str(self.config.port),
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={self.known_hosts.path}",
            "-o",
            "ConnectTimeout=15",
        ]
        if self.config.auth_method in ("key", "agent"):
            base.extend(["-o", "BatchMode=yes"])
        if self.config.key_path:
            base.extend(["-i", self.config.key_path])
        base.append(f"{self.config.username}@{self.config.host}")
        return base

    def _run_openssh(
        self,
        args: Sequence[str],
        remote_cmd: str,
        stdin_data: str | None,
        timeout: int,
    ) -> CommandResult:
        cmd = [*self._openssh_base_args(), remote_cmd]
        proc = subprocess.run(
            cmd,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        return CommandResult(
            command=list(args),
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )

    def read_file(self, remote_path: str) -> str:
        InputValidator.validate_posix_path(remote_path)
        self.connect()
        if self._client is not None:
            with self._client.open_sftp() as sftp:
                with sftp.open(remote_path, "r") as handle:
                    return handle.read().decode("utf-8")
        res = self.run(["cat", remote_path], read_only=True)
        return res.stdout

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        InputValidator.validate_posix_path(remote_path)
        self.connect()
        if self._client is not None:
            with self._client.open_sftp() as sftp:
                tmp_path = f"{remote_path}.tmp"
                with sftp.open(tmp_path, "wb") as handle:
                    handle.write(content)
                sftp.chmod(tmp_path, mode)
                sftp.posix_rename(tmp_path, remote_path)
            return

        # Atomic base64 transfer over SSH stdin without exposing bytes in command args
        encoded = base64.b64encode(content).decode("ascii")
        oct_mode = format(mode, "03o")
        script = (
            f"set -e; tmp={shlex.quote(remote_path + '.tmp')}; "
            f"base64 -d > \"$tmp\"; chmod {oct_mode} \"$tmp\"; "
            f"mv \"$tmp\" {shlex.quote(remote_path)}"
        )
        self.run(["sh", "-c", script], stdin_data=encoded, sudo=self.config.use_sudo)

    def file_exists(self, remote_path: str) -> bool:
        InputValidator.validate_posix_path(remote_path)
        res = self.run(["test", "-e", remote_path], read_only=True, check=False)
        return res.ok

    def target_label(self) -> str:
        return f"{self.config.username}@{self.config.host}:{self.config.port}"
