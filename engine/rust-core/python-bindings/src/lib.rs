//! Python bindings for Hosting Deployer Rust core.
//!
//! Exposes the high-performance scanner, hardware detector and concurrency
//! primitives (task pool, DAG step scheduler, resource limiter, monitor) to
//! Python. Blocking Rust async calls are driven by a private Tokio runtime.
//!
//! `clippy::useless_conversion` fires on PyO3's `PyResult` return type
//! conversion inside `#[pymethods]`; it is a macro false positive.
#![allow(clippy::useless_conversion)]

use hosting_deployer_concurrent::{
    cache::{AsyncCache, CacheConfig as AsyncCacheConfig},
    limiter::{ConcurrencyLimiter, ResourceQuota, ResourceUsage, SemaphorePermit},
    monitor::{Bottleneck, BottleneckReport, MonitorConfig, ResourceMonitor, ResourceSnapshot},
    scheduler::{
        ExecutionResult, ResourceCost, ResourceCost as SchedResourceCost, StepExecutor, StepNode,
        StepScheduler,
    },
    task_pool::{TaskPool, TaskPriority},
};
use hosting_deployer_hardware::{CapabilityAnalysis, HardwareDetector, HardwareReport};
use hosting_deployer_scanner::{
    cache::CacheConfig as ScannerCacheConfig, cache::ProbeCache as ScannerProbeCache,
    CompatibilityCheck, CompatibilityReport, ProbeResult, ScannerRunner, SystemScanReport,
};
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use std::sync::Arc;

fn err<E: std::fmt::Display>(e: E) -> PyErr {
    PyRuntimeError::new_err(e.to_string())
}

#[pymodule]
fn hosting_deployer_rust(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PyScannerRunner>()?;
    m.add_class::<PyProbeCache>()?;
    m.add_class::<PyHardwareDetector>()?;
    m.add_class::<PyTaskPool>()?;
    m.add_class::<PyStepScheduler>()?;
    m.add_class::<PyConcurrencyLimiter>()?;
    m.add_class::<PyResourceMonitor>()?;
    m.add_class::<PyResourceSnapshot>()?;
    m.add_class::<PyBottleneckReport>()?;
    m.add_class::<PyBottleneck>()?;
    m.add_class::<PyAsyncCache>()?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}

// ---------------------------------------------------------------------------
// Scanner
// ---------------------------------------------------------------------------

/// High-performance parallel system scanner with TTL/LRU probe caching.
#[pyclass]
struct PyScannerRunner {
    rt: tokio::runtime::Runtime,
    runner: ScannerRunner,
}

#[pymethods]
impl PyScannerRunner {
    #[new]
    #[pyo3(signature = (max_concurrent_probes=8, cache_ttl_seconds=None))]
    fn new(max_concurrent_probes: usize, cache_ttl_seconds: Option<u64>) -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        let cache_config = ScannerCacheConfig {
            max_entries: 1000,
            default_ttl_seconds: cache_ttl_seconds.unwrap_or(300),
            cleanup_interval_seconds: 60,
            persist_path: None,
        };
        let _guard = rt.enter();
        let runner = ScannerRunner::new(cache_config, max_concurrent_probes.max(1));
        Ok(Self { rt, runner })
    }

    fn scan(&self, py: Python<'_>, target_label: String) -> PyResult<PySystemScanReport> {
        let report = py
            .allow_threads(|| self.rt.block_on(self.runner.scan(target_label)))
            .map_err(err)?;
        Ok(PySystemScanReport::from(report))
    }

    fn evaluate_compatibility(
        &self,
        report: &PySystemScanReport,
        product: String,
        mode: String,
    ) -> PyResult<PyCompatibilityReport> {
        let compat = self
            .runner
            .evaluate_compatibility(&report.inner, &product, &mode);
        Ok(PyCompatibilityReport::from(compat))
    }

    fn load_cache(&self) -> PyResult<()> {
        self.rt.block_on(self.runner.load_cache()).map_err(err)?;
        Ok(())
    }

    fn persist_cache(&self) -> PyResult<()> {
        self.rt.block_on(self.runner.persist_cache()).map_err(err)?;
        Ok(())
    }

    /// Number of cached probe results currently held.
    fn cache_entries(&self) -> usize {
        self.runner.cache_entries()
    }

    /// Return cache counters as `(entries, max_entries)`.
    fn cache_stats(&self) -> (usize, usize) {
        let stats = self.runner.cache_stats();
        (stats.entries, stats.max_entries)
    }

    fn clear_cache(&self) {
        self.runner.clear_cache();
    }
}

