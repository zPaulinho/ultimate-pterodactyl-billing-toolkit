//! Scanner runner - orchestrates probes, caching, and compatibility checks.

use super::cache::{CacheConfig, CacheStats, ProbeCache};
use super::models::{
    CompatibilityCheck, CompatibilityReport, CompatibilityStatus, ProbeResult, SystemScanReport,
};
use super::probes;
use crate::Result;
use futures::stream::{self, StreamExt};
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Instant;
use tokio::sync::Semaphore;
use tracing::{info, instrument};

pub struct ScannerRunner {
    cache: Arc<ProbeCache>,
    concurrency_limit: Arc<Semaphore>,
    max_concurrent: usize,
    compatibility_matrix: CompatibilityMatrix,
}

#[derive(Debug, Clone)]
pub struct CompatibilityMatrix {
    pub products: HashMap<String, ProductCompatibility>,
}

#[derive(Debug, Clone)]
pub struct ProductCompatibility {
    pub min_cpu_cores: u32,
    pub min_ram_mb: u64,
    pub min_storage_gb: f64,
    pub required_os: Vec<String>,
    pub required_packages: Vec<String>,
    pub supported_architectures: Vec<String>,
    pub min_kernel_version: Option<String>,
    pub virtualization: Vec<String>,
}

impl Default for CompatibilityMatrix {
    fn default() -> Self {
        let mut products = HashMap::new();

        // Pterodactyl v1
        products.insert(
            "pterodactyl_v1".to_string(),
            ProductCompatibility {
                min_cpu_cores: 2,
                min_ram_mb: 2048,
                min_storage_gb: 20.0,
                required_os: vec![
                    "ubuntu".into(),
                    "debian".into(),
                    "rhel".into(),
                    "rocky".into(),
                    "almalinux".into(),
                ],
                required_packages: vec![
                    "php8.2".into(),
                    "php8.3".into(),
                    "mariadb".into(),
                    "redis".into(),
                    "nginx".into(),
                ],
                supported_architectures: vec!["x86_64".into(), "amd64".into(), "arm64".into()],
                min_kernel_version: Some("5.10".into()),
                virtualization: vec!["kvm".into(), "none".into()],
            },
        );

        // Pterodactyl v2
        products.insert(
            "pterodactyl_v2".to_string(),
            ProductCompatibility {
                min_cpu_cores: 2,
                min_ram_mb: 4096,
                min_storage_gb: 30.0,
                required_os: vec!["ubuntu".into(), "debian".into()],
                required_packages: vec![
                    "php8.3".into(),
                    "php8.4".into(),
                    "mariadb".into(),
                    "redis".into(),
                    "nginx".into(),
                ],
                supported_architectures: vec!["x86_64".into(), "amd64".into(), "arm64".into()],
                min_kernel_version: Some("6.1".into()),
                virtualization: vec!["kvm".into(), "none".into()],
            },
        );

        // Wings
        products.insert(
            "wings".to_string(),
            ProductCompatibility {
                min_cpu_cores: 2,
                min_ram_mb: 1024,
                min_storage_gb: 10.0,
                required_os: vec![
                    "ubuntu".into(),
                    "debian".into(),
                    "rhel".into(),
                    "rocky".into(),
                    "almalinux".into(),
                ],
                required_packages: vec!["docker".into()],
                supported_architectures: vec!["x86_64".into(), "amd64".into(), "arm64".into()],
                min_kernel_version: Some("5.10".into()),
                virtualization: vec!["kvm".into(), "none".into()],
            },
        );

        // Paymenter
        products.insert(
            "paymenter".to_string(),
            ProductCompatibility {
                min_cpu_cores: 2,
                min_ram_mb: 2048,
                min_storage_gb: 20.0,
                required_os: vec![
                    "ubuntu".into(),
                    "debian".into(),
                    "rhel".into(),
                    "rocky".into(),
                    "almalinux".into(),
                ],
                required_packages: vec![
                    "php8.3".into(),
                    "mariadb".into(),
                    "redis".into(),
                    "nginx".into(),
                ],
                supported_architectures: vec!["x86_64".into(), "amd64".into(), "arm64".into()],
                min_kernel_version: Some("5.10".into()),
                virtualization: vec!["kvm".into(), "none".into()],
            },
        );

        Self { products }
    }
}

