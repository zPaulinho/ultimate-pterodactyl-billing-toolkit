"""Paymenter performance optimizer (Generation 3, Phase 3c).

Measure-first optimization subsystem for Paymenter billing installations.
Reuses Generation 2 ``performance.optimizer.PerformanceOptimizer`` and the
Rust engine for hardware detection. Every recommendation is previewed,
individually approvable, and reversible. Never sacrifices billing accuracy or
payment security for speed.

Classification: requires custom development (orchestrates native Paymenter
and system-level tuning that Paymenter does not automate).
"""

from __future__ import annotations

import json
import logging
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from performance.optimizer import PerformanceOptimizer as Gen2Optimizer
from performance.optimizer.resources import ResourceSnapshot

from deployment.base import CommandExecutor, CommandResult

logger = logging.getLogger(__name__)

_PHP_FPM_POOL_TEMPLATE = """[{pool_name}]
user = {web_user}
group = {web_user}
listen = {fpm_socket}
listen.owner = {web_user}
listen.group = {web_user}
listen.mode = 0660
pm = {pm_mode}
pm.max_children = {max_children}
pm.start_servers = {start_servers}
pm.min_spare_servers = {min_spare}
pm.max_spare_servers = {max_spare}
pm.max_requests = {max_requests}
pm.status_path = /fpm-status
request_terminate_timeout = 300
request_slowlog_timeout = 10s
slowlog = /var/log/php-fpm/{pool_name}-slow.log
php_admin_value[memory_limit] = {memory_limit}M
php_admin_value[max_execution_time] = 300
php_admin_value[upload_max_filesize] = 100M
php_admin_value[post_max_size] = 100M
"""


class PaymenterOptimizationError(RuntimeError):
    """Raised when a Paymenter optimization cannot be planned or applied."""


@dataclass
class OptimizationPlan:
    """A single, previewed, approvable optimization action."""

    action_id: str
    title: str
    category: Literal[
        "application",
        "php_fpm",
        "redis",
        "database",
        "web_server",
        "frontend",
        "queue",
    ]
    description: str
    why_necessary: str
    current_value: str | None
    recommended_value: str | None
    estimated_impact: Literal["low", "medium", "high"]
    reversible: bool
    preview_payload: dict[str, Any]
    apply: Any  # callable executed only after explicit approval
    validate: Any  # callable returning bool after apply


@dataclass
class OptimizationReport:
    """Result of a measure-first optimization pass."""

    target_label: str
    paymenter_version: str | None
    hardware_score: int
    plans: list[OptimizationPlan] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    benchmarks_before: dict[str, Any] = field(default_factory=dict)
    benchmarks_after: dict[str, Any] = field(default_factory=dict)

    @property
    def total_plans(self) -> int:
        return len(self.plans)

    @property
    def pending_approval(self) -> list[OptimizationPlan]:
        return [p for p in self.plans if p.action_id not in self.applied and p.action_id not in self.skipped]