/// Python-visible snapshot of a system scan.
#[pyclass]
struct PySystemScanReport {
    inner: SystemScanReport,
}

impl From<SystemScanReport> for PySystemScanReport {
    fn from(inner: SystemScanReport) -> Self {
        Self { inner }
    }
}

#[pymethods]
impl PySystemScanReport {
    #[getter]
    fn target_label(&self) -> String {
        self.inner.target_label.clone()
    }
    #[getter]
    fn os_id(&self) -> String {
        self.inner.os_id.clone()
    }
    #[getter]
    fn os_name(&self) -> String {
        self.inner.os_name.clone()
    }
    #[getter]
    fn os_version(&self) -> String {
        self.inner.os_version.clone()
    }
    #[getter]
    fn os_pretty(&self) -> String {
        self.inner.os_pretty.clone()
    }
    #[getter]
    fn kernel_version(&self) -> String {
        self.inner.kernel_version.clone()
    }
    #[getter]
    fn architecture(&self) -> String {
        self.inner.architecture.clone()
    }
    #[getter]
    fn cpu_model(&self) -> String {
        self.inner.cpu_model.clone()
    }
    #[getter]
    fn cpu_cores(&self) -> u32 {
        self.inner.cpu_cores
    }
    #[getter]
    fn ram_total_mb(&self) -> u64 {
        self.inner.ram_total_mb
    }
    #[getter]
    fn ram_available_mb(&self) -> u64 {
        self.inner.ram_available_mb
    }
    #[getter]
    fn storage_total_gb(&self) -> f64 {
        self.inner.storage_total_gb
    }
    #[getter]
    fn storage_available_gb(&self) -> f64 {
        self.inner.storage_available_gb
    }
    #[getter]
    fn root_filesystem(&self) -> String {
        self.inner.root_filesystem.clone()
    }
    #[getter]
    fn network_interfaces(&self) -> std::collections::HashMap<String, Vec<String>> {
        self.inner.network_interfaces.clone()
    }
    #[getter]
    fn dns_servers(&self) -> Vec<String> {
        self.inner.dns_servers.clone()
    }
    #[getter]
    fn docker_version(&self) -> Option<String> {
        self.inner.docker_version.clone()
    }
    #[getter]
    fn docker_compose_version(&self) -> Option<String> {
        self.inner.docker_compose_version.clone()
    }
    #[getter]
    fn mariadb_version(&self) -> Option<String> {
        self.inner.mariadb_version.clone()
    }
    #[getter]
    fn mysql_version(&self) -> Option<String> {
        self.inner.mysql_version.clone()
    }
    #[getter]
    fn redis_version(&self) -> Option<String> {
        self.inner.redis_version.clone()
    }
    #[getter]
    fn nginx_version(&self) -> Option<String> {
        self.inner.nginx_version.clone()
    }
    #[getter]
    fn php_version(&self) -> Option<String> {
        self.inner.php_version.clone()
    }
    #[getter]
    fn php_extensions(&self) -> Vec<String> {
        self.inner.php_modules.clone()
    }
    #[getter]
    fn virtualization(&self) -> String {
        self.inner.virtualization.clone()
    }
    #[getter]
    fn swap_accounting_enabled(&self) -> Option<bool> {
        self.inner.swap_accounting_enabled
    }
    #[getter]
    fn has_ssh_service(&self) -> bool {
        self.inner.has_ssh_service
    }
    #[getter]
    fn has_admin_privileges(&self) -> bool {
        self.inner.has_admin_privileges
    }
    #[getter]
    fn listening_ports(&self) -> Vec<u16> {
        self.inner.listening_ports.clone()
    }
    #[getter]
    fn running_services(&self) -> Vec<String> {
        self.inner.running_services.clone()
    }
    #[getter]
    fn existing_pterodactyl(&self) -> bool {
        self.inner.existing_pterodactyl
    }
    #[getter]
    fn existing_pterodactyl_panel(&self) -> bool {
        self.inner.existing_pterodactyl
    }
    #[getter]
    fn existing_pterodactyl_v2(&self) -> bool {
        self.inner.existing_pterodactyl_v2
    }
    #[getter]
    fn existing_wings(&self) -> bool {
        self.inner.existing_wings
    }
    #[getter]
    fn existing_paymenter(&self) -> bool {
        self.inner.existing_paymenter
    }
    #[getter]
    fn probe_duration_ms(&self) -> u64 {
        self.inner.probe_duration_ms
    }
    #[getter]
    fn probe_timestamp(&self) -> String {
        self.inner.probe_timestamp.clone()
    }