impl ScannerRunner {
    pub fn new(cache_config: CacheConfig, max_concurrent_probes: usize) -> Self {
        let cache = Arc::new(ProbeCache::new(cache_config));
        let max_concurrent = max_concurrent_probes.max(1);
        Self {
            cache,
            concurrency_limit: Arc::new(Semaphore::new(max_concurrent)),
            max_concurrent,
            compatibility_matrix: CompatibilityMatrix::default(),
        }
    }

    pub async fn load_cache(&self) -> Result<()> {
        self.cache.load().await
    }

    pub async fn persist_cache(&self) -> Result<()> {
        self.cache.persist().await
    }

    /// Number of entries currently held in the probe cache.
    pub fn cache_entries(&self) -> usize {
        self.cache.stats().entries
    }

    /// Snapshot of cache counters.
    pub fn cache_stats(&self) -> CacheStats {
        self.cache.stats()
    }

    /// Remove every cached probe result.
    pub fn clear_cache(&self) {
        self.cache.clear();
    }

    #[instrument(skip(self))]
    pub async fn scan(&self, target_label: String) -> Result<SystemScanReport> {
        let start = Instant::now();
        info!("Starting system scan for {}", target_label);

        let mut report = SystemScanReport::new(target_label);

        // Probe cache check + bounded concurrent execution. Only uncached (or
        // expired) probes are executed; successful results are cached for the
        // configured TTL. Failed probes are never cached so they are retried
        // on the next scan.
        let cache = self.cache.clone();
        let semaphore = self.concurrency_limit.clone();
        let tasks = probes::probe_registry().into_iter().map(|(name, factory)| {
            let cache = cache.clone();
            let semaphore = semaphore.clone();
            async move {
                if let Some(cached) = cache.get(name) {
                    return cached;
                }
                let _permit = semaphore.acquire().await.ok();
                let started = Instant::now();
                let duration_ms = {
                    let result = factory().await;
                    let elapsed = started.elapsed().as_millis() as u64;
                    let probe = match result {
                        Ok(output) => ProbeResult {
                            name: name.to_string(),
                            success: true,
                            output,
                            error: None,
                            duration_ms: elapsed,
                        },
                        Err(error) => ProbeResult {
                            name: name.to_string(),
                            success: false,
                            output: String::new(),
                            error: Some(error.to_string()),
                            duration_ms: elapsed,
                        },
                    };
                    if probe.success {
                        cache.insert(name.to_string(), probe.clone(), None);
                    }
                    probe
                };
                duration_ms
            }
        });

        let mut results: Vec<ProbeResult> = Vec::new();
        {
            let mut stream = stream::iter(tasks).buffer_unordered(self.max_concurrent);
            while let Some(probe) = stream.next().await {
                results.push(probe);
            }
        }

        self.merge_probes(&mut report, results)?;
        finalize_report(&mut report);

        report.probe_duration_ms = start.elapsed().as_millis() as u64;
        info!("Scan completed in {}ms", report.probe_duration_ms);
        Ok(report)
    }

    fn merge_probes(&self, report: &mut SystemScanReport, results: Vec<ProbeResult>) -> Result<()> {
        for probe in results {
            if !probe.success {
                tracing::warn!("Probe {} failed: {:?}", probe.name, probe.error);
                continue;
            }
            match probe.name.as_str() {
                "os_release" => parse_os_release_probe(report, &probe.output),
                "kernel_arch" => parse_kernel_arch_probe(report, &probe.output),
                "cpu" => parse_cpu_probe(report, &probe.output),
                "memory" => parse_memory_probe(report, &probe.output),
                "disk" => parse_disk_probe(report, &probe.output),
                "net_ifaces" => parse_net_ifaces_probe(report, &probe.output),
                "dns" => parse_dns_probe(report, &probe.output),
                "virt" => {
                    let value = probe.output.trim().to_lowercase();
                    report.virtualization = if value.is_empty() {
                        "unknown".to_string()
                    } else {
                        value
                    };
                }
                "cmdline" => {
                    if probe.output.contains("swapaccount=1") {
                        report.swap_accounting_enabled = Some(true);
                    }
                }
                "versions" => parse_versions_probe(report, &probe.output),
                "php_mods" => {
                    if let Some(mods) = parse_string_array(&probe.output) {
                        report.php_modules = mods;
                    }
                }
                "ports" => {
                    if let Ok(ports) = serde_json::from_str::<Vec<u16>>(&probe.output) {
                        let mut ports = ports;
                        ports.sort_unstable();
                        ports.dedup();
                        report.listening_ports = ports;
                    }
                }
                "services" => {
                    if let Some(services) = parse_string_array(&probe.output) {
                        report.running_services = services;
                    }
                }
                "existing_apps" => {
                    if let Some(apps) = parse_string_array(&probe.output) {
                        for app in apps {
                            match app.as_str() {
                                "pterodactyl_v1" => report.existing_pterodactyl = true,
                                "pterodactyl_v2" => report.existing_pterodactyl_v2 = true,
                                "wings" => report.existing_wings = true,
                                "paymenter" => report.existing_paymenter = true,
                                _ => {}
                            }
                        }
                    }
                }
                "privileges" => {
                    if let Ok(value) = serde_json::from_str::<serde_json::Value>(&probe.output) {
                        report.has_admin_privileges = value["is_root"].as_bool().unwrap_or(false);
                    }
                }
                _ => {}
            }
        }
        Ok(())
    }

