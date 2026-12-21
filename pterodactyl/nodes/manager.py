"""Node creation, hardware headroom validation, and Cloudflare proxy checks."""

from __future__ import annotations

from typing import Literal

import httpx
from pydantic import BaseModel, Field, field_validator

from core.exceptions import ValidationError
from core.scanner import SystemScanReport
from core.security import InputValidator
from pterodactyl.api import BasePterodactylApiClient


class NodeCreateConfig(BaseModel):
    """Configuration for creating a Pterodactyl Node via Application API."""

    name: str
    location_id: int | None = None
    location_short: str = "loc1"
    location_description: str = "Default Location"
    description: str = ""
    fqdn: str
    scheme: Literal["https", "http"] = "https"
    behind_proxy: bool = False
    maintenance_mode: bool = False
    memory_mb: int
    memory_overallocate: int = 0
    disk_mb: int
    disk_overallocate: int = 0
    upload_size_mb: int = 100
    daemon_listen: int = 8080
    daemon_sftp: int = 2022
    daemon_base: str = "/var/lib/pterodactyl/volumes"

    @field_validator("fqdn")
    @classmethod
    def _val_fqdn(cls, value: str) -> str:
        return InputValidator.validate_host(value)

    @field_validator("daemon_listen", "daemon_sftp")
    @classmethod
    def _val_port(cls, value: int) -> int:
        return InputValidator.validate_port(value)

    @field_validator("daemon_base")
    @classmethod
    def _val_dir(cls, value: str) -> str:
        return InputValidator.validate_posix_path(value)

    @field_validator("memory_mb", "disk_mb")
    @classmethod
    def _val_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValidationError("Node memory_mb and disk_mb must be positive integers.")
        return value


class NodeManager:
    """Validates hardware headroom and creates Locations/Nodes via Panel API."""

    def __init__(
        self,
        api_client: BasePterodactylApiClient,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.api_client = api_client
        self._http_client = http_client

    @staticmethod
    def validate_hardware_headroom(
        config: NodeCreateConfig,
        scan_report: SystemScanReport,
    ) -> list[str]:
        """Return resource warnings if allocated RAM/disk exceeds target capacity."""
        warnings: list[str] = []
        if scan_report.ram_total_mb and config.memory_mb > scan_report.ram_total_mb:
            warnings.append(
                f"Requested Node RAM ({config.memory_mb} MB) exceeds physical host RAM ({scan_report.ram_total_mb} MB)."
            )
        elif scan_report.ram_total_mb and config.memory_mb > int(scan_report.ram_total_mb * 0.9):
            warnings.append(
                f"Requested Node RAM ({config.memory_mb} MB) leaves <10% headroom for host OS and Docker."
            )

        host_disk_mb = int(scan_report.storage_available_gb * 1024)
        if host_disk_mb and config.disk_mb > host_disk_mb:
            warnings.append(
                f"Requested Node Disk ({config.disk_mb} MB) exceeds available storage ({host_disk_mb} MB)."
            )
        return warnings

    def detect_cloudflare_proxy(self, fqdn: str) -> bool:
        """Check whether a Node FQDN responds via Cloudflare Proxy (breaks Wings WebSockets)."""
        try:
            url = f"https://{fqdn}"
            if self._http_client is not None:
                resp = self._http_client.head(url, timeout=5.0)
            else:
                with httpx.Client(timeout=5.0, verify=True) as client:
                    resp = client.head(url)
            server = resp.headers.get("server", "").lower()
            return "cloudflare" in server or "cf-ray" in {k.lower() for k in resp.headers.keys()}
        except Exception:
            return False

    def ensure_location(self, config: NodeCreateConfig) -> int:
        """Return existing location_id or create the specified Location via API."""
        if config.location_id is not None:
            return config.location_id

        existing = self.api_client.list_locations()
        for loc in existing:
            attrs = loc.get("attributes", {})
            if attrs.get("short") == config.location_short:
                return int(attrs["id"])

        created = self.api_client.create_location(config.location_short, config.location_description)
        return int(created["attributes"]["id"])

    def create_node(self, config: NodeCreateConfig) -> dict[str, object]:
        """Create the Location if needed and register the Node in Pterodactyl Panel."""
        location_id = self.ensure_location(config)
        payload = {
            "name": config.name,
            "description": config.description,
            "location_id": location_id,
            "fqdn": config.fqdn,
            "scheme": config.scheme,
            "behind_proxy": config.behind_proxy,
            "maintenance_mode": config.maintenance_mode,
            "memory": config.memory_mb,
            "memory_overallocate": config.memory_overallocate,
            "disk": config.disk_mb,
            "disk_overallocate": config.disk_overallocate,
            "upload_size": config.upload_size_mb,
            "daemon_sftp": config.daemon_sftp,
            "daemon_listen": config.daemon_listen,
            "daemon_base": config.daemon_base,
        }
        return self.api_client.create_node(payload)