    /// Serialize the full report as a JSON string.
    fn to_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.inner).map_err(err)
    }
}

/// Reusable TTL/LRU probe cache exposed to Python.
#[pyclass]
struct PyProbeCache {
    rt: tokio::runtime::Runtime,
    inner: ScannerProbeCache,
}

#[pymethods]
impl PyProbeCache {
    #[new]
    #[pyo3(signature = (max_entries=1000, default_ttl_seconds=300, cleanup_interval_seconds=0, persist_path=None))]
    fn new(
        max_entries: usize,
        default_ttl_seconds: u64,
        cleanup_interval_seconds: u64,
        persist_path: Option<String>,
    ) -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        let _guard = rt.enter();
        let inner = ScannerProbeCache::new(ScannerCacheConfig {
            max_entries: max_entries.max(1),
            default_ttl_seconds,
            cleanup_interval_seconds,
            persist_path,
        });
        Ok(Self { rt, inner })
    }

    /// Return the cached probe output, or `None` when missing/expired.
    fn get(&self, key: &str) -> Option<String> {
        self.inner.get(key).map(|probe| probe.output)
    }

    #[pyo3(signature = (key, output, ttl_seconds=None))]
    fn insert(&self, key: String, output: String, ttl_seconds: Option<u64>) {
        let probe = ProbeResult {
            name: key.clone(),
            success: true,
            output,
            error: None,
            duration_ms: 0,
        };
        self.inner.insert(key, probe, ttl_seconds);
    }

    fn invalidate(&self, key: &str) {
        self.inner.invalidate(key);
    }

    fn clear(&self) {
        self.inner.clear();
    }

    /// Return `(entries, max_entries)`.
    fn stats(&self) -> (usize, usize) {
        let stats = self.inner.stats();
        (stats.entries, stats.max_entries)
    }

    fn load_cache(&self) -> PyResult<()> {
        self.rt.block_on(self.inner.load()).map_err(err)
    }

    fn persist_cache(&self) -> PyResult<()> {
        self.rt.block_on(self.inner.persist()).map_err(err)
    }
}

#[pyclass]
struct PyCompatibilityReport {
    inner: CompatibilityReport,
}

impl From<CompatibilityReport> for PyCompatibilityReport {
    fn from(inner: CompatibilityReport) -> Self {
        Self { inner }
    }
}

#[pymethods]
impl PyCompatibilityReport {
    #[getter]
    fn product(&self) -> String {
        self.inner.product.clone()
    }
    #[getter]
    fn mode(&self) -> String {
        self.inner.mode.clone()
    }
    #[getter]
    fn compatible(&self) -> bool {
        self.inner.compatible
    }
    #[getter]
    fn checks(&self) -> Vec<PyCompatibilityCheck> {
        self.inner
            .checks
            .iter()
            .map(PyCompatibilityCheck::from)
            .collect()
    }
    #[getter]
    fn scan_timestamp(&self) -> String {
        self.inner.scan_timestamp.clone()
    }
    fn to_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.inner).map_err(err)
    }
}

#[pyclass]
struct PyCompatibilityCheck {
    inner: CompatibilityCheck,
}

impl From<&CompatibilityCheck> for PyCompatibilityCheck {
    fn from(inner: &CompatibilityCheck) -> Self {
        Self {
            inner: inner.clone(),
        }
    }
}

#[pymethods]
impl PyCompatibilityCheck {
    #[getter]
    fn name(&self) -> String {
        self.inner.name.clone()
    }
    #[getter]
    fn status(&self) -> String {
        format!("{:?}", self.inner.status)
    }
    #[getter]
    fn message(&self) -> String {
        self.inner.message.clone()
    }
    #[getter]
    fn remediation(&self) -> Option<String> {
        self.inner.remediation.clone()
    }
}

// ---------------------------------------------------------------------------
// Hardware
// ---------------------------------------------------------------------------