    pub fn evaluate_compatibility(
        &self,
        report: &SystemScanReport,
        product: &str,
        mode: &str,
    ) -> CompatibilityReport {
        let mut checks = Vec::new();

        if let Some(req) = self.compatibility_matrix.products.get(product) {
            checks.push(CompatibilityCheck {
                name: "CPU Cores".into(),
                status: if report.cpu_cores >= req.min_cpu_cores {
                    CompatibilityStatus::Pass
                } else {
                    CompatibilityStatus::Fail
                },
                message: format!(
                    "{} cores available, {} required",
                    report.cpu_cores, req.min_cpu_cores
                ),
                remediation: if report.cpu_cores < req.min_cpu_cores {
                    Some("Upgrade CPU or choose smaller deployment".into())
                } else {
                    None
                },
            });

            checks.push(CompatibilityCheck {
                name: "RAM".into(),
                status: if report.ram_total_mb >= req.min_ram_mb {
                    CompatibilityStatus::Pass
                } else {
                    CompatibilityStatus::Fail
                },
                message: format!(
                    "{} MB available, {} MB required",
                    report.ram_total_mb, req.min_ram_mb
                ),
                remediation: if report.ram_total_mb < req.min_ram_mb {
                    Some("Add more RAM or use swap".into())
                } else {
                    None
                },
            });

            checks.push(CompatibilityCheck {
                name: "Storage".into(),
                status: if report.storage_available_gb >= req.min_storage_gb {
                    CompatibilityStatus::Pass
                } else {
                    CompatibilityStatus::Fail
                },
                message: format!(
                    "{:.1} GB available, {:.1} GB required",
                    report.storage_available_gb, req.min_storage_gb
                ),
                remediation: if report.storage_available_gb < req.min_storage_gb {
                    Some("Free up disk space".into())
                } else {
                    None
                },
            });

            let os_ok = req
                .required_os
                .iter()
                .any(|os| report.os_id.to_lowercase().contains(os));
            checks.push(CompatibilityCheck {
                name: "Operating System".into(),
                status: if os_ok {
                    CompatibilityStatus::Pass
                } else {
                    CompatibilityStatus::Fail
                },
                message: format!(
                    "OS: {} (supported: {:?})",
                    report.os_pretty, req.required_os
                ),
                remediation: if !os_ok {
                    Some("Use supported OS: Ubuntu 22.04/24.04, Debian 12/13, RHEL 8/9".into())
                } else {
                    None
                },
            });

            let arch_ok = req
                .supported_architectures
                .iter()
                .any(|a| report.architecture.eq_ignore_ascii_case(a));
            checks.push(CompatibilityCheck {
                name: "Architecture".into(),
                status: if arch_ok {
                    CompatibilityStatus::Pass
                } else {
                    CompatibilityStatus::Fail
                },
                message: format!(
                    "Arch: {} (supported: {:?})",
                    report.architecture, req.supported_architectures
                ),
                remediation: if !arch_ok {
                    Some("Use x86_64 or ARM64".into())
                } else {
                    None
                },
            });

            let virt_ok = req
                .virtualization
                .iter()
                .any(|v| report.virtualization.eq_ignore_ascii_case(v));
            checks.push(CompatibilityCheck {
                name: "Virtualization".into(),
                status: if virt_ok {
                    CompatibilityStatus::Pass
                } else {
                    CompatibilityStatus::Warn
                },
                message: format!(
                    "Virtualization: {} (recommended: {:?})",
                    report.virtualization, req.virtualization
                ),
                remediation: if !virt_ok {
                    Some("Use KVM or bare metal for best performance".into())
                } else {
                    None
                },
            });

            if product == "wings" || mode == "docker" {
                let docker_ok = report.docker_version.is_some();
                checks.push(CompatibilityCheck {
                    name: "Docker Engine".into(),
                    status: if docker_ok {
                        CompatibilityStatus::Pass
                    } else {
                        CompatibilityStatus::Fail
                    },
                    message: if docker_ok {
                        "Docker Engine installed".into()
                    } else {
                        "Docker Engine not found".into()
                    },
                    remediation: if !docker_ok {
                        Some("Install Docker Engine".into())
                    } else {
                        None
                    },
                });
            }
        }

        let compatible = checks.iter().all(|c| {
            matches!(
                c.status,
                CompatibilityStatus::Pass | CompatibilityStatus::Warn
            )
        });

        CompatibilityReport {
            product: product.to_string(),
            mode: mode.to_string(),
            compatible,
            checks,
            scan_timestamp: chrono::Utc::now().to_rfc3339(),
        }
    }
}

