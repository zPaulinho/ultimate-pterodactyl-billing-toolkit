"""Hardware adaptation for cache sizing and concurrency limits."""

from __future__ import annotations

import json
import os
import platform
from dataclasses import asdict, dataclass
from typing import Any

from performance.cache import CacheProfile
from performance.rust_bridge import RUST_AVAILABLE


@dataclass
class HardwareProfile:
    cpu_cores: int
    cpu_threads: int
    cpu_model: str
    memory_total_mb: int
    memory_available_mb: int
    storage_type: str  # "nvme", "ssd", "hdd", "unknown"
    storage_available_gb: float
    gpu_name: str | None
    is_virtual: bool
    kvm_supported: bool
    source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class HardwareAdapter:
    """Detect hardware and translate it into optimizer settings."""

    def __init__(self, profile: HardwareProfile) -> None:
        self.profile = profile

    @classmethod
    def from_rust(cls) -> "HardwareAdapter":
        from performance.rust_bridge import get_rust_module

        module = get_rust_module()
        if module is None:
            raise RuntimeError("Rust extension is not available")
        detector = module.PyHardwareDetector()
        report = detector.detect()
        data = json.loads(report.to_json())
        cpu = data.get("cpu", {})
        memory = data.get("memory", {})
        storage = data.get("storage", [])
        virt = data.get("virtualization", {})
        gpu = data.get("gpu")
        types = [str(s.get("device_type", "")).lower() for s in storage]
        if "nvme" in types:
            storage_type = "nvme"
        elif "ssd" in types:
            storage_type = "ssd"
        elif "hdd" in types:
            storage_type = "hdd"
        else:
            storage_type = "unknown"
        # Prefer the root filesystem when present: on APFS/btrfs, multiple
        # mounts (e.g. `/` and `/System/Volumes/Data`) can share one pool and
        # summing them would double-count free space.
        root = next(
            (
                s
                for s in storage
                if str(s.get("mount_point", "")) in ("/", "C:\\", "C:/")
            ),
            None,
        )
        if root is not None:
            available_bytes = float(root.get("available_bytes", 0))
        else:
            available_bytes = sum(float(s.get("available_bytes", 0)) for s in storage)
        available_gb = available_bytes / (1024 ** 3)
        profile = HardwareProfile(
            cpu_cores=int(cpu.get("cores", 1) or 1),
            cpu_threads=int(cpu.get("threads", cpu.get("cores", 1)) or 1),
            cpu_model=str(cpu.get("model", "")),
            memory_total_mb=int(int(memory.get("total_bytes", 0)) / (1024 * 1024)),
            memory_available_mb=int(int(memory.get("available_bytes", 0)) / (1024 * 1024)),
            storage_type=storage_type,
            storage_available_gb=round(available_gb, 2),
            gpu_name=(gpu or {}).get("name"),
            is_virtual=bool(virt.get("is_virtual", False)),
            kvm_supported=bool(virt.get("kvm_supported", False)),
            source="rust",
        )
        return cls(profile)

    @classmethod
    def from_system(cls) -> "HardwareAdapter":
        """Minimal cross-platform fallback using stdlib only."""
        cores = os.cpu_count() or 1
        total_mb = 0
        available_mb = 0
        try:
            page_size = os.sysconf("SC_PAGE_SIZE")
            pages = os.sysconf("SC_PHYS_PAGES")
            if page_size > 0 and pages > 0:
                total_mb = int(page_size * pages / (1024 * 1024))
            avail_pages = os.sysconf("SC_AVPHYS_PAGES")
            if page_size > 0 and avail_pages > 0:
                available_mb = int(page_size * avail_pages / (1024 * 1024))
        except (ValueError, OSError, AttributeError):
            pass
        profile = HardwareProfile(
            cpu_cores=cores,
            cpu_threads=cores,
            cpu_model=platform.processor() or platform.machine(),
            memory_total_mb=total_mb,
            memory_available_mb=available_mb,
            storage_type="unknown",
            storage_available_gb=0.0,
            gpu_name=None,
            is_virtual=False,
            kvm_supported=False,
            source="system",
        )
        return cls(profile)

    @classmethod
    def detect(cls, prefer_rust: bool = True) -> "HardwareAdapter":
        if prefer_rust and RUST_AVAILABLE:
            try:
                return cls.from_rust()
            except Exception:
                pass
        return cls.from_system()

    def recommended_max_concurrent_steps(self) -> int:
        """At most 4 concurrent steps regardless of core count (I/O bound work)."""
        return max(1, min(int(self.profile.cpu_cores), 4))

    def io_concurrency(self) -> int:
        if self.profile.storage_type in ("nvme", "ssd"):
            return max(1, min(self.profile.cpu_cores * 2, 8))
        if self.profile.storage_type == "hdd":
            return 2
        return max(1, min(self.profile.cpu_cores, 4))

    def cache_profile(self) -> CacheProfile:
        """Scale cache capacity with available RAM."""
        total_gb = self.profile.memory_total_mb / 1024.0
        if total_gb < 4:
            entries = 250
        elif total_gb < 8:
            entries = 500
        elif total_gb < 16:
            entries = 1000
        else:
            entries = 2000
        return CacheProfile(max_entries_per_namespace=entries, default_ttl_seconds=300.0)

    def storage_mb(self) -> int:
        if self.profile.storage_available_gb <= 0:
            return 102_400
        return int(self.profile.storage_available_gb * 1024)

    def summary(self) -> dict[str, Any]:
        return {
            "cpu_cores": self.profile.cpu_cores,
            "memory_total_mb": self.profile.memory_total_mb,
            "storage_type": self.profile.storage_type,
            "max_concurrent_steps": self.recommended_max_concurrent_steps(),
            "io_concurrency": self.io_concurrency(),
            "cache_entries": self.cache_profile().max_entries_per_namespace,
            "source": self.profile.source,
        }