/// Hardware detector exposing CPU, memory, storage, network, GPU and virt info.
#[pyclass]
struct PyHardwareDetector {
    rt: tokio::runtime::Runtime,
    detector: HardwareDetector,
}

#[pymethods]
impl PyHardwareDetector {
    #[new]
    fn new() -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        Ok(Self {
            rt,
            detector: HardwareDetector::new(),
        })
    }

    fn detect(&mut self, py: Python<'_>) -> PyResult<PyHardwareReport> {
        let report = py
            .allow_threads(|| self.rt.block_on(self.detector.detect()))
            .map_err(err)?;
        Ok(PyHardwareReport::from(report))
    }

    fn analyze_capabilities(&mut self, py: Python<'_>) -> PyResult<PyCapabilityAnalysis> {
        let report = py
            .allow_threads(|| self.rt.block_on(self.detector.detect()))
            .map_err(err)?;
        Ok(PyCapabilityAnalysis::from(report.analyze_capabilities()))
    }
}

#[pyclass]
struct PyHardwareReport {
    inner: HardwareReport,
}

impl From<HardwareReport> for PyHardwareReport {
    fn from(inner: HardwareReport) -> Self {
        Self { inner }
    }
}

#[pymethods]
impl PyHardwareReport {
    #[getter]
    fn cpu_model(&self) -> String {
        self.inner.cpu.model.clone()
    }
    #[getter]
    fn cpu_vendor(&self) -> String {
        self.inner.cpu.vendor.clone()
    }
    #[getter]
    fn cpu_cores(&self) -> u32 {
        self.inner.cpu.cores
    }
    #[getter]
    fn cpu_threads(&self) -> u32 {
        self.inner.cpu.threads
    }
    #[getter]
    fn cpu_architecture(&self) -> String {
        self.inner.cpu.architecture.clone()
    }
    #[getter]
    fn cpu_cache_l1_kb(&self) -> u64 {
        self.inner.cpu.cache_l1_kb
    }
    #[getter]
    fn cpu_cache_l2_kb(&self) -> u64 {
        self.inner.cpu.cache_l2_kb
    }
    #[getter]
    fn cpu_cache_l3_kb(&self) -> u64 {
        self.inner.cpu.cache_l3_kb
    }
    #[getter]
    fn cpu_features(&self) -> Vec<String> {
        self.inner.cpu.features.clone()
    }
    #[getter]
    fn memory_total_gb(&self) -> f64 {
        self.inner.memory.total_bytes as f64 / (1024.0 * 1024.0 * 1024.0)
    }
    #[getter]
    fn memory_available_gb(&self) -> f64 {
        self.inner.memory.available_bytes as f64 / (1024.0 * 1024.0 * 1024.0)
    }
    #[getter]
    fn storage_devices(&self) -> usize {
        self.inner.storage.len()
    }
    #[getter]
    fn network_interfaces(&self) -> usize {
        self.inner.network.len()
    }
    #[getter]
    fn gpu_name(&self) -> Option<String> {
        self.inner.gpu.as_ref().map(|g| g.name.clone())
    }
    #[getter]
    fn virtualization_type(&self) -> Option<String> {
        self.inner.virtualization.hypervisor.clone()
    }
    #[getter]
    fn is_virtual(&self) -> bool {
        self.inner.virtualization.is_virtual
    }
    #[getter]
    fn kvm_supported(&self) -> bool {
        self.inner.virtualization.kvm_supported
    }
    #[getter]
    fn sensors_available(&self) -> bool {
        self.inner.sensors.is_some()
    }
    fn to_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.inner).map_err(err)
    }
}

#[pyclass]
struct PyCapabilityAnalysis {
    inner: CapabilityAnalysis,
}

impl From<CapabilityAnalysis> for PyCapabilityAnalysis {
    fn from(inner: CapabilityAnalysis) -> Self {
        Self { inner }
    }
}

#[pymethods]
impl PyCapabilityAnalysis {
    #[getter]
    fn docker_suitable(&self) -> bool {
        self.inner.docker_suitable
    }
    #[getter]
    fn kvm_supported(&self) -> bool {
        self.inner.kvm_supported
    }
    #[getter]
    fn nested_virt(&self) -> bool {
        self.inner.nested_virt
    }
    #[getter]
    fn recommended_workloads(&self) -> Vec<String> {
        self.inner.recommended_workloads.clone()
    }
    #[getter]
    fn warnings(&self) -> Vec<String> {
        self.inner.warnings.clone()
    }
    #[getter]
    fn score(&self) -> u8 {
        self.inner.score
    }
}