// ---------------------------------------------------------------------------
// Probe output parsing
// ---------------------------------------------------------------------------

fn parse_os_release_probe(report: &mut SystemScanReport, output: &str) {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(output) else {
        return;
    };
    let id = value["id"].as_str().unwrap_or("").trim().to_lowercase();
    report.os_id = if id.is_empty() {
        "unknown".to_string()
    } else {
        id
    };
    report.os_name = non_empty(value["name"].as_str(), "Unknown");
    report.os_version = value["version"].as_str().unwrap_or("").trim().to_string();
    report.os_pretty = non_empty(value["pretty"].as_str(), report.os_name.as_str());
}

fn parse_kernel_arch_probe(report: &mut SystemScanReport, output: &str) {
    if let Ok(value) = serde_json::from_str::<serde_json::Value>(output) {
        report.kernel_version = value["kernel"].as_str().unwrap_or("").trim().to_string();
        let arch = value["arch"].as_str().unwrap_or("");
        report.architecture = if arch.is_empty() {
            "unknown".to_string()
        } else {
            probes::normalize_arch(arch)
        };
    }
}

fn parse_cpu_probe(report: &mut SystemScanReport, output: &str) {
    if let Ok(value) = serde_json::from_str::<serde_json::Value>(output) {
        report.cpu_model = non_empty(value["model"].as_str(), "Unknown");
        report.cpu_cores = value["cores"].as_u64().unwrap_or(0) as u32;
    }
}

fn parse_memory_probe(report: &mut SystemScanReport, output: &str) {
    if let Ok(value) = serde_json::from_str::<serde_json::Value>(output) {
        report.ram_total_mb = value["total_mb"].as_u64().unwrap_or(0);
        report.ram_available_mb = value["available_mb"].as_u64().unwrap_or(0);
    }
}

fn parse_disk_probe(report: &mut SystemScanReport, output: &str) {
    if let Ok(value) = serde_json::from_str::<serde_json::Value>(output) {
        report.storage_total_gb = value["total_gb"].as_f64().unwrap_or(0.0);
        report.storage_available_gb = value["available_gb"].as_f64().unwrap_or(0.0);
        report.root_filesystem = non_empty(value["root_filesystem"].as_str(), "unknown");
    }
}

