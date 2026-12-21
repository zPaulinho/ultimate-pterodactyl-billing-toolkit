"""Tests for read-only SystemScanner parsing and CompatibilityEngine evaluation."""

from __future__ import annotations

from pathlib import Path

from core.compatibility import CompatibilityEngine
from core.scanner import SystemScanner, parse_probe_output
from deployment.base import CommandExecutor, CommandResult

MATRIX_PATH = Path(__file__).resolve().parent.parent / "configs" / "compatibility.yaml"

UBUNTU_24_PROBE = """===OS_RELEASE===
NAME="Ubuntu"
VERSION_ID="24.04"
ID=ubuntu
PRETTY_NAME="Ubuntu 24.04.1 LTS"
===KERNEL_ARCH===
6.8.0-45-generic
x86_64
===CPU===
AMD EPYC 7763 64-Core Processor
8
===MEMINFO===
MemTotal:       16384000 kB
MemFree:         8192000 kB
MemAvailable:   12288000 kB
===DISK===
/dev/sda1 ext4 214748364800 21474836480 193273528320 10% /
===NET_IFACES===
eth0 203.0.113.10/24
===DNS===
nameserver 1.1.1.1
===VIRT===
kvm
===CMDLINE===
BOOT_IMAGE=/vmlinuz-6.8.0-45-generic root=/dev/sda1
===VERSIONS===
Docker version 27.3.1, build ce12230
Docker Compose version v2.29.7
mariadb  Ver 15.1 Distrib 10.11.8-MariaDB, for debian-linux-gnu
MYSQL:NONE
Redis server v=7.0.15 sha=00000000:0 malloc=jemalloc bits=64
nginx version: nginx/1.24.0 (Ubuntu)
PHP 8.3.12 (cli) (built: Sep 27 2024)
===PHP_MODS===
bcmath
curl
dom
gd
intl
mbstring
mysqli
openssl
PDO
pdo_mysql
redis
tokenizer
xml
zip
===EXISTING===
PTERO_PANEL=0
WINGS=0
PAYMENTER=0
===SERVICES===
ssh.service
docker.service
mariadb.service
===PORTS===
0.0.0.0:22
0.0.0.0:80
0.0.0.0:3306
===PRIVS===
0
"""


class _FakeReadOnlyExecutor(CommandExecutor):
    is_local = False

    def __init__(self, stdout: str) -> None:
        self._stdout = stdout

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        assert read_only is True
        return CommandResult(command=list(args), exit_code=0, stdout=self._stdout, stderr="")

    def read_file(self, remote_path: str) -> str:
        return ""

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        raise AssertionError("Scanner must never write files")

    def file_exists(self, remote_path: str) -> bool:
        return False

    def target_label(self) -> str:
        return "root@203.0.113.10:22"


def test_scanner_parses_ubuntu_24_probe_without_mutations() -> None:
    scanner = SystemScanner(_FakeReadOnlyExecutor(UBUNTU_24_PROBE))
    report = scanner.scan()
    assert report.os_id == "ubuntu"
    assert report.os_version == "24.04"
    assert report.architecture == "amd64"
    assert report.cpu_cores == 8
    assert report.ram_total_mb == 16000
    assert report.storage_available_gb == 180.0
    assert report.virtualization == "kvm"
    assert report.swap_accounting_enabled is True
    assert report.docker_version == "27.3.1"
    assert report.docker_compose_version == "2.29.7"
    assert report.mariadb_version == "10.11.8"
    assert report.php_version == "8.3.12"
    assert "intl" in report.php_extensions
    assert report.has_ssh_service is True
    assert report.has_admin_privileges is True
    assert 22 in report.listening_ports


def test_compatibility_engine_v1_v2_wings_paymenter() -> None:
    engine = CompatibilityEngine(MATRIX_PATH)
    report = parse_probe_output(UBUNTU_24_PROBE, "test-node")

    for product in ("pterodactyl_v1", "pterodactyl_v2", "wings", "paymenter"):
        res = engine.evaluate(report, product, mode="native")
        assert res.compatible is True, f"{product} failed unexpectedly: {res.checks}"

    # Pterodactyl v2 rejects PHP 8.2 and MariaDB 10.6; v1 accepts both
    legacy_report = report.model_copy(
        update={
            "php_version": "8.2.20",
            "mariadb_version": "10.6.18",
        }
    )
    assert engine.evaluate(legacy_report, "pterodactyl_v1", mode="native").compatible is True
    v2_res = engine.evaluate(legacy_report, "pterodactyl_v2", mode="native")
    assert v2_res.compatible is False
    failed_names = {c.name for c in v2_res.checks if c.status == "FAIL"}
    assert "PHP" in failed_names
    assert "Database" in failed_names

    # Wings rejects OpenVZ and warns on kernel < 6.1 without swapaccount=1
    ovz_report = report.model_copy(
        update={
            "virtualization": "openvz",
            "kernel_version": "5.15.0-91-generic",
            "swap_accounting_enabled": False,
            "listening_ports": [22, 8080],
        }
    )
    wings_res = engine.evaluate(ovz_report, "wings", mode="native")
    assert wings_res.compatible is False
    assert any(c.name == "Virtualization" and c.status == "FAIL" for c in wings_res.checks)
    assert any(c.name == "Kernel Swap Accounting" and c.status == "WARN" for c in wings_res.checks)
    assert any(c.name == "Port 8080" and c.status == "WARN" for c in wings_res.checks)

    # Fedora is blocked in native mode but allowed in Docker mode
    fedora_report = report.model_copy(update={"os_id": "fedora", "os_pretty": "Fedora 41", "os_version": "41"})
    assert engine.evaluate(fedora_report, "pterodactyl_v2", mode="native").compatible is False
    assert engine.evaluate(fedora_report, "pterodactyl_v2", mode="docker").compatible is True
