"""Advanced interface mode: full configuration views and validated controls."""

from __future__ import annotations

import ipaddress
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.configuration_manager import LocalizationManager

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_LANGUAGES_DIR = _PROJECT_ROOT / "resources" / "languages"

_IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*(?::[A-Za-z0-9._-]+)?(?:@sha256:[a-f0-9]{64})?$")
_UNSAFE_PATH = re.compile(r"[\x00\r\n;|`$]")


class NetworkConfig(BaseModel):
    """Advanced networking options (VLAN, custom DNS, proxy)."""

    model_config = ConfigDict(extra="forbid")

    vlan_id: Optional[int] = Field(default=None, ge=1, le=4094)
    dns_servers: List[str] = Field(default_factory=list, max_length=8)
    proxy_url: Optional[str] = Field(default=None, max_length=512)

    @field_validator("dns_servers")
    @classmethod
    def _validate_dns(cls, value: List[str]) -> List[str]:
        servers: List[str] = []
        for raw in value:
            candidate = str(raw).strip()
            try:
                ipaddress.ip_address(candidate)
            except ValueError as exc:
                raise ValueError(f"Invalid DNS server IP address: {raw!r}") from exc
            if candidate not in servers:
                servers.append(candidate)
        return servers

    @field_validator("proxy_url")
    @classmethod
    def _validate_proxy(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        candidate = str(value).strip()
        if not candidate:
            return None
        if not re.match(r"^(https?|socks5h?)://[^\s]+$", candidate, re.IGNORECASE):
            raise ValueError("Proxy URL must use http://, https://, socks5:// or socks5h://")
        return candidate


class ResourceLimits(BaseModel):
    """Manual per-server CPU/RAM/disk limits."""

    model_config = ConfigDict(extra="forbid")

    cpu_cores: float = Field(default=1.0, ge=0.1, le=1024)
    memory_mb: int = Field(default=2048, ge=128, le=1_048_576)
    disk_gb: int = Field(default=20, ge=1, le=1_000_000)


class LoggingOptions(BaseModel):
    """Detailed logging and debug visibility controls."""

    model_config = ConfigDict(extra="forbid")

    raw_output: bool = False
    api_debug: bool = False
    performance_metrics: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "DEBUG"


class EggManagementOptions(BaseModel):
    """Advanced Egg Manager switches; approval stays mandatory by design."""

    model_config = ConfigDict(extra="forbid")

    full_repository_access: bool = True
    allow_compatibility_override: bool = False

    @property
    def require_approval(self) -> bool:
        """Approval is a non-negotiable security invariant."""
        return True


class DeploymentOptions(BaseModel):
    """Custom deployment inputs (image, compose file, install script)."""

    model_config = ConfigDict(extra="forbid")

    custom_image: Optional[str] = Field(default=None, max_length=256)
    custom_compose_file: Optional[str] = Field(default=None, max_length=512)
    custom_install_script: Optional[str] = Field(default=None, max_length=512)

    @field_validator("custom_image")
    @classmethod
    def _validate_image(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        candidate = str(value).strip()
        if not candidate:
            return None
        if not _IMAGE_RE.match(candidate) or ".." in candidate:
            raise ValueError("Invalid Docker image reference")
        return candidate

    @field_validator("custom_compose_file", "custom_install_script")
    @classmethod
    def _validate_path(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        candidate = str(value).strip()
        if not candidate:
            return None
        if _UNSAFE_PATH.search(candidate):
            raise ValueError("Path contains unsafe control or shell characters")
        return candidate


class PerformanceControls(BaseModel):
    """Concurrency, cache and scheduler tuning."""

    model_config = ConfigDict(extra="forbid")

    concurrency_limit: int = Field(default=4, ge=1, le=64)
    cache_ttl_seconds: int = Field(default=300, ge=0, le=86_400)
    scheduler_max_retries: int = Field(default=2, ge=0, le=10)


MENU_ITEMS = (
    "full_config",
    "networking",
    "resources",
    "logging",
    "eggs",
    "deployment",
    "diagnostics",
    "performance",
    "exit",
)

CATALOG_SECTIONS: Dict[str, List[str]] = {
    "general": ["mode", "language", "dry_run", "target"],
    "networking": ["vlan_id", "dns_servers", "proxy_url"],
    "resources": ["cpu_cores", "memory_mb", "disk_gb"],
    "logging": ["raw_output", "api_debug", "performance_metrics", "log_level"],
    "eggs": ["full_repository_access", "compatibility_override", "require_approval"],
    "deployment": ["custom_image", "custom_compose_file", "custom_install_script"],
    "diagnostics": ["bottleneck_reports", "resource_history", "benchmark_results"],
    "performance": ["concurrency_limit", "cache_ttl_seconds", "scheduler_max_retries"],
}


class AdvancedMode:
    """Advanced-mode menus, option catalog, and validated configuration builders."""

    def __init__(self, i18n: Optional[LocalizationManager] = None) -> None:
        self.i18n = i18n or LocalizationManager(_LANGUAGES_DIR, "en")

    def _t(self, key: str, **kwargs: Any) -> str:
        return self.i18n.t(key, **kwargs)

    # -- menu / catalog ----------------------------------------------------
    def get_menu(self) -> List[Dict[str, str]]:
        """Return the full advanced menu."""
        return [
            {"id": item_id, "label": self._t(f"mode.advanced.menu.{item_id}")}
            for item_id in MENU_ITEMS
        ]

    def options_catalog(self) -> Dict[str, Dict[str, Any]]:
        """Expose every advanced option group (labels localized)."""
        return {
            section: {
                "label": self._t(f"mode.advanced.sections.{section}"),
                "options": list(options),
            }
            for section, options in CATALOG_SECTIONS.items()
        }

    # -- validated builders ------------------------------------------------
    def configure_network(
        self,
        vlan_id: Optional[int] = None,
        dns_servers: Optional[List[str]] = None,
        proxy_url: Optional[str] = None,
    ) -> NetworkConfig:
        """Validate advanced VLAN / DNS / proxy settings."""
        return NetworkConfig(vlan_id=vlan_id, dns_servers=dns_servers or [], proxy_url=proxy_url)

    def set_resource_limits(
        self,
        cpu_cores: float = 1.0,
        memory_mb: int = 2048,
        disk_gb: int = 20,
    ) -> ResourceLimits:
        """Validate manual CPU/RAM/disk limits for a server."""
        return ResourceLimits(cpu_cores=cpu_cores, memory_mb=memory_mb, disk_gb=disk_gb)

    def configure_logging(
        self,
        raw_output: bool = False,
        api_debug: bool = False,
        performance_metrics: bool = False,
        log_level: str = "DEBUG",
    ) -> LoggingOptions:
        """Validate detailed logging/debug flags."""
        return LoggingOptions(
            raw_output=raw_output,
            api_debug=api_debug,
            performance_metrics=performance_metrics,
            log_level=log_level,  # type: ignore[arg-type]
        )

    def egg_management_options(
        self,
        full_repository_access: bool = True,
        allow_compatibility_override: bool = False,
    ) -> EggManagementOptions:
        """Return advanced Egg Manager options (approval remains mandatory)."""
        return EggManagementOptions(
            full_repository_access=full_repository_access,
            allow_compatibility_override=allow_compatibility_override,
        )

    def deployment_options(
        self,
        custom_image: Optional[str] = None,
        custom_compose_file: Optional[str] = None,
        custom_install_script: Optional[str] = None,
    ) -> DeploymentOptions:
        """Validate custom image / compose / script inputs."""
        return DeploymentOptions(
            custom_image=custom_image,
            custom_compose_file=custom_compose_file,
            custom_install_script=custom_install_script,
        )

    def performance_controls(
        self,
        concurrency_limit: int = 4,
        cache_ttl_seconds: int = 300,
        scheduler_max_retries: int = 2,
    ) -> PerformanceControls:
        """Validate performance tuning controls."""
        return PerformanceControls(
            concurrency_limit=concurrency_limit,
            cache_ttl_seconds=cache_ttl_seconds,
            scheduler_max_retries=scheduler_max_retries,
        )

    # -- diagnostics / errors ---------------------------------------------
    def build_diagnostics_view(
        self,
        bottlenecks: Optional[Any] = None,
        resource_history: Optional[Any] = None,
        benchmark_results: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Assemble a detailed diagnostics payload without dropping detail."""
        return {
            "bottlenecks": _jsonable(bottlenecks),
            "resource_history": _jsonable(resource_history),
            "benchmark_results": _jsonable(benchmark_results),
        }

    def format_error(self, error: BaseException) -> str:
        """Render detailed error context (type, message, remediation, cause)."""
        parts = [
            f"{self._t('mode.advanced.error.type')}: {type(error).__name__}",
            f"{self._t('mode.advanced.error.message')}: {error}",
        ]
        remediation = getattr(error, "remediation", None)
        if remediation:
            parts.append(f"{self._t('mode.advanced.error.remediation')}: {remediation}")
        cause = getattr(error, "cause", None) or error.__cause__
        if cause is not None:
            parts.append(f"{self._t('mode.advanced.error.cause')}: {type(cause).__name__}: {cause}")
        return "\n".join(parts)


def _jsonable(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if hasattr(value, "__dict__"):
        return {
            str(k): _jsonable(v)
            for k, v in vars(value).items()
            if not str(k).startswith("_")
        }
    return value
