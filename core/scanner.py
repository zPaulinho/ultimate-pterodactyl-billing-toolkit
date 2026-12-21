"""Read-only target system scanner and output parsers."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from deployment.base import CommandExecutor
from platforms.base import normalize_architecture
from platforms.linux.detector import parse_os_release

logger = logging.getLogger(__name__)

_SECTION_RE = re.compile(r"^===\s*([A-Z0-9_]+)\s*===$")
_SEMVER_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")


class SystemScanReport(BaseModel):
    """Comprehensive read-only inventory of a target Linux server."""

    target_label: str
    os_id: str = "unknown"
    os_name: str = "Unknown"
    os_version: str = ""
    os_pretty: str = "Unknown"
    kernel_version: str = ""
    architecture: str = "unknown"
    cpu_model: str = "Unknown"
    cpu_cores: int = 0
    ram_total_mb: int = 0
    ram_available_mb: int = 0
    storage_total_gb: float = 0.0
    storage_available_gb: float = 0.0
    root_filesystem: str = "unknown"
    network_interfaces: dict[str, list[str]] = Field(default_factory=dict)
    dns_servers: list[str] = Field(default_factory=list)
    virtualization: str = "unknown"
    swap_accounting_enabled: bool | None = None
    docker_version: str | None = None
    docker_compose_version: str | None = None
    mariadb_version: str | None = None
    mysql_version: str | None = None
    redis_version: str | None = None
    nginx_version: str | None = None
    php_version: str | None = None
    php_extensions: list[str] = Field(default_factory=list)
    existing_pterodactyl_panel: bool = False
    existing_wings: bool = False
    existing_paymenter: bool = False
    running_services: list[str] = Field(default_factory=list)
    listening_ports: list[int] = Field(default_factory=list)
    has_ssh_service: bool = False
    has_admin_privileges: bool = False


# Strictly read-only POSIX inspection script; performs zero mutations.
_READONLY_PROBE_SCRIPT = r"""
echo "===OS_RELEASE==="
cat /etc/os-release 2>/dev/null || true
echo "===KERNEL_ARCH==="
uname -r
uname -m
echo "===CPU==="
grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- || echo "Unknown"
nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo "0"
echo "===MEMINFO==="
cat /proc/meminfo 2>/dev/null || true
echo "===DISK==="
df -B1 -T / 2>/dev/null | tail -n1 || true
echo "===NET_IFACES==="
ip -o addr show 2>/dev/null | awk '{print $2, $4}' || true
echo "===DNS==="
grep '^nameserver' /etc/resolv.conf 2>/dev/null || true
echo "===VIRT==="
systemd-detect-virt 2>/dev/null || echo "unknown"
echo "===CMDLINE==="
cat /proc/cmdline 2>/dev/null || true
echo "===VERSIONS==="
docker --version 2>/dev/null || echo "DOCKER:NONE"
docker compose version 2>/dev/null || echo "COMPOSE:NONE"
mariadb --version 2>/dev/null || echo "MARIADB:NONE"
mysql --version 2>/dev/null || echo "MYSQL:NONE"
redis-server --version 2>/dev/null || echo "REDIS:NONE"
nginx -v 2>&1 || echo "NGINX:NONE"
php -v 2>/dev/null | head -n1 || echo "PHP:NONE"
echo "===PHP_MODS==="
php -m 2>/dev/null || true
echo "===EXISTING==="
test -f /var/www/pterodactyl/artisan && echo "PTERO_PANEL=1" || echo "PTERO_PANEL=0"
test -f /usr/local/bin/wings && echo "WINGS=1" || echo "WINGS=0"
test -f /var/www/paymenter/artisan && echo "PAYMENTER=1" || echo "PAYMENTER=0"
echo "===SERVICES==="
systemctl list-units --type=service --state=running --no-pager --no-legend 2>/dev/null | awk '{print $1}' | head -n 60 || true
echo "===PORTS==="
ss -tulnH 2>/dev/null | awk '{print $5}' || netstat -tuln 2>/dev/null | awk 'NR>2 {print $4}' || true
echo "===PRIVS==="
id -u
"""


def _split_sections(raw_output: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = "ROOT"
    sections[current] = []
    for line in raw_output.splitlines():
        match = _SECTION_RE.match(line.strip())
        if match:
            current = match.group(1)
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    return sections


def parse_meminfo(lines: list[str]) -> tuple[int, int]:
    """Return (ram_total_mb, ram_available_mb) from /proc/meminfo lines."""
    values_kb: dict[str, int] = {}
    for line in lines:
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        digits = re.findall(r"\d+", rest)
        if digits:
            values_kb[key.strip()] = int(digits[0])
    total_mb = values_kb.get("MemTotal", 0) // 1024
    avail_kb = values_kb.get("MemAvailable", values_kb.get("MemFree", 0))
    return total_mb, avail_kb // 1024


def parse_df_root(lines: list[str]) -> tuple[float, float, str]:
    """Parse `df -B1 -T /` output into (total_gb, available_gb, fs_type)."""
    for line in lines:
        parts = line.split()
        if len(parts) >= 6:
            try:
                fs_type = parts[1]
                total_bytes = int(parts[2])
                avail_bytes = int(parts[4])
                return (
                    round(total_bytes / (1024**3), 2),
                    round(avail_bytes / (1024**3), 2),
                    fs_type,
                )
            except ValueError:
                continue
    return 0.0, 0.0, "unknown"


def parse_network_interfaces(lines: list[str]) -> dict[str, list[str]]:
    """Parse `ip -o addr` lines into {interface: [cidr, ...]}."""
    interfaces: dict[str, list[str]] = {}
    for line in lines:
        parts = line.split()
        if len(parts) >= 2:
            interfaces.setdefault(parts[0], []).append(parts[1])
    return interfaces


def parse_listening_ports(lines: list[str]) -> list[int]:
    """Extract sorted unique listening TCP/UDP port integers."""
    ports: set[int] = set()
    for line in lines:
        token = line.strip()
        if ":" in token:
            port_str = token.rsplit(":", 1)[-1]
            if port_str.isdigit():
                ports.add(int(port_str))
    return sorted(ports)


def _extract_version(text: str) -> str | None:
    if ":NONE" in text or "not found" in text.lower():
        return None
    match = _SEMVER_RE.search(text)
    return match.group(1) if match else None


def _extract_mariadb_version(text: str) -> str | None:
    """Extract MariaDB server/distrib version (ignoring `Ver 15.1` client wrapper)."""
    if ":NONE" in text or "not found" in text.lower():
        return None
    distrib = re.search(r"Distrib\s+(\d+\.\d+(?:\.\d+)?)", text, re.IGNORECASE)
    if distrib:
        return distrib.group(1)
    tagged = re.search(r"(\d+\.\d+(?:\.\d+)?)-MariaDB", text, re.IGNORECASE)
    if tagged:
        return tagged.group(1)
    return _extract_version(text)


def parse_probe_output(raw_output: str, target_label: str) -> SystemScanReport:
    """Parse the full read-only POSIX probe output into a SystemScanReport."""
    sections = _split_sections(raw_output)
    os_info = parse_os_release("\n".join(sections.get("OS_RELEASE", [])))
    kernel_arch = [l.strip() for l in sections.get("KERNEL_ARCH", []) if l.strip()]
    kernel_ver = kernel_arch[0] if len(kernel_arch) >= 1 else ""
    arch = normalize_architecture(kernel_arch[1]) if len(kernel_arch) >= 2 else "unknown"

    cpu_lines = [l.strip() for l in sections.get("CPU", []) if l.strip()]
    cpu_model = cpu_lines[0] if cpu_lines else "Unknown"
    cpu_cores = int(cpu_lines[1]) if len(cpu_lines) >= 2 and cpu_lines[1].isdigit() else 0

    ram_total_mb, ram_avail_mb = parse_meminfo(sections.get("MEMINFO", []))
    disk_total_gb, disk_avail_gb, fs_type = parse_df_root(sections.get("DISK", []))
    ifaces = parse_network_interfaces(sections.get("NET_IFACES", []))
    dns_servers = [
        l.split()[1]
        for l in sections.get("DNS", [])
        if l.strip().startswith("nameserver") and len(l.split()) >= 2
    ]

    virt_lines = [l.strip().lower() for l in sections.get("VIRT", []) if l.strip()]
    virt = virt_lines[0] if virt_lines else "unknown"

    cmdline = " ".join(sections.get("CMDLINE", []))
    swap_enabled: bool | None = True if "swapaccount=1" in cmdline else None
    if swap_enabled is None and kernel_ver:
        ver_match = _SEMVER_RE.match(kernel_ver)
        if ver_match:
            major_minor = tuple(int(p) for p in ver_match.group(1).split(".")[:2])
            if major_minor >= (6, 1):
                swap_enabled = True
            else:
                swap_enabled = False

    versions_lines = sections.get("VERSIONS", [])
    docker_ver = compose_ver = mariadb_ver = mysql_ver = redis_ver = nginx_ver = php_ver = None
    for line in versions_lines:
        lower = line.lower()
        if line.startswith("DOCKER:NONE"):
            continue
        if line.startswith("COMPOSE:NONE"):
            continue
        if "docker version" in lower:
            docker_ver = _extract_version(line)
        elif "docker compose version" in lower:
            compose_ver = _extract_version(line)
        elif "mariadb" in lower and not line.startswith("MARIADB:NONE"):
            mariadb_ver = _extract_mariadb_version(line)
        elif ("mysql" in lower or "distrib" in lower) and not line.startswith("MYSQL:NONE"):
            if "mariadb" in lower:
                mariadb_ver = mariadb_ver or _extract_mariadb_version(line)
            else:
                mysql_ver = _extract_version(line)
        elif "redis server" in lower and not line.startswith("REDIS:NONE"):
            redis_ver = _extract_version(line)
        elif "nginx version" in lower and not line.startswith("NGINX:NONE"):
            nginx_ver = _extract_version(line)
        elif line.startswith("PHP ") and not line.startswith("PHP:NONE"):
            php_ver = _extract_version(line)

    php_mods = [
        line.strip().lower()
        for line in sections.get("PHP_MODS", [])
        if line.strip() and not line.strip().startswith("[")
    ]

    existing_map: dict[str, bool] = {}
    for line in sections.get("EXISTING", []):
        if "=" in line:
            k, v = line.split("=", 1)
            existing_map[k.strip()] = v.strip() == "1"

    services = [l.strip() for l in sections.get("SERVICES", []) if l.strip()]
    ports = parse_listening_ports(sections.get("PORTS", []))
    priv_lines = [l.strip() for l in sections.get("PRIVS", []) if l.strip()]
    is_root = priv_lines[0] == "0" if priv_lines else False
    has_ssh = any("ssh" in svc.lower() for svc in services) or 22 in ports

    return SystemScanReport(
        target_label=target_label,
        os_id=os_info.get("ID", "unknown").lower(),
        os_name=os_info.get("NAME", "Unknown"),
        os_version=os_info.get("VERSION_ID", ""),
        os_pretty=os_info.get("PRETTY_NAME", os_info.get("NAME", "Unknown")),
        kernel_version=kernel_ver,
        architecture=arch,
        cpu_model=cpu_model,
        cpu_cores=cpu_cores,
        ram_total_mb=ram_total_mb,
        ram_available_mb=ram_avail_mb,
        storage_total_gb=disk_total_gb,
        storage_available_gb=disk_avail_gb,
        root_filesystem=fs_type,
        network_interfaces=ifaces,
        dns_servers=dns_servers,
        virtualization=virt,
        swap_accounting_enabled=swap_enabled,
        docker_version=docker_ver,
        docker_compose_version=compose_ver,
        mariadb_version=mariadb_ver,
        mysql_version=mysql_ver,
        redis_version=redis_ver,
        nginx_version=nginx_ver,
        php_version=php_ver,
        php_extensions=sorted(set(php_mods)),
        existing_pterodactyl_panel=existing_map.get("PTERO_PANEL", False),
        existing_wings=existing_map.get("WINGS", False),
        existing_paymenter=existing_map.get("PAYMENTER", False),
        running_services=services,
        listening_ports=ports,
        has_ssh_service=has_ssh,
        has_admin_privileges=is_root,
    )


def _coerce_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_str(value: Any, default: str) -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _coerce_str_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(item) for item in value if item is not None and str(item).strip()]


def scan_report_from_rust_payload(payload: Any, target_label: str) -> SystemScanReport:
    """Convert a Rust ``SystemScanReport`` JSON payload into the Python model.

    The mapping is intentionally defensive: missing or malformed fields fall
    back to the same defaults used by the read-only POSIX parser, and the
    Rust-only ``php_modules``/``existing_pterodactyl`` names are normalised to
    the Generation 1 field names.
    """
    if not isinstance(payload, dict):
        raise TypeError("Rust scanner payload must be a JSON object")

    raw_interfaces = payload.get("network_interfaces")
    interfaces: dict[str, list[str]] = {}
    if isinstance(raw_interfaces, dict):
        for name, addresses in raw_interfaces.items():
            if str(name).strip():
                interfaces[str(name)] = _coerce_str_list(addresses)

    raw_ports = payload.get("listening_ports")
    ports: set[int] = set()
    if isinstance(raw_ports, (list, tuple, set)):
        for entry in raw_ports:
            port = _coerce_int(entry, -1)
            if 1 <= port <= 65535:
                ports.add(port)

    raw_extensions = payload.get("php_extensions")
    if raw_extensions is None:
        raw_extensions = payload.get("php_modules")
    extensions = sorted(
        {
            item.strip().lower()
            for item in _coerce_str_list(raw_extensions)
            if item.strip()
        }
    )

    swap_value = payload.get("swap_accounting_enabled")
    swap_enabled = swap_value if isinstance(swap_value, bool) else None

    panel_flag = payload.get("existing_pterodactyl_panel")
    if panel_flag is None:
        panel_flag = payload.get("existing_pterodactyl")

    return SystemScanReport(
        target_label=_coerce_str(payload.get("target_label"), target_label),
        os_id=_coerce_str(payload.get("os_id"), "unknown"),
        os_name=_coerce_str(payload.get("os_name"), "Unknown"),
        os_version=_coerce_str(payload.get("os_version"), ""),
        os_pretty=_coerce_str(payload.get("os_pretty"), "Unknown"),
        kernel_version=_coerce_str(payload.get("kernel_version"), ""),
        architecture=_coerce_str(payload.get("architecture"), "unknown"),
        cpu_model=_coerce_str(payload.get("cpu_model"), "Unknown"),
        cpu_cores=max(0, _coerce_int(payload.get("cpu_cores"), 0)),
        ram_total_mb=max(0, _coerce_int(payload.get("ram_total_mb"), 0)),
        ram_available_mb=max(0, _coerce_int(payload.get("ram_available_mb"), 0)),
        storage_total_gb=max(0.0, _coerce_float(payload.get("storage_total_gb"), 0.0)),
        storage_available_gb=max(
            0.0, _coerce_float(payload.get("storage_available_gb"), 0.0)
        ),
        root_filesystem=_coerce_str(payload.get("root_filesystem"), "unknown"),
        network_interfaces=interfaces,
        dns_servers=_coerce_str_list(payload.get("dns_servers")),
        virtualization=_coerce_str(payload.get("virtualization"), "unknown"),
        swap_accounting_enabled=swap_enabled,
        docker_version=_optional_str(payload.get("docker_version")),
        docker_compose_version=_optional_str(payload.get("docker_compose_version")),
        mariadb_version=_optional_str(payload.get("mariadb_version")),
        mysql_version=_optional_str(payload.get("mysql_version")),
        redis_version=_optional_str(payload.get("redis_version")),
        nginx_version=_optional_str(payload.get("nginx_version")),
        php_version=_optional_str(payload.get("php_version")),
        php_extensions=extensions,
        existing_pterodactyl_panel=bool(panel_flag),
        existing_wings=bool(payload.get("existing_wings", False)),
        existing_paymenter=bool(payload.get("existing_paymenter", False)),
        running_services=_coerce_str_list(payload.get("running_services")),
        listening_ports=sorted(ports),
        has_ssh_service=bool(payload.get("has_ssh_service", False)),
        has_admin_privileges=bool(payload.get("has_admin_privileges", False)),
    )


class SystemScanner:
    """Executes the read-only system probe on a local or remote Linux target.

    ``backend="python"`` (default) sends the read-only POSIX script through the
    executor. ``backend="rust"`` uses the native Rust scanner for the local
    host, and ``backend="auto"`` tries Rust for local executors and falls back
    to Python on any failure. Remote executors always use the Python probe
    because the Rust scanner only inspects the host it is running on.
    """

    def __init__(
        self,
        executor: CommandExecutor,
        backend: Literal["python", "rust", "auto"] = "python",
    ) -> None:
        if backend not in ("python", "rust", "auto"):
            raise ValueError(f"Unsupported scanner backend: {backend!r}")
        if backend == "python":
            env_backend = os.environ.get("HOSTING_DEPLOYER_RUST_SCANNER", "").strip().lower()
            if env_backend in ("1", "true", "yes", "auto"):
                backend = "auto"
            elif env_backend == "rust":
                backend = "rust"
        self.executor = executor
        self.backend: Literal["python", "rust", "auto"] = backend

    def _scan_with_rust(self) -> SystemScanReport:
        from performance.rust_bridge import get_rust_module

        module = get_rust_module()
        if module is None:
            raise RuntimeError("Native Rust extension (hosting_deployer_rust) is not built")
        target = self.executor.target_label()
        runner = module.PyScannerRunner(4, 300)
        report = runner.scan(target)
        return scan_report_from_rust_payload(json.loads(report.to_json()), target)

    def scan(self) -> SystemScanReport:
        """Collect system inventory without altering target state."""
        if self.backend != "python":
            if self.executor.is_local:
                try:
                    return self._scan_with_rust()
                except Exception as exc:
                    if self.backend == "rust":
                        raise
                    logger.warning(
                        "Rust scanner failed; falling back to Python probe: %s", exc
                    )
            elif self.backend == "rust":
                raise RuntimeError(
                    "Rust scanner only supports local targets; use backend='python' "
                    "(or 'auto') for remote hosts"
                )

        result = self.executor.run(
            ["sh", "-s"],
            stdin_data=_READONLY_PROBE_SCRIPT,
            read_only=True,
            timeout=30,
        )
        return parse_probe_output(result.stdout, target_label=self.executor.target_label())
