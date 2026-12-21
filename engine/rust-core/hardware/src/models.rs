//! Hardware models for capability analysis.

use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HardwareReport {
    pub cpu: CpuInfo,
    pub memory: MemoryInfo,
    pub storage: Vec<StorageDevice>,
    pub network: Vec<NetworkInterface>,
    pub gpu: Option<GpuInfo>,
    pub virtualization: VirtualizationInfo,
    pub sensors: Option<SensorData>,
    pub timestamp: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CpuInfo {
    pub model: String,
    pub vendor: String,
    pub cores: u32,
    pub threads: u32,
    pub frequency_mhz: u64,
    pub max_frequency_mhz: u64,
    pub cache_l1_kb: u64,
    pub cache_l2_kb: u64,
    pub cache_l3_kb: u64,
    pub features: Vec<String>,
    pub architecture: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryInfo {
    pub total_bytes: u64,
    pub available_bytes: u64,
    pub used_bytes: u64,
    pub swap_total_bytes: u64,
    pub swap_used_bytes: u64,
    pub modules: Vec<MemoryModule>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryModule {
    pub size_bytes: u64,
    pub speed_mhz: u32,
    pub type_: String,
    pub manufacturer: Option<String>,
    pub part_number: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StorageDevice {
    pub name: String,
    pub mount_point: String,
    pub filesystem: String,
    pub total_bytes: u64,
    pub available_bytes: u64,
    pub used_bytes: u64,
    pub device_type: StorageType,
    pub is_removable: bool,
    pub io_stats: Option<IoStats>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum StorageType {
    Ssd,
    Hdd,
    Nvme,
    Emmc,
    Sd,
    Unknown,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IoStats {
    pub read_bytes_sec: u64,
    pub write_bytes_sec: u64,
    pub read_ops_sec: u64,
    pub write_ops_sec: u64,
    pub queue_depth: f64,
    pub avg_latency_ms: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NetworkInterface {
    pub name: String,
    pub mac_address: String,
    pub ipv4_addresses: Vec<String>,
    pub ipv6_addresses: Vec<String>,
    pub speed_mbps: u64,
    pub duplex: String,
    pub mtu: u32,
    pub is_up: bool,
    pub is_virtual: bool,
    pub driver: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GpuInfo {
    pub name: String,
    pub vendor: String,
    pub memory_bytes: u64,
    pub driver_version: String,
    pub compute_capability: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VirtualizationInfo {
    pub is_virtual: bool,
    pub hypervisor: Option<String>,
    pub vm_type: Option<String>,
    pub nested_virt_supported: bool,
    pub kvm_supported: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SensorData {
    pub cpu_temperature_c: Option<f32>,
    pub gpu_temperature_c: Option<f32>,
    pub fan_speeds_rpm: HashMap<String, u32>,
    pub power_watts: Option<f32>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CapabilityAnalysis {
    pub docker_suitable: bool,
    pub kvm_supported: bool,
    pub nested_virt: bool,
    pub recommended_workloads: Vec<String>,
    pub warnings: Vec<String>,
    pub score: u8, // 0-100
}

impl HardwareReport {
    pub fn analyze_capabilities(&self) -> CapabilityAnalysis {
        let mut warnings = Vec::new();
        let mut recommended = Vec::new();
        let mut score = 100u8;

        // Check KVM support
        let kvm_supported = self.virtualization.kvm_supported;
        if !kvm_supported {
            warnings.push("KVM not supported - Wings performance will be limited".to_string());
            score = score.saturating_sub(20);
        } else {
            recommended.push("Wings (full performance)".to_string());
        }

        // Check nested virtualization
        let nested_virt = self.virtualization.nested_virt_supported;
        if nested_virt {
            recommended.push("Nested VMs supported".to_string());
        }

        // Check CPU cores
        if self.cpu.cores >= 4 {
            recommended.push("Multi-server hosting".to_string());
        } else if self.cpu.cores >= 2 {
            recommended.push("Single server hosting".to_string());
            score = score.saturating_sub(10);
        } else {
            warnings.push("Only 1 CPU core - not recommended for production".to_string());
            score = score.saturating_sub(30);
        }

        // Check RAM
        let ram_gb = self.memory.total_bytes / (1024 * 1024 * 1024);
        if ram_gb >= 16 {
            recommended.push("Large deployments (10+ servers)".to_string());
        } else if ram_gb >= 8 {
            recommended.push("Medium deployments (3-10 servers)".to_string());
        } else if ram_gb >= 4 {
            recommended.push("Small deployments (1-3 servers)".to_string());
            score = score.saturating_sub(10);
        } else {
            warnings.push("Less than 4GB RAM - not recommended".to_string());
            score = score.saturating_sub(25);
        }

        // Check storage type
        let has_nvme = self
            .storage
            .iter()
            .any(|s| matches!(s.device_type, StorageType::Nvme));
        let has_ssd = self
            .storage
            .iter()
            .any(|s| matches!(s.device_type, StorageType::Ssd));
        if has_nvme {
            recommended.push("High-performance storage (NVMe)".to_string());
        } else if has_ssd {
            recommended.push("Good storage performance (SSD)".to_string());
        } else {
            warnings.push("HDD storage - consider SSD for better performance".to_string());
            score = score.saturating_sub(15);
        }

        // Docker suitability
        let docker_suitable = kvm_supported && self.cpu.cores >= 2 && ram_gb >= 4;

        CapabilityAnalysis {
            docker_suitable,
            kvm_supported,
            nested_virt,
            recommended_workloads: recommended,
            warnings,
            score,
        }
    }
}
