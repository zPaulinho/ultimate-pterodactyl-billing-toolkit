"""Persistent benchmark baselines with regression checks."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from performance.benchmarks.runner import BenchmarkComparison, BenchmarkResult, BenchmarkRunner

DEFAULT_BASELINE_PATH = Path.home() / ".config" / "hosting-deployer" / "performance_baselines.json"


class BaselineStore:
    """JSON-backed store of benchmark baselines keyed by benchmark name."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_BASELINE_PATH
        self._results: dict[str, BenchmarkResult] = {}
        self.load()

    def load(self) -> None:
        self._results = {}
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict) or payload.get("version") != 1:
            return
        entries = payload.get("results", {})
        if not isinstance(entries, dict):
            return
        for name, data in entries.items():
            try:
                self._results[name] = BenchmarkResult.from_dict(data)
            except (KeyError, TypeError, ValueError):
                continue

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "results": {name: result.to_dict() for name, result in sorted(self._results.items())},
        }
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    def record(self, result: BenchmarkResult, *, overwrite: bool = True) -> None:
        if not result.name:
            raise ValueError("Benchmark result must have a name")
        if result.name in self._results and not overwrite:
            return
        self._results[result.name] = result
        self.save()

    def get(self, name: str) -> BenchmarkResult | None:
        return self._results.get(name)

    def names(self) -> list[str]:
        return sorted(self._results)

    def remove(self, name: str) -> bool:
        if name in self._results:
            del self._results[name]
            self.save()
            return True
        return False

    def compare(
        self,
        result: BenchmarkResult,
        *,
        threshold_percent: float = 10.0,
        runner: BenchmarkRunner | None = None,
    ) -> BenchmarkComparison | None:
        """Compare ``result`` with the stored baseline (None if no baseline)."""
        baseline = self._results.get(result.name)
        if baseline is None:
            return None
        return (runner or BenchmarkRunner()).compare(result, baseline, regression_threshold_percent=threshold_percent)

    def snapshot(self) -> dict[str, Any]:
        return {name: result.to_dict() for name, result in sorted(self._results.items())}
