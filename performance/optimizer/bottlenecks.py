"""Bottleneck detection over resource snapshots and step timings."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from performance.optimizer.resources import ResourceSnapshot


class BottleneckSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(frozen=True)
class BottleneckThresholds:
    cpu_percent: float = 80.0
    cpu_critical_percent: float = 95.0
    memory_percent: float = 85.0
    memory_critical_percent: float = 95.0
    swap_percent: float = 80.0
    disk_mbps: float = 500.0
    network_mbps: float = 800.0
    load_per_core: float = 2.0


@dataclass
class Bottleneck:
    resource: str
    severity: BottleneckSeverity
    current_value: float
    threshold: float
    description: str
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["severity"] = self.severity.value
        return data


@dataclass
class BottleneckReport:
    timestamp: float
    bottlenecks: list[Bottleneck] = field(default_factory=list)
    overall_score: int = 100

    @property
    def is_healthy(self) -> bool:
        return not self.bottlenecks

    @property
    def critical_count(self) -> int:
        return sum(1 for b in self.bottlenecks if b.severity is BottleneckSeverity.CRITICAL)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "overall_score": self.overall_score,
            "bottlenecks": [b.to_dict() for b in self.bottlenecks],
        }


class BottleneckDetector:
    """Detect CPU, memory, swap, I/O, network and load bottlenecks."""

    def __init__(self, thresholds: BottleneckThresholds | None = None) -> None:
        self.thresholds = thresholds or BottleneckThresholds()

    def analyze(
        self,
        snapshot: ResourceSnapshot,
        *,
        cpu_cores: int = 1,
        profiler_report: Any | None = None,
    ) -> BottleneckReport:
        t = self.thresholds
        bottlenecks: list[Bottleneck] = []
        score = 100

        if snapshot.cpu_percent > t.cpu_percent:
            critical = snapshot.cpu_percent > t.cpu_critical_percent
            bottlenecks.append(
                Bottleneck(
                    resource="CPU",
                    severity=BottleneckSeverity.CRITICAL if critical else BottleneckSeverity.WARNING,
                    current_value=snapshot.cpu_percent,
                    threshold=t.cpu_percent,
                    description=f"CPU usage at {snapshot.cpu_percent:.1f}%",
                    recommendation="Reduce concurrent tasks or upgrade CPU",
                )
            )
            score -= 25 if critical else 15

        memory_percent = snapshot.memory_percent
        if memory_percent > t.memory_percent:
            critical = memory_percent > t.memory_critical_percent
            bottlenecks.append(
                Bottleneck(
                    resource="Memory",
                    severity=BottleneckSeverity.CRITICAL if critical else BottleneckSeverity.WARNING,
                    current_value=memory_percent,
                    threshold=t.memory_percent,
                    description=f"Memory usage at {memory_percent:.1f}%",
                    recommendation="Free memory or add RAM",
                )
            )
            score -= 25 if critical else 15

        if snapshot.swap_percent > t.swap_percent:
            bottlenecks.append(
                Bottleneck(
                    resource="Swap",
                    severity=BottleneckSeverity.WARNING,
                    current_value=snapshot.swap_percent,
                    threshold=t.swap_percent,
                    description=f"Swap usage at {snapshot.swap_percent:.1f}%",
                    recommendation="Add RAM; heavy swap traffic degrades I/O",
                )
            )
            score -= 10

        disk_io = snapshot.disk_read_mbps + snapshot.disk_write_mbps
        if disk_io > t.disk_mbps:
            bottlenecks.append(
                Bottleneck(
                    resource="Disk I/O",
                    severity=BottleneckSeverity.CRITICAL if disk_io > t.disk_mbps * 2 else BottleneckSeverity.WARNING,
                    current_value=disk_io,
                    threshold=t.disk_mbps,
                    description=f"Disk I/O at {disk_io:.1f} MB/s",
                    recommendation="Use faster storage or reduce parallel I/O",
                )
            )
            score -= 15

        network_io = snapshot.network_rx_mbps + snapshot.network_tx_mbps
        if network_io > t.network_mbps:
            bottlenecks.append(
                Bottleneck(
                    resource="Network",
                    severity=BottleneckSeverity.CRITICAL if network_io > t.network_mbps * 2 else BottleneckSeverity.WARNING,
                    current_value=network_io,
                    threshold=t.network_mbps,
                    description=f"Network I/O at {network_io:.1f} MB/s",
                    recommendation="Check transfers or upgrade network bandwidth",
                )
            )
            score -= 10

        load_threshold = max(1, cpu_cores) * t.load_per_core
        if snapshot.load_average[0] > load_threshold:
            bottlenecks.append(
                Bottleneck(
                    resource="Load Average",
                    severity=BottleneckSeverity.WARNING,
                    current_value=snapshot.load_average[0],
                    threshold=load_threshold,
                    description=f"1-minute load average {snapshot.load_average[0]:.2f}",
                    recommendation="System overloaded; reduce concurrent tasks",
                )
            )
            score -= 10

        if profiler_report is not None:
            score -= self._analyze_profiler(profiler_report, bottlenecks)

        return BottleneckReport(
            timestamp=snapshot.timestamp or time.time(),
            bottlenecks=bottlenecks,
            overall_score=max(0, min(100, score)),
        )

    def _analyze_profiler(self, profiler_report: Any, bottlenecks: list[Bottleneck]) -> int:
        """Flag installation steps that dominate total runtime."""
        penalty = 0
        total = getattr(profiler_report, "total_seconds", 0.0)
        steps = getattr(profiler_report, "steps", [])
        if total <= 0 or not steps:
            return 0
        slowest = max(steps, key=lambda s: getattr(s, "duration_seconds", 0.0))
        share = getattr(slowest, "duration_seconds", 0.0) / total
        if share >= 0.5 and total >= 1.0:
            bottlenecks.append(
                Bottleneck(
                    resource=f"Step:{getattr(slowest, 'name', 'unknown')}",
                    severity=BottleneckSeverity.INFO,
                    current_value=round(share * 100.0, 1),
                    threshold=50.0,
                    description=f"Step consumes {share * 100:.1f}% of total installation time",
                    recommendation="Consider parallelizing or caching this step",
                )
            )
        return penalty

    def analyze_history(self, snapshots: list[ResourceSnapshot], *, cpu_cores: int = 1) -> list[BottleneckReport]:
        return [self.analyze(s, cpu_cores=cpu_cores) for s in snapshots]