// ---------------------------------------------------------------------------
// Concurrency: task pool
// ---------------------------------------------------------------------------

/// Prioritized async task pool. Python callables are queued and executed by
/// Tokio workers.
#[pyclass]
struct PyTaskPool {
    rt: tokio::runtime::Runtime,
    pool: Option<TaskPool>,
}

#[pymethods]
impl PyTaskPool {
    #[new]
    #[pyo3(signature = (worker_count=4, max_concurrent=8))]
    fn new(worker_count: usize, max_concurrent: usize) -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        let _guard = rt.enter();
        let pool = TaskPool::new(worker_count.max(1), max_concurrent.max(1));
        Ok(Self {
            rt,
            pool: Some(pool),
        })
    }

    /// Queue a Python callable with the given priority ("low", "normal",
    /// "high", "critical"). Returns immediately after enqueueing.
    #[pyo3(signature = (callable, priority="normal"))]
    fn spawn(&self, callable: PyObject, priority: &str) -> PyResult<()> {
        let prio = match priority.to_ascii_lowercase().as_str() {
            "low" => TaskPriority::Low,
            "normal" => TaskPriority::Normal,
            "high" => TaskPriority::High,
            "critical" => TaskPriority::Critical,
            other => return Err(err(format!("Unknown priority: {other}"))),
        };
        let pool = self
            .pool
            .as_ref()
            .ok_or_else(|| err("Task pool has been shut down"))?;
        self.rt
            .block_on(pool.spawn(prio, move || async move {
                Python::with_gil(|py| {
                    if let Err(e) = callable.call0(py) {
                        e.print(py);
                    }
                });
            }))
            .map_err(err)
    }

    fn available_permits(&self) -> usize {
        self.pool
            .as_ref()
            .map(|pool| pool.available_permits())
            .unwrap_or(0)
    }

    fn worker_count(&self) -> usize {
        self.pool
            .as_ref()
            .map(|pool| pool.worker_count())
            .unwrap_or(0)
    }

    /// Drain queued work and stop the worker tasks. Idempotent.
    fn shutdown(&mut self, py: Python<'_>) {
        if let Some(pool) = self.pool.take() {
            py.allow_threads(|| self.rt.block_on(pool.shutdown()));
        }
    }

    fn is_shutdown(&self) -> bool {
        self.pool.is_none()
    }
}

// ---------------------------------------------------------------------------
// Concurrency: DAG step scheduler
// ---------------------------------------------------------------------------

struct PyStepExecutor {
    callable: PyObject,
}

impl StepExecutor for PyStepExecutor {
    fn execute(&self, step: StepNode) -> hosting_deployer_concurrent::Result<ExecutionResult> {
        Python::with_gil(|py| {
            let result = self
                .callable
                .call1(py, (step.id.clone(), step.name.clone()))
                .map_err(|e| {
                    hosting_deployer_concurrent::ConcurrentError::TaskFailed(e.to_string())
                })?;
            let output: Option<String> = result.extract(py).ok();
            Ok(ExecutionResult {
                step_id: step.id,
                step_name: step.name,
                success: true,
                output,
                error: None,
            })
        })
    }
}

#[pyclass]
struct PyStepScheduler {
    rt: tokio::runtime::Runtime,
    inner: StepScheduler,
}