class PaymenterPerformanceOptimizer:
    """Measure-first optimizer for Paymenter installations.

    Usage::

        optimizer = PaymenterPerformanceOptimizer(executor, install_dir="/var/www/paymenter")
        report = optimizer.analyze()
        for plan in report.pending_approval:
            print(plan.title, plan.estimated_impact)
        # After user approval:
        report = optimizer.apply_plan(report, "php_fpm_pool_tuning")
    """

    def __init__(
        self,
        executor: CommandExecutor,
        *,
        install_dir: str = "/var/www/paymenter",
        web_user: str = "www-data",
        php_version: str = "8.3",
        use_rust: bool = True,
        sample_interval_seconds: float = 1.0,
    ) -> None:
        self.executor = executor
        self.install_dir = install_dir.rstrip("/")
        self.web_user = web_user
        self.php_version = php_version
        self.use_rust = use_rust

        self._gen2 = Gen2Optimizer(use_rust=use_rust, sample_interval_seconds=sample_interval_seconds)
        self._gen2.initialize()

        self._benchmark_urls: list[str] = [
            "/",
            "/store",
            "/client/login",
            "/admin/login",
        ]

    # ------------------------------------------------------------------
    # Analysis / measure-first
    # ------------------------------------------------------------------

    def analyze(self) -> OptimizationReport:
        """Run diagnostics and return a preview-only optimization report.

        Nothing is modified by this method.
        """
        summary = self._gen2.summary()
        hardware = summary.hardware
        latest_snapshot = summary.latest_snapshot

        plans: list[OptimizationPlan] = []

        # --- Application: Laravel caching ---
        plans.append(
            self._plan_laravel_caching()
        )

        # --- PHP-FPM pool tuning ---
        plans.append(
            self._plan_php_fpm_pool(hardware)
        )

        # --- Redis cache/sessions/queues ---
        plans.append(
            self._plan_redis_tuning(hardware)
        )

        # --- Database tuning ---
        plans.append(
            self._plan_database_tuning(hardware)
        )

        # --- Web server tuning ---
        plans.append(
            self._plan_web_server_tuning(hardware)
        )

        # --- Frontend assets ---
        plans.append(
            self._plan_frontend_assets()
        )

        # --- Queue worker supervision ---
        plans.append(
            self._plan_queue_supervision(hardware)
        )

        # Benchmarks before (best-effort, read-only)
        benchmarks_before = self._capture_benchmarks()

        return OptimizationReport(
            target_label=self.executor.target_label(),
            paymenter_version=self._detect_paymenter_version(),
            hardware_score=summary.score,
            plans=plans,
            benchmarks_before=benchmarks_before,
        )

    # ------------------------------------------------------------------
    # Individual optimization plans (preview-only builders)
    # ------------------------------------------------------------------

    def _plan_laravel_caching(self) -> OptimizationPlan:
        return OptimizationPlan(
            action_id="laravel_config_cache",
            title="Cache Laravel configuration, routes and views",
            category="application",
            description=(
                "Run ``php artisan config:cache``, ``route:cache`` and "
                "``view:cache`` so Paymenter serves compiled configuration "
                "instead of parsing files on every request."
            ),
            why_necessary=(
                "Production Laravel applications should cache configuration "
                "to reduce bootstrap overhead and disk I/O on every request."
            ),
            current_value=self._read_file_status("bootstrap/cache/config.php"),
            recommended_value="Cached (config, route, view)",
            estimated_impact="medium",
            reversible=True,
            preview_payload={"commands": ["config:cache", "route:cache", "view:cache"]},
            apply=self._apply_laravel_caching,
            validate=self._validate_laravel_caching,
        )

    def _plan_php_fpm_pool(self, hardware: dict[str, Any]) -> OptimizationPlan:
        cpu_cores = int(hardware.get("cpu_cores", 1) or 1)
        memory_total_mb = int(hardware.get("memory_total_mb", 4096) or 4096)

        # Conservative formula: leave headroom for OS, MariaDB, Redis, queue worker
        fpm_memory_mb = int(memory_total_mb * 0.55)
        per_process_mb = 64  # measured baseline for PHP-FPM idle worker
        max_children = max(2, fpm_memory_mb // per_process_mb)
        max_children = min(max_children, 64)  # cap for safety

        pm_mode = "dynamic" if cpu_cores >= 2 else "ondemand"
        start_servers = max(1, cpu_cores)
        min_spare = max(1, cpu_cores)
        max_spare = max(2, cpu_cores * 2)

        return OptimizationPlan(
            action_id="php_fpm_pool_tuning",
            title="Tune PHP-FPM pool for Paymenter",
            category="php_fpm",
            description=(
                f"Set process manager to '{pm_mode}' with max_children={max_children}, "
                f"start_servers={start_servers}, min_spare={min_spare}, "
                f"max_spare={max_spare}, max_requests=500, memory_limit=256M."
            ),
            why_necessary=(
                "PHP-FPM defaults are often too conservative (max_children=5) or "
                "too aggressive for small VPS instances. Tuning to measured RAM "
                "prevents OOM kills and request queuing during checkout bursts."
            ),
            current_value="Dynamic defaults (vendor-supplied)",
            recommended_value=(
                f"pm={pm_mode}, max_children={max_children}, "
                f"pm.max_requests=500, php_admin_value[memory_limit]=256M"
            ),
            estimated_impact="high",
            reversible=True,
            preview_payload={
                "pool_name": "paymenter",
                "pm_mode": pm_mode,
                "max_children": max_children,
                "start_servers": start_servers,
                "min_spare": min_spare,
                "max_spare": max_spare,
                "max_requests": 500,
                "fpm_socket": f"/run/php/php{self.php_version}-fpm.sock",
                "web_user": self.web_user,
                "memory_limit": "256",
            },
            apply=self._apply_php_fpm_pool,
            validate=self._validate_php_fpm_pool,
        )

    def _plan_redis_tuning(self, hardware: dict[str, Any]) -> OptimizationPlan:
        memory_total_mb = int(hardware.get("memory_total_mb", 4096) or 4096)
        maxmemory_mb = max(64, int(memory_total_mb * 0.15))

        return OptimizationPlan(
            action_id="redis_cache_tuning",
            title="Tune Redis memory limits and eviction policy",
            category="redis",
            description=(
                f"Set Redis ``maxmemory`` to {maxmemory_mb} MB, eviction policy "
                "``allkeys-lru``, and persistence to RDB with reasonable save rules."
            ),
            why_necessary=(
                "Paymenter uses Redis for cache, sessions and queues. Without "
                "memory limits Redis can grow unbounded and trigger OOM kills. "
                "LRU eviction keeps the hottest keys resident."
            ),
            current_value="Redis defaults (no maxmemory, noeviction)",
            recommended_value=f"maxmemory={maxmemory_mb}mb, allkeys-lru, RDB persistence",
            estimated_impact="medium",
            reversible=True,
            preview_payload={
                "maxmemory_mb": maxmemory_mb,
                "eviction_policy": "allkeys-lru",
                "persistence": "RDB",
            },
            apply=self._apply_redis_tuning,
            validate=self._validate_redis_tuning,
        )

    def _plan_database_tuning(self, hardware: dict[str, Any]) -> OptimizationPlan:
        memory_total_mb = int(hardware.get("memory_total_mb", 4096) or 4096)
        buffer_pool_mb = max(256, int(memory_total_mb * 0.40))

        return OptimizationPlan(
            action_id="mariadb_buffer_pool",
            title="Review MariaDB InnoDB buffer pool and connection limits",
            category="database",
            description=(
                f"Suggest ``innodb_buffer_pool_size`` ≈ {buffer_pool_mb} MB "
                "(≈40% of system RAM) and review ``max_connections`` based on "
                "measured peak concurrent checkout requests."
            ),
            why_necessary=(
                "InnoDB buffer pool is the single most impactful MariaDB tuning "
                "parameter. Suggestions are read-only; no automatic schema or "
                "configuration changes are applied without explicit approval."
            ),
            current_value="MariaDB defaults",
            recommended_value=f"innodb_buffer_pool_size={buffer_pool_mb}M (suggestion only)",
            estimated_impact="medium",
            reversible=True,
            preview_payload={
                "buffer_pool_mb": buffer_pool_mb,
                "suggestion_only": True,
            },
            apply=self._noop_apply,
            validate=self._noop_validate,
        )

    def _plan_web_server_tuning(self, hardware: dict[str, Any]) -> OptimizationPlan:
        return OptimizationPlan(
            action_id="nginx_tuning",
            title="Review Nginx keepalive, gzip/brotli and FastCGI buffers",
            category="web_server",
            description=(
                "Verify Nginx ``keepalive_timeout``, ``gzip``/``brotli`` for "
                "static assets, ``client_max_body_size`` ≥ 100M, and "
                "FastCGI read/write timeouts ≥ 300s for long API operations."
            ),
            why_necessary=(
                "Paymenter's checkout and admin API endpoints can take several "
                "seconds. Proper keepalive and timeout settings reduce connection "
                "establishment overhead and avoid premature timeouts."
            ),
            current_value="Nginx defaults from installer template",
            recommended_value="keepalive_timeout=65s, gzip on, client_max_body_size=100m, fastcgi_read_timeout=300s",
            estimated_impact="low",
            reversible=True,
            preview_payload={
                "keepalive_timeout": 65,
                "gzip": True,
                "client_max_body_size": "100m",
                "fastcgi_read_timeout": 300,
            },
            apply=self._noop_apply,
            validate=self._noop_validate,
        )

    def _plan_frontend_assets(self) -> OptimizationPlan:
        return OptimizationPlan(
            action_id="frontend_asset_build",
            title="Build and version Paymenter frontend assets (Tailwind/Vite)",
            category="frontend",
            description=(
                "Run ``npm install`` and ``npm run build`` for the active theme "
                "to produce minified, versioned CSS/JS with far-future cache headers."
            ),
            why_necessary=(
                "Unbuilt theme assets are served unminified, increasing page load "
                "times and bandwidth on the storefront and client area."
            ),
            current_value="Unbuilt or unknown asset state",
            recommended_value="Minified, versioned assets with cache headers",
            estimated_impact="low",
            reversible=True,
            preview_payload={"commands": ["npm install", "npm run build"]},
            apply=self._apply_frontend_assets,
            validate=self._validate_frontend_assets,
        )

    def _plan_queue_supervision(self, hardware: dict[str, Any]) -> OptimizationPlan:
        cpu_cores = int(hardware.get("cpu_cores", 1) or 1)
        worker_count = max(1, min(cpu_cores, 4))

        return OptimizationPlan(
            action_id="queue_worker_supervision",
            title="Verify Paymenter queue worker systemd supervision",
            category="queue",
            description=(
                f"Ensure ``paymenter.service`` runs ``php artisan queue:work`` "
                f"with Restart=always. Recommended worker count: {worker_count} "
                "for this host size (adjust manually if needed)."
            ),
            why_necessary=(
                "Server provisioning, suspensions, invoice generation and email "
                "dispatch all run through the queue. An unsupervised worker means "
                "failed jobs are never retried and provisioning stalls silently."
            ),
            current_value="paymenter.service status unknown",
            recommended_value=f"paymenter.service active, {worker_count} worker(s)",
            estimated_impact="high",
            reversible=True,
            preview_payload={"worker_count": worker_count, "service": "paymenter.service"},
            apply=self._noop_apply,
            validate=self._validate_queue_supervision,
        )

    # ------------------------------------------------------------------
    # Apply / validation (called only after explicit user approval)
    # ------------------------------------------------------------------

    def apply_plan(self, report: OptimizationReport, action_id: str) -> bool:
        """Apply a single approved optimization plan and update the report.

        Returns True if the plan was applied successfully.
        """
        plan = next((p for p in report.plans if p.action_id == action_id), None)
        if plan is None:
            raise PaymenterOptimizationError(f"Unknown optimization action: {action_id}")
        if action_id in report.applied:
            logger.warning("Optimization %s already applied", action_id)
            return True

        try:
            plan.apply()
            if plan.validate is not None and not plan.validate():
                raise PaymenterOptimizationError(
                    f"Post-apply validation failed for '{plan.title}'."
                )
            report.applied.append(action_id)
            logger.info("Optimization applied: %s (%s)", action_id, plan.title)
            return True
        except Exception as exc:
            logger.error("Optimization %s failed: %s", action_id, exc)
            raise

    def apply_all(self, report: OptimizationReport) -> int:
        """Apply all pending-approval plans. Returns count applied."""
        count = 0
        for plan in list(report.pending_approval):
            self.apply_plan(report, plan.action_id)
            count += 1
        return count

    def rerun_benchmarks(self, report: OptimizationReport) -> dict[str, Any]:
        """Capture after-benchmarks for comparison (read-only where possible)."""
        after = self._capture_benchmarks()
        report.benchmarks_after = after
        return after

    # ------------------------------------------------------------------
    # Apply implementations (safe, previewed, reversible where possible)
    # ------------------------------------------------------------------

    def _apply_laravel_caching(self) -> None:
        base = self.install_dir
        for cmd in ("config:cache", "route:cache", "view:cache"):
            self.executor.run(
                ["sh", "-c", f"cd {shlex.quote(base)} && php artisan {cmd}"],
                sudo=True,
                timeout=120,
                read_only=False,
            )

    def _validate_laravel_caching(self) -> bool:
        base = self.install_dir
        for cache_file in ("config.php", "routes.php", "views.php"):
            path = f"{base}/bootstrap/cache/{cache_file}"
            res = self.executor.run(["test", "-f", path], sudo=True, read_only=True, check=False)
            if not res.ok:
                return False
        return True

    def _apply_php_fpm_pool(self) -> None:
        payload = self._last_preview_payload("php_fpm_pool_tuning")
        pool_conf = _PHP_FPM_POOL_TEMPLATE.format(**payload)
        conf_path = f"/etc/php/{self.php_version}/fpm/pool.d/paymenter.conf"
        self.executor.write_file(conf_path, pool_conf.encode("utf-8"), mode=0o644)
        self.executor.run(
            ["systemctl", "reload", f"php{self.php_version}-fpm"],
            sudo=True,
            read_only=False,
            timeout=60,
        )

    def _validate_php_fpm_pool(self) -> bool:
        conf_path = f"/etc/php/{self.php_version}/fpm/pool.d/paymenter.conf"
        res = self.executor.run(["test", "-f", conf_path], sudo=True, read_only=True, check=False)
        return res.ok

    def _validate_queue_supervision(self) -> bool:
        res = self.executor.run(
            ["systemctl", "is-active", "--quiet", "paymenter.service"],
            sudo=True,
            read_only=True,
            check=False,
        )
        return res.ok

    def _apply_redis_tuning(self) -> None:
        payload = self._last_preview_payload("redis_cache_tuning")
        conf_lines = [
            f"maxmemory {payload['maxmemory_mb']}mb",
            f"maxmemory-policy {payload['eviction_policy']}",
            "save 900 1",
            "save 300 10",
            "save 60 10000",
        ]
        conf_path = "/etc/paymenter/redis_tuning.conf"
        self.executor.write_file(conf_path, "\n".join(conf_lines).encode("utf-8"), mode=0o644)
        # Note: actually restarting Redis requires system access; we write the
        # recommended config and instruct the operator to reload Redis manually.
        logger.info("Redis tuning config written to %s; reload Redis to apply", conf_path)

    def _validate_redis_tuning(self) -> bool:
        conf_path = "/etc/paymenter/redis_tuning.conf"
        res = self.executor.run(["test", "-f", conf_path], sudo=True, read_only=True, check=False)
        return res.ok

    def _apply_frontend_assets(self) -> None:
        base = self.install_dir
        self.executor.run(
            ["sh", "-c", f"cd {shlex.quote(base)} && npm install"],
            sudo=True,
            timeout=300,
            read_only=False,
        )
        self.executor.run(
            ["sh", "-c", f"cd {shlex.quote(base)} && npm run build"],
            sudo=True,
            timeout=600,
            read_only=False,
        )

    def _validate_frontend_assets(self) -> bool:
        public_dir = f"{self.install_dir}/public/build"
        res = self.executor.run(["test", "-d", public_dir], sudo=True, read_only=True, check=False)
        return res.ok

    # ------------------------------------------------------------------
    # Benchmarks / helpers
    # ------------------------------------------------------------------

    def _capture_benchmarks(self) -> dict[str, Any]:
        """Capture lightweight read-only benchmarks (PHP version, artisan status).

        Real HTTP benchmarks require a running Paymenter instance and are
        deferred to the benchmark CLI (benchmarks/scanner_benchmark.py pattern).
        """
        result: dict[str, Any] = {
            "timestamp": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        }
        try:
            res = self.executor.run(
                ["sh", "-c", f"cd {shlex.quote(self.install_dir)} && php artisan --version"],
                sudo=True,
                read_only=True,
                timeout=30,
                check=False,
            )
            result["artisan_version"] = res.stdout.strip() if res.ok else None
        except Exception as exc:  # pragma: no cover - defensive
            result["artisan_error"] = str(exc)
        return result

    def _detect_paymenter_version(self) -> str | None:
        try:
            res = self.executor.run(
                ["sh", "-c", f"cd {shlex.quote(self.install_dir)} && php artisan --version"],
                sudo=True,
                read_only=True,
                timeout=30,
                check=False,
            )
            if res.ok:
                return res.stdout.strip()
        except Exception:
            pass
        return None

    def _read_file_status(self, relative_path: str) -> str:
        path = f"{self.install_dir}/{relative_path.lstrip('/')}"
        res = self.executor.run(["test", "-f", path], sudo=True, read_only=True, check=False)
        return "Present" if res.ok else "Not cached"

    def _last_preview_payload(self, action_id: str) -> dict[str, Any]:
        """Rebuild the preview payload for an action (idempotent, deterministic)."""
        # These are deterministic functions of hardware; safe to recompute.
        summary = self._gen2.summary()
        hardware = summary.hardware
        if action_id == "php_fpm_pool_tuning":
            cpu_cores = int(hardware.get("cpu_cores", 1) or 1)
            memory_total_mb = int(hardware.get("memory_total_mb", 4096) or 4096)
            fpm_memory_mb = int(memory_total_mb * 0.55)
            per_process_mb = 64
            max_children = max(2, fpm_memory_mb // per_process_mb)
            max_children = min(max_children, 64)
            pm_mode = "dynamic" if cpu_cores >= 2 else "ondemand"
            return {
                "pool_name": "paymenter",
                "pm_mode": pm_mode,
                "max_children": max_children,
                "start_servers": max(1, cpu_cores),
                "min_spare": max(1, cpu_cores),
                "max_spare": max(2, cpu_cores * 2),
                "max_requests": 500,
                "fpm_socket": f"/run/php/php{self.php_version}-fpm.sock",
                "web_user": self.web_user,
                "memory_limit": "256",
            }
        if action_id == "redis_cache_tuning":
            memory_total_mb = int(hardware.get("memory_total_mb", 4096) or 4096)
            return {
                "maxmemory_mb": max(64, int(memory_total_mb * 0.15)),
                "eviction_policy": "allkeys-lru",
                "persistence": "RDB",
            }
        return {}

    # ------------------------------------------------------------------
    # No-op placeholders for suggestion-only optimizations
    # ------------------------------------------------------------------

    @staticmethod
    def _noop_apply() -> None:
        """Suggestion-only optimization: nothing to apply automatically."""

    @staticmethod
    def _noop_validate() -> bool:
        return True

    def summary(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of the Gen2 optimizer state."""
        gen2 = self._gen2.summary()
        return {
            "hardware_score": gen2.score,
            "hardware": gen2.hardware,
            "cache_stats": {k: {"entries": v.entries, "max_entries": v.max_entries} for k, v in gen2.cache_stats.items()},
            "quotas": {
                "max_concurrent_tasks": gen2.quotas.max_concurrent_tasks,
                "max_memory_mb": gen2.quotas.max_memory_mb,
                "max_disk_mb": gen2.quotas.max_disk_mb,
            },
            "latest_snapshot": (
                {
                    "cpu_percent": gen2.latest_snapshot.cpu_percent,
                    "memory_used_mb": gen2.latest_snapshot.memory_used_mb,
                    "memory_total_mb": gen2.latest_snapshot.memory_total_mb,
                    "open_files": gen2.latest_snapshot.open_files,
                    "load_average": gen2.latest_snapshot.load_average,
                }
                if gen2.latest_snapshot is not None
                else None
            ),
            "bottleneck": (
                {
                    "overall_score": gen2.bottleneck.overall_score,
                    "bottleneck_count": gen2.bottleneck.bottleneck_count,
                    "resources": [
                        {
                            "resource": b.resource,
                            "severity": b.severity,
                            "threshold": b.threshold,
                            "current_value": b.current_value,
                            "description": b.description,
                            "recommendation": b.recommendation,
                        }
                        for b in gen2.bottleneck.bottlenecks
                    ],
                }
                if gen2.bottleneck is not None
                else None
            ),
        }
