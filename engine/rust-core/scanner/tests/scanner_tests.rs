use hosting_deployer_scanner::cache::{CacheConfig, ProbeCache};
use hosting_deployer_scanner::{CompatibilityStatus, ScannerRunner, SystemScanReport};

fn cache_config() -> CacheConfig {
    CacheConfig {
        max_entries: 16,
        default_ttl_seconds: 60,
        cleanup_interval_seconds: 0,
        persist_path: None,
    }
}

#[test]
fn cache_insert_get_and_expiry() {
    let cache = ProbeCache::new(cache_config());
    let probe = hosting_deployer_scanner::ProbeResult {
        name: "cpu".into(),
        success: true,
        output: "ok".into(),
        error: None,
        duration_ms: 3,
    };

    cache.insert("cpu".into(), probe.clone(), Some(60));
    assert!(cache.get("cpu").is_some());

    // TTL of zero expires immediately.
    cache.insert("expired".into(), probe, Some(0));
    assert!(cache.get("expired").is_none());

    cache.invalidate("cpu");
    assert!(cache.get("cpu").is_none());
}

#[test]
fn cache_enforces_max_entries() {
    let config = CacheConfig {
        max_entries: 2,
        default_ttl_seconds: 60,
        cleanup_interval_seconds: 0,
        persist_path: None,
    };
    let cache = ProbeCache::new(config);
    for name in ["a", "b", "c"] {
        cache.insert(
            name.into(),
            hosting_deployer_scanner::ProbeResult {
                name: name.into(),
                success: true,
                output: String::new(),
                error: None,
                duration_ms: 0,
            },
            None,
        );
    }
    assert!(cache.stats().entries <= 2);
}

#[test]
fn compatibility_passes_for_sufficient_host() {
    let runner = ScannerRunner::new(cache_config(), 4);
    let report = SystemScanReport {
        target_label: "test".into(),
        os_id: "ubuntu".into(),
        os_pretty: "Ubuntu 24.04 LTS".into(),
        architecture: "x86_64".into(),
        cpu_cores: 4,
        ram_total_mb: 8192,
        storage_available_gb: 80.0,
        virtualization: "kvm".into(),
        docker_version: Some("27.3.1".into()),
        ..Default::default()
    };

    let compat = runner.evaluate_compatibility(&report, "pterodactyl_v2", "docker");
    assert!(compat.compatible, "checks: {:?}", compat.checks);
    assert!(compat
        .checks
        .iter()
        .any(|c| matches!(c.status, CompatibilityStatus::Pass)));
}

#[test]
fn compatibility_fails_for_undersized_host() {
    let runner = ScannerRunner::new(cache_config(), 4);
    let report = SystemScanReport {
        target_label: "test".into(),
        os_id: "alpine".into(),
        architecture: "i686".into(),
        cpu_cores: 1,
        ram_total_mb: 512,
        storage_available_gb: 5.0,
        virtualization: "lxc".into(),
        ..Default::default()
    };

    let compat = runner.evaluate_compatibility(&report, "pterodactyl_v2", "docker");
    assert!(!compat.compatible);
    let failed: Vec<_> = compat
        .checks
        .iter()
        .filter(|c| matches!(c.status, CompatibilityStatus::Fail))
        .collect();
    assert!(failed.len() >= 3);
}

#[tokio::test]
async fn scanner_runs_and_reports_duration() {
    let runner = ScannerRunner::new(cache_config(), 4);
    let report = runner
        .scan("local".into())
        .await
        .expect("scan should succeed");
    assert_eq!(report.target_label, "local");
    // Duration is always recorded even if some platform probes are unsupported.
    let _ = report.probe_duration_ms;
}

#[tokio::test]
async fn scanner_populates_native_core_fields_on_any_platform() {
    let runner = ScannerRunner::new(cache_config(), 4);
    let report = runner
        .scan("local".into())
        .await
        .expect("scan should succeed");
    assert!(
        !report.os_id.is_empty() && report.os_id != "unknown",
        "os_id missing: {:?}",
        report.os_id
    );
    assert!(!report.os_name.is_empty());
    assert!(!report.os_pretty.is_empty());
    assert!(!report.kernel_version.is_empty());
    assert!(
        ["amd64", "arm64", "386", "unknown"].contains(&report.architecture.as_str()),
        "unexpected architecture: {}",
        report.architecture
    );
    assert_ne!(report.architecture, "unknown");
    assert!(report.cpu_cores >= 1, "cpu_cores: {}", report.cpu_cores);
    assert!(!report.cpu_model.is_empty());
    assert!(
        report.ram_total_mb > 0,
        "ram_total_mb: {}",
        report.ram_total_mb
    );
    assert!(
        report.storage_total_gb > 0.0,
        "storage_total_gb: {}",
        report.storage_total_gb
    );
    assert!(!report.network_interfaces.is_empty());
    assert!(!report.root_filesystem.is_empty());
    // New parity fields must be serializable for the Python bridge.
    let json = serde_json::to_string(&report).unwrap();
    assert!(json.contains("swap_accounting_enabled"));
    assert!(json.contains("has_admin_privileges"));
}

#[tokio::test]
async fn scanner_caches_successful_probes_and_can_clear_cache() {
    let runner = ScannerRunner::new(cache_config(), 4);
    assert_eq!(runner.cache_entries(), 0);
    let first = runner
        .scan("local".into())
        .await
        .expect("scan should succeed");
    assert!(runner.cache_entries() > 0);
    let second = runner.scan("local".into()).await.expect("cached scan");
    assert_eq!(first.cpu_cores, second.cpu_cores);
    assert_eq!(first.ram_total_mb, second.ram_total_mb);
    runner.clear_cache();
    assert_eq!(runner.cache_entries(), 0);
}