#[pymethods]
impl PyStepScheduler {
    #[new]
    #[pyo3(signature = (max_concurrent=4, cpu_cores=4.0, memory_mb=4096, disk_mb=10240, network_mbps=1000))]
    fn new(
        max_concurrent: usize,
        cpu_cores: f32,
        memory_mb: u64,
        disk_mb: u64,
        network_mbps: u64,
    ) -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        let limits = SchedResourceCost {
            cpu_cores,
            memory_mb,
            disk_mb,
            network_mbps,
        };
        Ok(Self {
            rt,
            inner: StepScheduler::new(max_concurrent.max(1), limits),
        })
    }

    #[pyo3(signature = (step_id, name, dependencies=None, priority="normal", cpu_cores=0.0, memory_mb=0, disk_mb=0, network_mbps=0))]
    #[allow(clippy::too_many_arguments)]
    fn add_step(
        &mut self,
        step_id: String,
        name: String,
        dependencies: Option<Vec<String>>,
        priority: &str,
        cpu_cores: f32,
        memory_mb: u64,
        disk_mb: u64,
        network_mbps: u64,
    ) -> PyResult<()> {
        let prio = match priority.to_ascii_lowercase().as_str() {
            "low" => TaskPriority::Low,
            "normal" => TaskPriority::Normal,
            "high" => TaskPriority::High,
            "critical" => TaskPriority::Critical,
            other => return Err(err(format!("Unknown priority: {other}"))),
        };
        let mut node = StepNode::new(step_id, name)
            .with_priority(prio)
            .with_resource_cost(ResourceCost {
                cpu_cores,
                memory_mb,
                disk_mb,
                network_mbps,
            });
        for dep in dependencies.unwrap_or_default() {
            node = node.with_dependency(dep);
        }
        self.inner.add_step(node).map_err(err)
    }

    fn finalize(&mut self) -> PyResult<()> {
        self.inner.finalize().map_err(err)
    }

    /// Execute the next runnable step using a Python callable
    /// `callable(step_id, step_name)`. Returns None when no step is runnable.
    fn execute_next(
        &mut self,
        py: Python<'_>,
        callable: PyObject,
    ) -> PyResult<Option<(String, bool, Option<String>)>> {
        let executor: Arc<dyn StepExecutor> = Arc::new(PyStepExecutor { callable });
        let result = py
            .allow_threads(|| self.rt.block_on(self.inner.execute_next(executor)))
            .map_err(err)?;
        Ok(result.map(|r| {
            let msg = r.error.or(r.output);
            (r.step_id, r.success, msg)
        }))
    }

    fn is_complete(&self) -> bool {
        self.inner.is_complete()
    }

    fn has_failures(&self) -> bool {
        self.inner.has_failures()
    }

    /// Return scheduler counters as a tuple
    /// (total, pending, running, completed, failed).
    fn status(&self) -> (usize, usize, usize, usize, usize) {
        let s = self.inner.get_status();
        (s.total, s.pending, s.running, s.completed, s.failed)
    }
}

// ---------------------------------------------------------------------------
// Concurrency: resource limiter
// ---------------------------------------------------------------------------

#[pyclass]
struct PySemaphorePermit {
    inner: Option<SemaphorePermit>,
}

#[pymethods]
impl PySemaphorePermit {
    fn release(&mut self) {
        self.inner.take();
    }
}

#[pyclass]
struct PyConcurrencyLimiter {
    rt: tokio::runtime::Runtime,
    inner: ConcurrencyLimiter,
}

#[pymethods]
impl PyConcurrencyLimiter {
    #[new]
    #[pyo3(signature = (default_limit=4, max_cpu_percent=80.0, max_memory_mb=8192, max_concurrent_tasks=4))]
    fn new(
        default_limit: usize,
        max_cpu_percent: f32,
        max_memory_mb: u64,
        max_concurrent_tasks: usize,
    ) -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        let quota = ResourceQuota {
            max_cpu_percent,
            max_memory_mb,
            max_concurrent_tasks,
            ..ResourceQuota::default()
        };
        Ok(Self {
            rt,
            inner: ConcurrencyLimiter::new(default_limit, Some(quota)),
        })
    }

    #[pyo3(signature = (name, limit=None))]
    fn acquire(&self, name: &str, limit: Option<usize>) -> PyResult<PySemaphorePermit> {
        let limit = limit.unwrap_or_else(|| self.inner.default_limit());
        let permit = self
            .rt
            .block_on(self.inner.acquire(name, limit))
            .map_err(err)?;
        Ok(PySemaphorePermit {
            inner: Some(permit),
        })
    }

    #[pyo3(signature = (name, limit=None))]
    fn try_acquire(&self, name: &str, limit: Option<usize>) -> PyResult<Option<PySemaphorePermit>> {
        let limit = limit.unwrap_or_else(|| self.inner.default_limit());
        let permit = self.inner.try_acquire(name, limit).map_err(err)?;
        Ok(permit.map(|p| PySemaphorePermit { inner: Some(p) }))
    }

    fn check_quota(
        &self,
        cpu_percent: f32,
        memory_mb: u64,
        disk_mb: u64,
        active_tasks: usize,
    ) -> PyResult<()> {
        let usage = ResourceUsage {
            cpu_percent,
            memory_mb,
            disk_mb,
            active_tasks,
            ..ResourceUsage::default()
        };
        self.inner.check_quota(&usage).map_err(err)
    }

    fn get_quotas(&self) -> (f32, u64, u64, usize, u64) {
        let q = self.inner.get_quotas();
        (
            q.max_cpu_percent,
            q.max_memory_mb,
            q.max_disk_mb,
            q.max_concurrent_tasks,
            q.max_file_descriptors,
        )
    }
}

