"""Tests for PaymenterPerformanceOptimizer (Generation 3, Phase 3c).

Uses mock executors so nothing is mutated on a real host. All optimizations
are preview-only until explicitly applied.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from paymenter.optimizer import (
    OptimizationPlan,
    OptimizationReport,
    PaymenterOptimizationError,
    PaymenterPerformanceOptimizer,
)
from tests.test_scanner_and_compatibility import UBUNTU_24_PROBE
from core.scanner import parse_probe_output


class _OptimizerExecutor:
    """Minimal mock executor for optimizer tests (read-only by default)."""

    def __init__(self, *, existing_files: set[str] | None = None, writable: bool = True):
        self.writable = writable
        self.existing_files = set(existing_files or ())
        self.writes: dict[str, bytes] = {}
        self.commands: list[list[str]] = []

    @property
    def is_local(self) -> bool:
        return True

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        joined = " ".join(cmd)
        from deployment.base import CommandResult

        if cmd[:2] == ["test", "-f"]:
            path = cmd[2] if len(cmd) >= 3 else ""
            exists = path in self.existing_files or path in self.writes
            return CommandResult(command=cmd, exit_code=0 if exists else 1, stdout="", stderr="")
        if cmd[:2] == ["nginx", "-t"]:
            return CommandResult(command=cmd, exit_code=0, stdout="ok", stderr="")
        if cmd[:4] == ["systemctl", "is-active", "--quiet", "paymenter.service"]:
            return CommandResult(command=cmd, exit_code=0, stdout="active", stderr="")
        if "artisan --version" in joined:
            return CommandResult(command=cmd, exit_code=0, stdout="Laravel Framework 11.x", stderr="")
        if cmd[0] == "systemctl" and "reload" in cmd and "fpm" in joined:
            return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return self.writes.get(remote_path, b"").decode("utf-8")

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        if not self.writable:
            raise PermissionError(f"Cannot write to {remote_path}")
        self.writes[remote_path] = content
        self.existing_files.add(remote_path)

    def file_exists(self, remote_path: str) -> bool:
        return remote_path in self.existing_files or remote_path in self.writes

    def target_label(self) -> str:
        return "localhost"


def _make_optimizer(executor: _OptimizerExecutor) -> PaymenterPerformanceOptimizer:
    return PaymenterPerformanceOptimizer(
        executor,
        install_dir="/var/www/paymenter",
        web_user="www-data",
        php_version="8.3",
        use_rust=False,  # pure-Python path in tests
    )


def test_analyze_is_preview_only_and_returns_plans() -> None:
    executor = _OptimizerExecutor()
    report = _make_optimizer(executor).analyze()

    assert isinstance(report, OptimizationReport)
    assert report.target_label == "localhost"
    assert report.total_plans > 0
    # Nothing should be applied yet.
    assert report.applied == []
    assert len(report.pending_approval) == report.total_plans
    # No mutating commands should have run.
    mutating = [c for c in executor.commands if c[0] not in ("test", "nginx", "systemctl", "sh")]
    assert mutating == []


def test_plan_categories_and_impact_levels() -> None:
    executor = _OptimizerExecutor()
    report = _make_optimizer(executor).analyze()

    categories = {p.category for p in report.plans}
    expected = {
        "application", "php_fpm", "redis", "database", "web_server", "frontend", "queue"
    }
    assert categories == expected

    impacts = {p.estimated_impact for p in report.plans}
    assert impacts <= {"low", "medium", "high"}
    # At least one high-impact plan should exist (PHP-FPM or queue).
    high_impact = [p for p in report.plans if p.estimated_impact == "high"]
    assert len(high_impact) >= 1

    # All plans must be reversible and have apply/validate callables.
    for plan in report.plans:
        assert plan.reversible is True
        assert callable(plan.apply)
        assert callable(plan.validate)
        assert plan.preview_payload


def test_php_fpm_plan_values_are_deterministic() -> None:
    executor = _OptimizerExecutor()
    report = _make_optimizer(executor).analyze()

    fpm_plan = next(p for p in report.plans if p.action_id == "php_fpm_pool_tuning")
    payload = fpm_plan.preview_payload
    assert payload["pool_name"] == "paymenter"
    assert payload["pm_mode"] in ("dynamic", "ondemand")
    assert isinstance(payload["max_children"], int)
    assert 2 <= payload["max_children"] <= 64
    assert payload["fpm_socket"] == "/run/php/php8.3-fpm.sock"
    assert payload["web_user"] == "www-data"


def test_redis_plan_values() -> None:
    executor = _OptimizerExecutor()
    report = _make_optimizer(executor).analyze()

    redis_plan = next(p for p in report.plans if p.action_id == "redis_cache_tuning")
    payload = redis_plan.preview_payload
    assert isinstance(payload["maxmemory_mb"], int)
    assert payload["maxmemory_mb"] >= 64
    assert payload["eviction_policy"] == "allkeys-lru"
    assert payload["persistence"] == "RDB"


def test_apply_plan_marks_applied_and_runs_commands() -> None:
    executor = _OptimizerExecutor(writable=True)
    executor.existing_files = {
        "/var/www/paymenter/bootstrap/cache/config.php",
        "/var/www/paymenter/bootstrap/cache/routes.php",
        "/var/www/paymenter/bootstrap/cache/views.php",
    }
    optimizer = _make_optimizer(executor)
    report = optimizer.analyze()

    # Apply Laravel caching (writes nothing, just runs artisan commands).
    optimizer.apply_plan(report, "laravel_config_cache")
    assert "laravel_config_cache" in report.applied
    artisan_cmds = [c for c in executor.commands if "artisan" in " ".join(c)]
    assert any("config:cache" in " ".join(c) for c in artisan_cmds)
    assert any("route:cache" in " ".join(c) for c in artisan_cmds)
    assert any("view:cache" in " ".join(c) for c in artisan_cmds)


def test_apply_plan_validation_failure() -> None:
    executor = _OptimizerExecutor(existing_files=set(), writable=True)  # no cache files present
    optimizer = _make_optimizer(executor)
    report = optimizer.analyze()

    with pytest.raises(PaymenterOptimizationError):
        optimizer.apply_plan(report, "laravel_config_cache")
    assert "laravel_config_cache" not in report.applied


def test_apply_all_applies_pending_plans() -> None:
    executor = _OptimizerExecutor(writable=True)
    executor.existing_files = {
        "/var/www/paymenter/bootstrap/cache/config.php",
        "/var/www/paymenter/bootstrap/cache/routes.php",
        "/var/www/paymenter/bootstrap/cache/views.php",
    }
    optimizer = _make_optimizer(executor)
    report = optimizer.analyze()

    count = optimizer.apply_all(report)
    applied_ids = set(report.applied)
    # At least some plans should apply (those whose validate passes).
    assert count > 0 or len(applied_ids) > 0


def test_unknown_action_raises() -> None:
    executor = _OptimizerExecutor()
    optimizer = _make_optimizer(executor)
    report = optimizer.analyze()

    with pytest.raises(PaymenterOptimizationError, match="Unknown optimization action"):
        optimizer.apply_plan(report, "nonexistent_action")


def test_report_is_json_serializable() -> None:
    executor = _OptimizerExecutor()
    report = _make_optimizer(executor).analyze()

    payload = {
        "target_label": report.target_label,
        "paymenter_version": report.paymenter_version,
        "hardware_score": report.hardware_score,
        "total_plans": report.total_plans,
        "applied": report.applied,
        "skipped": report.skipped,
        "benchmarks_before": report.benchmarks_before,
    }
    import json as _json
    _json.dumps(payload)  # must not raise


def test_optimizer_summary_reuses_gen2() -> None:
    executor = _OptimizerExecutor()
    optimizer = _make_optimizer(executor)
    summary = optimizer.summary()

    assert "hardware_score" in summary
    assert "hardware" in summary
    assert "quotas" in summary
    assert "max_concurrent_tasks" in summary["quotas"]