fn parse_net_ifaces_probe(report: &mut SystemScanReport, output: &str) {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(output) else {
        return;
    };
    let Some(array) = value.as_array() else {
        return;
    };
    let mut interfaces: HashMap<String, Vec<String>> = HashMap::new();
    for iface in array {
        let Some(name) = iface["ifname"].as_str() else {
            continue;
        };
        if name.is_empty() {
            continue;
        }
        let addrs: Vec<String> = iface["addr_info"]
            .as_array()
            .map(|entries| {
                entries
                    .iter()
                    .filter_map(|entry| entry["local"].as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default();
        interfaces.entry(name.to_string()).or_insert(addrs);
    }
    report.network_interfaces = interfaces;
}

fn parse_dns_probe(report: &mut SystemScanReport, output: &str) {
    for line in output.lines() {
        let line = line.trim();
        if let Some(rest) = line.strip_prefix("nameserver") {
            if let Some(server) = rest.split_whitespace().next() {
                report.dns_servers.push(server.to_string());
            }
        }
    }
}

fn parse_versions_probe(report: &mut SystemScanReport, output: &str) {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(output) else {
        return;
    };
    let get = |key: &str| -> Option<String> {
        value[key]
            .as_str()
            .map(str::trim)
            .filter(|v| !v.is_empty())
            .map(str::to_string)
    };
    report.docker_version = get("docker");
    report.docker_compose_version = get("docker_compose");
    report.mariadb_version = get("mariadb");
    report.mysql_version = get("mysql");
    report.redis_version = get("redis");
    report.nginx_version = get("nginx");
    report.php_version = get("php");
}

fn parse_string_array(output: &str) -> Option<Vec<String>> {
    serde_json::from_str::<Vec<String>>(output).ok()
}

fn non_empty(value: Option<&str>, fallback: &str) -> String {
    match value.map(str::trim) {
        Some(text) if !text.is_empty() => text.to_string(),
        _ => fallback.to_string(),
    }
}

/// Apply derived fields once every probe has been merged.
fn finalize_report(report: &mut SystemScanReport) {
    if report.os_id.is_empty() {
        report.os_id = "unknown".to_string();
    }
    if report.os_pretty.is_empty() {
        report.os_pretty = report.os_name.clone();
    }
    if report.os_name.is_empty() {
        report.os_name = "Unknown".to_string();
    }
    if report.architecture.is_empty() {
        report.architecture = "unknown".to_string();
    }
    if report.virtualization.is_empty() {
        report.virtualization = "unknown".to_string();
    }
    if report.root_filesystem.is_empty() {
        report.root_filesystem = "unknown".to_string();
    }
    report.has_ssh_service = report
        .running_services
        .iter()
        .any(|service| service.to_lowercase().contains("ssh"))
        || report.listening_ports.contains(&22);

    // Mirrors the Python Generation 1 scanner: kernel >= 6.1 is assumed to
    // have swap accounting enabled unless /proc/cmdline proves otherwise.
    if report.swap_accounting_enabled.is_none() && !report.kernel_version.is_empty() {
        if let Some(version) = probes::parse_version_token(&report.kernel_version) {
            let parts: Vec<u32> = version
                .split('.')
                .take(2)
                .filter_map(|part| part.parse::<u32>().ok())
                .collect();
            if parts.len() == 2 {
                report.swap_accounting_enabled = Some((parts[0], parts[1]) >= (6, 1));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finalize_derives_swap_accounting_from_kernel() {
        let mut report = SystemScanReport {
            kernel_version: "6.8.0-45-generic".into(),
            ..Default::default()
        };
        finalize_report(&mut report);
        assert_eq!(report.swap_accounting_enabled, Some(true));

        let mut old = SystemScanReport {
            kernel_version: "5.15.0-91-generic".into(),
            swap_accounting_enabled: Some(true),
            ..Default::default()
        };
        finalize_report(&mut old);
        assert_eq!(old.swap_accounting_enabled, Some(true));

        let mut old_unknown = SystemScanReport {
            kernel_version: "5.15.0-91-generic".into(),
            ..Default::default()
        };
        finalize_report(&mut old_unknown);
        assert_eq!(old_unknown.swap_accounting_enabled, Some(false));
    }

    #[test]
    fn parses_structured_probe_outputs() {
        let mut report = SystemScanReport::new("local".into());
        parse_os_release_probe(
            &mut report,
            r#"{"id":"Ubuntu","name":"Ubuntu","version":"24.04","pretty":"Ubuntu 24.04 LTS"}"#,
        );
        assert_eq!(report.os_id, "ubuntu");
        assert_eq!(report.os_pretty, "Ubuntu 24.04 LTS");

        parse_cpu_probe(&mut report, r#"{"model":"Test CPU","cores":8}"#);
        assert_eq!(report.cpu_model, "Test CPU");
        assert_eq!(report.cpu_cores, 8);

        parse_net_ifaces_probe(
            &mut report,
            r#"[{"ifname":"eth0","addr_info":[{"local":"10.0.0.5"}]}]"#,
        );
        assert_eq!(
            report.network_interfaces.get("eth0").unwrap(),
            &vec!["10.0.0.5".to_string()]
        );

        parse_versions_probe(
            &mut report,
            r#"{"docker":"27.3.1","php":"8.3.12","nginx":"1.24.0"}"#,
        );
        assert_eq!(report.docker_version.as_deref(), Some("27.3.1"));
        assert_eq!(report.php_version.as_deref(), Some("8.3.12"));
        assert_eq!(report.mysql_version, None);
    }
}