// ---------------------------------------------------------------------------
// Concurrency: resource monitor
// ---------------------------------------------------------------------------

#[pyclass]
struct PyResourceMonitor {
    rt: tokio::runtime::Runtime,
    inner: Option<ResourceMonitor>,
}

#[pymethods]
impl PyResourceMonitor {
    #[new]
    #[pyo3(signature = (sample_interval_ms=1000, history_size=300, cpu_threshold_percent=80.0, memory_threshold_percent=85.0))]
    fn new(
        sample_interval_ms: u64,
        history_size: usize,
        cpu_threshold_percent: f32,
        memory_threshold_percent: f32,
    ) -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        let _guard = rt.enter();
        let config = MonitorConfig {
            sample_interval_ms,
            history_size,
            cpu_threshold_percent,
            memory_threshold_percent,
            ..MonitorConfig::default()
        };
        Ok(Self {
            rt,
            inner: Some(ResourceMonitor::new(config)),
        })
    }

    fn start(&mut self) -> PyResult<()> {
        let monitor = self.inner.as_mut().ok_or_else(|| err("Monitor stopped"))?;
        let _guard = self.rt.enter();
        monitor.start();
        Ok(())
    }

    fn stop(&mut self) {
        if let Some(monitor) = self.inner.take() {
            monitor.stop();
        }
    }

    fn is_running(&self) -> bool {
        self.inner
            .as_ref()
            .map(|monitor| monitor.is_running())
            .unwrap_or(false)
    }

    fn get_latest(&self) -> Option<PyResourceSnapshot> {
        self.inner
            .as_ref()
            .and_then(|m| m.get_latest())
            .map(PyResourceSnapshot::from)
    }

    fn get_history(&self) -> Vec<PyResourceSnapshot> {
        self.inner
            .as_ref()
            .map(|m| {
                m.get_history()
                    .into_iter()
                    .map(PyResourceSnapshot::from)
                    .collect()
            })
            .unwrap_or_default()
    }

    fn get_latest_bottleneck(&self) -> Option<PyBottleneckReport> {
        self.inner
            .as_ref()
            .and_then(|m| m.get_latest_bottleneck())
            .map(PyBottleneckReport::from)
    }

    fn get_bottlenecks(&self) -> Vec<PyBottleneckReport> {
        self.inner
            .as_ref()
            .map(|m| {
                m.get_bottlenecks()
                    .into_iter()
                    .map(PyBottleneckReport::from)
                    .collect()
            })
            .unwrap_or_default()
    }
}

#[pyclass]
struct PyResourceSnapshot {
    inner: ResourceSnapshot,
}

impl From<ResourceSnapshot> for PyResourceSnapshot {
    fn from(inner: ResourceSnapshot) -> Self {
        Self { inner }
    }
}

#[pymethods]
impl PyResourceSnapshot {
    #[getter]
    fn timestamp(&self) -> u64 {
        self.inner.timestamp
    }
    #[getter]
    fn cpu_percent(&self) -> f32 {
        self.inner.cpu_percent
    }
    #[getter]
    fn memory_used_mb(&self) -> u64 {
        self.inner.memory_used_mb
    }
    #[getter]
    fn memory_total_mb(&self) -> u64 {
        self.inner.memory_total_mb
    }
    #[getter]
    fn swap_used_mb(&self) -> u64 {
        self.inner.swap_used_mb
    }
    #[getter]
    fn swap_total_mb(&self) -> u64 {
        self.inner.swap_total_mb
    }
    #[getter]
    fn disk_read_mbps(&self) -> f64 {
        self.inner.disk_read_mbps
    }
    #[getter]
    fn disk_write_mbps(&self) -> f64 {
        self.inner.disk_write_mbps
    }
    #[getter]
    fn network_rx_mbps(&self) -> f64 {
        self.inner.network_rx_mbps
    }
    #[getter]
    fn network_tx_mbps(&self) -> f64 {
        self.inner.network_tx_mbps
    }
    #[getter]
    fn load_average(&self) -> (f64, f64, f64) {
        (
            self.inner.load_average[0],
            self.inner.load_average[1],
            self.inner.load_average[2],
        )
    }
    #[getter]
    fn active_tasks(&self) -> usize {
        self.inner.active_tasks
    }
    #[getter]
    fn open_files(&self) -> u64 {
        self.inner.open_files
    }
    fn to_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.inner).map_err(err)
    }
}

