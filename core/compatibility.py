"""Compatibility evaluator against verified rules in configs/compatibility.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from core.exceptions import ConfigurationError
from core.scanner import SystemScanReport


class CompatibilityCheck(BaseModel):
    """Single compatibility rule evaluation."""

    name: str
    status: Literal["PASS", "WARN", "FAIL"]
    message: str
    remediation: str | None = None


class CompatibilityReport(BaseModel):
    """Aggregated compatibility result for one target product & mode."""

    product: str
    display_name: str
    mode: Literal["native", "docker"]
    compatible: bool
    has_warnings: bool
    checks: list[CompatibilityCheck] = Field(default_factory=list)


def _parse_version_tuple(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for token in version.strip().split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if digits:
            parts.append(int(digits))
        else:
            break
    return tuple(parts)


def _version_gte(actual: str, minimum: str) -> bool:
    a = _parse_version_tuple(actual)
    m = _parse_version_tuple(minimum)
    length = max(len(a), len(m))
    a_padded = a + (0,) * (length - len(a))
    m_padded = m + (0,) * (length - len(m))
    return a_padded >= m_padded


class CompatibilityEngine:
    """Evaluates SystemScanReport against verified compatibility constraints."""

    def __init__(self, matrix_path: Path) -> None:
        if not matrix_path.exists():
            raise ConfigurationError(f"Compatibility matrix not found: {matrix_path}")
        raw = yaml.safe_load(matrix_path.read_text(encoding="utf-8")) or {}
        self._targets: dict[str, dict[str, Any]] = raw.get("targets", {})

    def available_products(self) -> list[str]:
        return list(self._targets.keys())

    def evaluate(
        self,
        report: SystemScanReport,
        product: str,
        *,
        mode: Literal["native", "docker"] = "native",
    ) -> CompatibilityReport:
        """Evaluate target scan report for `product` (`pterodactyl_v1`, `pterodactyl_v2`, `wings`, `paymenter`)."""
        spec = self._targets.get(product)
        if spec is None:
            raise ConfigurationError(f"Unknown compatibility target product: {product}")

        checks: list[CompatibilityCheck] = []
        self._check_architecture(report, spec, checks)
        self._check_os(report, spec, mode, checks)
        self._check_resources(report, spec, checks)

        if product == "wings":
            self._check_wings_specifics(report, spec, checks)
        else:
            if mode == "native":
                self._check_php(report, spec, checks)
                self._check_database(report, spec, checks)
            else:
                self._check_docker_requirement(report, checks, required=True)

        has_fail = any(c.status == "FAIL" for c in checks)
        has_warn = any(c.status == "WARN" for c in checks)

        return CompatibilityReport(
            product=product,
            display_name=spec.get("display_name", product),
            mode=mode,
            compatible=not has_fail,
            has_warnings=has_warn,
            checks=checks,
        )

    @staticmethod
    def _check_architecture(
        report: SystemScanReport,
        spec: dict[str, Any],
        checks: list[CompatibilityCheck],
    ) -> None:
        supported = [a.lower() for a in spec.get("supported_architectures", [])]
        arch = report.architecture.lower()
        if supported and arch not in supported:
            checks.append(
                CompatibilityCheck(
                    name="Architecture",
                    status="FAIL",
                    message=f"Architecture '{report.architecture}' is not in supported list {supported}.",
                    remediation="Deploy on an x86_64/amd64 or aarch64/arm64 Linux host.",
                )
            )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Architecture",
                    status="PASS",
                    message=f"Architecture '{report.architecture}' is supported.",
                )
            )

    @staticmethod
    def _check_os(
        report: SystemScanReport,
        spec: dict[str, Any],
        mode: Literal["native", "docker"],
        checks: list[CompatibilityCheck],
    ) -> None:
        os_id = report.os_id.lower()
        os_ver = report.os_version
        supported_os: dict[str, list[str]] = spec.get("supported_os", {})
        docker_only: list[str] = [d.lower() for d in spec.get("docker_only_os", [])]

        if os_id in supported_os:
            allowed_versions = supported_os[os_id]
            if any(os_ver == v or os_ver.startswith(f"{v}.") for v in allowed_versions):
                checks.append(
                    CompatibilityCheck(
                        name="Operating System",
                        status="PASS",
                        message=f"{report.os_pretty} is officially supported.",
                    )
                )
            else:
                checks.append(
                    CompatibilityCheck(
                        name="Operating System",
                        status="FAIL",
                        message=f"{report.os_pretty} (version {os_ver}) is outside verified releases {allowed_versions}.",
                        remediation=f"Use a verified {os_id} release ({', '.join(allowed_versions)}) or Docker mode if supported.",
                    )
                )
        elif os_id in docker_only:
            if mode == "docker":
                checks.append(
                    CompatibilityCheck(
                        name="Operating System",
                        status="PASS",
                        message=f"{report.os_pretty} is supported via Docker deployment mode.",
                    )
                )
            else:
                checks.append(
                    CompatibilityCheck(
                        name="Operating System",
                        status="FAIL",
                        message=f"{report.os_pretty} is not verified for native installation of {spec.get('display_name')}.",
                        remediation="Switch deployment profile to Docker or use Ubuntu/Debian.",
                    )
                )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Operating System",
                    status="FAIL",
                    message=f"Operating system '{report.os_pretty}' is not supported.",
                    remediation="Target a verified Linux distribution (Ubuntu 22.04/24.04 or Debian 12/13).",
                )
            )

    @staticmethod
    def _check_resources(
        report: SystemScanReport,
        spec: dict[str, Any],
        checks: list[CompatibilityCheck],
    ) -> None:
        min_ram = int(spec.get("min_ram_mb", 0))
        min_disk = float(spec.get("min_disk_gb", 0))
        if report.ram_total_mb and report.ram_total_mb < min_ram:
            checks.append(
                CompatibilityCheck(
                    name="Memory",
                    status="WARN",
                    message=f"Detected {report.ram_total_mb} MB RAM; recommended minimum is {min_ram} MB.",
                    remediation="Increase system RAM or add swap space before production workloads.",
                )
            )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Memory",
                    status="PASS",
                    message=f"{report.ram_total_mb} MB RAM meets baseline ({min_ram} MB).",
                )
            )

        if report.storage_available_gb and report.storage_available_gb < min_disk:
            checks.append(
                CompatibilityCheck(
                    name="Storage",
                    status="FAIL",
                    message=f"Only {report.storage_available_gb} GB free; at least {min_disk} GB required.",
                    remediation="Free disk space or attach a larger root/data volume.",
                )
            )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Storage",
                    status="PASS",
                    message=f"{report.storage_available_gb} GB available storage meets baseline.",
                )
            )

    @staticmethod
    def _check_php(
        report: SystemScanReport,
        spec: dict[str, Any],
        checks: list[CompatibilityCheck],
    ) -> None:
        php_spec = spec.get("php", {})
        supported = php_spec.get("supported_versions", [])
        if not report.php_version:
            checks.append(
                CompatibilityCheck(
                    name="PHP",
                    status="PASS",
                    message=f"PHP not pre-installed; installer will provision PHP {' / '.join(supported)}.",
                )
            )
            return

        major_minor = ".".join(report.php_version.split(".")[:2])
        if major_minor not in supported:
            checks.append(
                CompatibilityCheck(
                    name="PHP",
                    status="FAIL",
                    message=f"Installed PHP {report.php_version} is incompatible; requires {supported}.",
                    remediation=f"Install or switch CLI/FPM to PHP {' or '.join(supported)}.",
                )
            )
            return

        required_exts = set(php_spec.get("required_extensions", []))
        installed_exts = set(report.php_extensions)
        # Note: pdo_mysql / mysqlnd satisfy 'mysql' in php -m
        if "mysql" in required_exts and ("pdo_mysql" in installed_exts or "mysqli" in installed_exts):
            installed_exts.add("mysql")
        if "xml" in required_exts and "dom" in installed_exts:
            installed_exts.add("xml")
        # 'fpm' and 'cli' are SAPIs, not always listed under `php -m`
        sapi_ignorable = {"cli", "fpm", "common"}
        missing = sorted((required_exts - sapi_ignorable) - installed_exts)
        if missing:
            checks.append(
                CompatibilityCheck(
                    name="PHP Extensions",
                    status="WARN",
                    message=f"PHP {report.php_version} is missing extensions: {', '.join(missing)}.",
                    remediation="Dependency manager will install missing PHP extensions prior to setup.",
                )
            )
        else:
            checks.append(
                CompatibilityCheck(
                    name="PHP",
                    status="PASS",
                    message=f"PHP {report.php_version} and core extensions verified.",
                )
            )

    @staticmethod
    def _check_database(
        report: SystemScanReport,
        spec: dict[str, Any],
        checks: list[CompatibilityCheck],
    ) -> None:
        db_spec = spec.get("databases", {})
        if report.mariadb_version:
            min_ver = db_spec.get("mariadb_min", "10.2")
            if _version_gte(report.mariadb_version, min_ver):
                checks.append(
                    CompatibilityCheck(
                        name="Database",
                        status="PASS",
                        message=f"MariaDB {report.mariadb_version} satisfies >= {min_ver}.",
                    )
                )
            else:
                checks.append(
                    CompatibilityCheck(
                        name="Database",
                        status="FAIL",
                        message=f"MariaDB {report.mariadb_version} is below minimum {min_ver}.",
                        remediation=f"Upgrade MariaDB to >= {min_ver} before installation.",
                    )
                )
        elif report.mysql_version:
            min_ver = db_spec.get("mysql_min", "8.0")
            if _version_gte(report.mysql_version, min_ver):
                checks.append(
                    CompatibilityCheck(
                        name="Database",
                        status="PASS",
                        message=f"MySQL {report.mysql_version} satisfies >= {min_ver}.",
                    )
                )
            else:
                checks.append(
                    CompatibilityCheck(
                        name="Database",
                        status="FAIL",
                        message=f"MySQL {report.mysql_version} is below minimum {min_ver}.",
                        remediation=f"Upgrade MySQL to >= {min_ver} or use MariaDB.",
                    )
                )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Database",
                    status="PASS",
                    message="No existing MariaDB/MySQL detected; installer can provision MariaDB.",
                )
            )

    def _check_wings_specifics(
        self,
        report: SystemScanReport,
        spec: dict[str, Any],
        checks: list[CompatibilityCheck],
    ) -> None:
        virt = report.virtualization.lower()
        unsupported_virt = set(spec.get("unsupported_virtualization", []))
        if virt in unsupported_virt:
            checks.append(
                CompatibilityCheck(
                    name="Virtualization",
                    status="FAIL",
                    message=f"Virtualization '{virt}' is unsupported for Wings Docker isolation.",
                    remediation="Deploy Wings on KVM or bare-metal Linux.",
                )
            )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Virtualization",
                    status="PASS",
                    message=f"Virtualization '{virt}' is compatible with Docker/Wings.",
                )
            )

        if report.swap_accounting_enabled is False:
            checks.append(
                CompatibilityCheck(
                    name="Kernel Swap Accounting",
                    status="WARN",
                    message=f"Kernel {report.kernel_version} (< 6.1) lacks swapaccount=1.",
                    remediation="Add swapaccount=1 to GRUB_CMDLINE_LINUX_DEFAULT, run update-grub, and reboot.",
                )
            )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Kernel Swap Accounting",
                    status="PASS",
                    message="Swap accounting supported by kernel.",
                )
            )

        self._check_docker_requirement(report, checks, required=False)

        for port in spec.get("required_ports", []):
            if port in report.listening_ports:
                checks.append(
                    CompatibilityCheck(
                        name=f"Port {port}",
                        status="WARN",
                        message=f"Port {port} is already bound on target.",
                        remediation=f"Stop conflicting service on port {port} or configure an alternate port.",
                    )
                )

    @staticmethod
    def _check_docker_requirement(
        report: SystemScanReport,
        checks: list[CompatibilityCheck],
        *,
        required: bool,
    ) -> None:
        if report.docker_version:
            checks.append(
                CompatibilityCheck(
                    name="Docker",
                    status="PASS",
                    message=f"Docker {report.docker_version} detected.",
                )
            )
        elif required:
            checks.append(
                CompatibilityCheck(
                    name="Docker",
                    status="WARN",
                    message="Docker not yet installed; installer will install Docker Engine & Compose v2.",
                )
            )
        else:
            checks.append(
                CompatibilityCheck(
                    name="Docker",
                    status="WARN",
                    message="Docker not detected; Wings requires Docker Engine (will be installed).",
                )
            )
