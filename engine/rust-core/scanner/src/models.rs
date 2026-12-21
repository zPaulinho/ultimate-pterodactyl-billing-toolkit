//! Data models for scanner output - compatible with Python Generation 1 structures.

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::time::{SystemTime, UNIX_EPOCH};

pub fn current_timestamp() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SystemScanReport {
    pub target_label: String,
    pub os_id: String,
    pub os_name: String,
    pub os_version: String,
    pub os_pretty: String,
    pub kernel_version: String,
    pub architecture: String,
    pub cpu_model: String,
    pub cpu_cores: u32,
    pub ram_total_mb: u64,
    pub ram_available_mb: u64,
    pub storage_total_gb: f64,
    pub storage_available_gb: f64,
    pub root_filesystem: String,
    pub network_interfaces: HashMap<String, Vec<String>>,
    pub dns_servers: Vec<String>,
    pub listening_ports: Vec<u16>,
    pub running_services: Vec<String>,
    pub docker_version: Option<String>,
    pub docker_compose_version: Option<String>,
    pub mariadb_version: Option<String>,
    pub mysql_version: Option<String>,
    pub redis_version: Option<String>,
    pub nginx_version: Option<String>,
    pub php_version: Option<String>,
    pub php_modules: Vec<String>,
    pub virtualization: String,
    pub swap_accounting_enabled: Option<bool>,
    pub has_admin_privileges: bool,
    pub has_ssh_service: bool,
    pub existing_pterodactyl: bool,
    pub existing_pterodactyl_v2: bool,
    pub existing_wings: bool,
    pub existing_paymenter: bool,
    pub probe_duration_ms: u64,
    pub probe_timestamp: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProbeResult {
    pub name: String,
    pub success: bool,
    pub output: String,
    pub error: Option<String>,
    pub duration_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CompatibilityCheck {
    pub name: String,
    pub status: CompatibilityStatus,
    pub message: String,
    pub remediation: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "UPPERCASE")]
pub enum CompatibilityStatus {
    Pass,
    Fail,
    Warn,
    Skip,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CompatibilityReport {
    pub product: String,
    pub mode: String,
    pub compatible: bool,
    pub checks: Vec<CompatibilityCheck>,
    pub scan_timestamp: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CachedProbe {
    pub result: ProbeResult,
    pub cached_at: u64,
    pub ttl_seconds: u64,
}

impl CachedProbe {
    pub fn is_expired(&self) -> bool {
        let now = current_timestamp();
        now >= self.cached_at + self.ttl_seconds
    }
}

impl SystemScanReport {
    pub fn new(target_label: String) -> Self {
        Self {
            target_label,
            probe_timestamp: chrono::Utc::now().to_rfc3339(),
            ..Default::default()
        }
    }
}