#[pyclass]
struct PyBottleneck {
    inner: Bottleneck,
}

impl From<Bottleneck> for PyBottleneck {
    fn from(inner: Bottleneck) -> Self {
        Self { inner }
    }
}

#[pymethods]
impl PyBottleneck {
    #[getter]
    fn resource(&self) -> String {
        self.inner.resource.clone()
    }
    #[getter]
    fn severity(&self) -> String {
        format!("{:?}", self.inner.severity).to_lowercase()
    }
    #[getter]
    fn current_value(&self) -> f64 {
        self.inner.current_value
    }
    #[getter]
    fn threshold(&self) -> f64 {
        self.inner.threshold
    }
    #[getter]
    fn description(&self) -> String {
        self.inner.description.clone()
    }
    #[getter]
    fn recommendation(&self) -> String {
        self.inner.recommendation.clone()
    }
}

#[pyclass]
struct PyBottleneckReport {
    inner: BottleneckReport,
}

impl From<BottleneckReport> for PyBottleneckReport {
    fn from(inner: BottleneckReport) -> Self {
        Self { inner }
    }
}

#[pymethods]
impl PyBottleneckReport {
    #[getter]
    fn timestamp(&self) -> u64 {
        self.inner.timestamp
    }
    #[getter]
    fn overall_score(&self) -> u8 {
        self.inner.overall_score
    }
    #[getter]
    fn bottleneck_count(&self) -> usize {
        self.inner.bottlenecks.len()
    }
    #[getter]
    fn bottlenecks(&self) -> Vec<PyBottleneck> {
        self.inner
            .bottlenecks
            .iter()
            .cloned()
            .map(PyBottleneck::from)
            .collect()
    }
    fn to_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.inner).map_err(err)
    }
}

// ---------------------------------------------------------------------------
// Concurrency: async TTL cache
// ---------------------------------------------------------------------------

/// String-keyed/string-valued async cache with TTL and LRU eviction.
#[pyclass]
struct PyAsyncCache {
    rt: tokio::runtime::Runtime,
    inner: AsyncCache<String, String>,
}

#[pymethods]
impl PyAsyncCache {
    #[new]
    #[pyo3(signature = (max_entries=10000, default_ttl_seconds=300, cleanup_interval_seconds=0, persist_path=None))]
    fn new(
        max_entries: usize,
        default_ttl_seconds: u64,
        cleanup_interval_seconds: u64,
        persist_path: Option<String>,
    ) -> PyResult<Self> {
        let rt = tokio::runtime::Runtime::new().map_err(err)?;
        let _guard = rt.enter();
        let inner = AsyncCache::new(AsyncCacheConfig {
            max_entries: max_entries.max(1),
            default_ttl_seconds,
            cleanup_interval_seconds,
            persist_path,
        });
        Ok(Self { rt, inner })
    }

    fn get(&self, key: String) -> Option<String> {
        self.rt.block_on(self.inner.get(&key))
    }

    #[pyo3(signature = (key, value, ttl_seconds=None))]
    fn insert(&self, key: String, value: String, ttl_seconds: Option<u64>) {
        self.rt.block_on(self.inner.insert(key, value, ttl_seconds));
    }

    fn remove(&self, key: String) -> Option<String> {
        self.rt.block_on(self.inner.remove(&key))
    }

    fn clear(&self) {
        self.rt.block_on(self.inner.clear());
    }

    fn len(&self) -> usize {
        self.inner.len()
    }

    fn is_empty(&self) -> bool {
        self.inner.is_empty()
    }

    /// Return `(entries, max_entries)`.
    fn stats(&self) -> (usize, usize) {
        let stats = self.rt.block_on(self.inner.stats());
        (stats.entries, stats.max_entries)
    }

    fn load_cache(&self) -> PyResult<()> {
        self.rt.block_on(self.inner.load()).map_err(err)
    }

    fn persist_cache(&self) -> PyResult<()> {
        self.rt.block_on(self.inner.persist()).map_err(err)
    }
}
