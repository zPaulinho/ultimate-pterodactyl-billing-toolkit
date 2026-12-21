//! Hardware detection using sysinfo and platform-specific probes.

use super::models::*;
use super::parsers::{self, IfaceAddrs};
use crate::Result;
use std::collections::HashMap;
use std::path::Path;
use std::time::Duration;
use sysinfo::{Disks, Networks, System};
use tokio::process::Command;

pub struct HardwareDetector {
    sys: System,
}

impl HardwareDetector {
    pub fn new() -> Self {
        let mut sys = System::new_all();
        sys.refresh_all();
        Self { sys }
    }

    pub async fn detect(&mut self) -> Result<HardwareReport> {
        self.refresh_all();

        let cpu = self.detect_cpu().await;
        let memory = self.detect_memory();
        let storage = self.detect_storage().await;
        let network = self.detect_network().await;
        let gpu = self.detect_gpu().await;
        let virtualization = self.detect_virtualization().await;
        let sensors = self.detect_sensors().await;

        Ok(HardwareReport {
            cpu,
            memory,
            storage,
            network,
            gpu,
            virtualization,
            sensors,
            timestamp: chrono::Utc::now().to_rfc3339(),
        })
    }

    fn refresh_all(&mut self) {
        self.sys.refresh_all();
    }

    async fn detect_cpu(&self) -> CpuInfo {
        let cpus = self.sys.cpus();
        let first_cpu = cpus.first();

        let model = first_cpu
            .map(|c| c.brand().trim().to_string())
            .filter(|brand| !brand.is_empty())
            .unwrap_or_else(|| "Unknown".to_string());
        let vendor = first_cpu
            .map(|c| c.vendor_id().trim().to_string())
            .filter(|vendor| !vendor.is_empty())
            .unwrap_or_else(|| "Unknown".to_string());
        let physical_cores = self.sys.physical_core_count().unwrap_or(0);
        let cores = if physical_cores > 0 {
            physical_cores
        } else {
            cpus.len()
        } as u32;
        let threads = cpus.len() as u32;
        let frequency_mhz = first_cpu.map(|c| c.frequency()).unwrap_or(0);
        let max_frequency_mhz = cpus.iter().map(|c| c.frequency()).max().unwrap_or(0);

        let (cache_l1_kb, cache_l2_kb, cache_l3_kb) = detect_cache_sizes().await;
        let features = detect_cpu_features().await;

        CpuInfo {
            model,
            vendor,
            cores,
            threads,
            frequency_mhz,
            max_frequency_mhz,
            cache_l1_kb,
            cache_l2_kb,
            cache_l3_kb,
            features,
            architecture: parsers::normalize_arch(std::env::consts::ARCH),
        }
    }

    fn detect_memory(&self) -> MemoryInfo {
        let total = self.sys.total_memory();
        let available = self.sys.available_memory();
        let used = total.saturating_sub(available);
        let swap_total = self.sys.total_swap();
        let swap_used = self.sys.used_swap();

        MemoryInfo {
            total_bytes: total,
            available_bytes: available,
            used_bytes: used,
            swap_total_bytes: swap_total,
            swap_used_bytes: swap_used,
            // DIMM/module metadata requires privileged SMBIOS access
            // (dmidecode/root) and is intentionally left empty.
            modules: Vec::new(),
        }
    }

    async fn detect_storage(&self) -> Vec<StorageDevice> {
        let mut devices = Vec::new();
        let disks = Disks::new_with_refreshed_list();
        let lsblk = if cfg!(target_os = "linux") {
            run_command_text("lsblk", &["-dn", "-o", "NAME,ROTA"]).await
        } else {
            None
        };
        let mut macos_types: HashMap<String, StorageType> = HashMap::new();

        for disk in disks.list() {
            let name = disk.name().to_string_lossy().to_string();
            let mount_point = disk.mount_point().to_string_lossy().to_string();
            let total = disk.total_space();
            let available = disk.available_space();
            let used = total.saturating_sub(available);

            let device_type = if cfg!(target_os = "linux") {
                classify_linux_disk(&name, lsblk.as_deref())
            } else if cfg!(target_os = "macos") {
                if let Some(cached) = macos_types.get(&mount_point) {
                    cached.clone()
                } else {
                    let detected = classify_macos_disk(&mount_point).await;
                    macos_types.insert(mount_point.clone(), detected.clone());
                    detected
                }
            } else {
                StorageType::Unknown
            };

            devices.push(StorageDevice {
                name,
                mount_point,
                filesystem: disk.file_system().to_string_lossy().to_string(),
                total_bytes: total,
                available_bytes: available,
                used_bytes: used,
                device_type,
                is_removable: disk.is_removable(),
                // Throughput deltas are not exposed by sysinfo 0.30; leave
                // unknown rather than fabricating zero-rate samples.
                io_stats: None,
            });
        }

        devices
    }

    async fn detect_network(&self) -> Vec<NetworkInterface> {
        let networks = Networks::new_with_refreshed_list();
        let addresses = self.detect_network_addresses().await;
        let mut interfaces: HashMap<String, NetworkInterface> = HashMap::new();

        for (name, data) in networks.list() {
            let mac = {
                let mac_addr = data.mac_address();
                format!(
                    "{:02x}:{:02x}:{:02x}:{:02x}:{:02x}:{:02x}",
                    mac_addr.0[0],
                    mac_addr.0[1],
                    mac_addr.0[2],
                    mac_addr.0[3],
                    mac_addr.0[4],
                    mac_addr.0[5]
                )
            };
            let is_virtual = is_virtual_interface(name) || mac == "00:00:00:00:00:00";
            interfaces.insert(
                name.to_string(),
                NetworkInterface {
                    name: name.to_string(),
                    mac_address: mac,
                    ipv4_addresses: Vec::new(),
                    ipv6_addresses: Vec::new(),
                    speed_mbps: 0,
                    duplex: "unknown".to_string(),
                    mtu: 0,
                    is_up: true,
                    is_virtual,
                    driver: None,
                },
            );
        }

        for (name, addrs) in addresses {
            let entry = interfaces
                .entry(name.clone())
                .or_insert_with(|| NetworkInterface {
                    name: name.clone(),
                    mac_address: String::new(),
                    ipv4_addresses: Vec::new(),
                    ipv6_addresses: Vec::new(),
                    speed_mbps: 0,
                    duplex: "unknown".to_string(),
                    mtu: 0,
                    is_up: true,
                    is_virtual: is_virtual_interface(&name),
                    driver: None,
                });
            entry.ipv4_addresses = addrs.ipv4;
            entry.ipv6_addresses = addrs.ipv6;
            if let Some(mtu) = addrs.mtu {
                entry.mtu = mtu;
            }
            if let Some(is_up) = addrs.is_up {
                entry.is_up = is_up;
            }
        }

        let mut list: Vec<NetworkInterface> = interfaces.into_values().collect();
        list.sort_by(|a, b| a.name.cmp(&b.name));
        list
    }

    async fn detect_network_addresses(&self) -> HashMap<String, IfaceAddrs> {
        if cfg!(target_os = "linux") {
            if let Some(output) = run_command_text("ip", &["-j", "addr", "show"]).await {
                let parsed = parsers::parse_ip_json(&output);
                if !parsed.is_empty() {
                    return parsed;
                }
            }
            if let Some(output) = run_command_text("ifconfig", &["-a"]).await {
                return parsers::parse_ifconfig(&output);
            }
        } else if cfg!(target_os = "macos") {
            if let Some(output) = run_command_text("ifconfig", &["-a"]).await {
                return parsers::parse_ifconfig(&output);
            }
        }
        HashMap::new()
    }

    async fn detect_gpu(&self) -> Option<GpuInfo> {
        // Try nvidia-smi first
        if let Some(out) = run_command_text(
            "nvidia-smi",
            &[
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
        )
        .await
        {
            if let Some(line) = out.lines().next() {
                let parts: Vec<&str> = line.split(',').map(|s| s.trim()).collect();
                if parts.len() >= 3 {
                    return Some(GpuInfo {
                        name: parts[0].to_string(),
                        vendor: "NVIDIA".to_string(),
                        memory_bytes: parts[1].parse::<u64>().unwrap_or(0) * 1024 * 1024,
                        driver_version: parts[2].to_string(),
                        compute_capability: None,
                    });
                }
            }
        }

        // Try lspci for AMD/Intel
        if let Some(out) = run_command_text("lspci", &["-nn"]).await {
            for line in out.lines() {
                let lower = line.to_lowercase();
                if lower.contains("vga") || lower.contains("3d") {
                    return Some(GpuInfo {
                        name: line.split(':').nth(2).unwrap_or("").trim().to_string(),
                        vendor: if line.contains("AMD") || line.contains("ATI") {
                            "AMD"
                        } else if line.contains("Intel") {
                            "Intel"
                        } else {
                            "Unknown"
                        }
                        .to_string(),
                        memory_bytes: 0,
                        driver_version: "unknown".to_string(),
                        compute_capability: None,
                    });
                }
            }
        }

        None
    }

    async fn detect_virtualization(&self) -> VirtualizationInfo {
        let mut info = VirtualizationInfo {
            is_virtual: false,
            hypervisor: None,
            vm_type: None,
            nested_virt_supported: false,
            kvm_supported: false,
        };

        if cfg!(target_os = "linux") {
            if let Some(output) = run_command_text("systemd-detect-virt", &[]).await {
                let virt = output.trim().to_lowercase();
                if !virt.is_empty() && virt != "none" {
                    info.is_virtual = true;
                    info.hypervisor = Some(virt.clone());
                    info.vm_type = Some(virt);
                }
            }
            info.kvm_supported = tokio::fs::metadata("/dev/kvm").await.is_ok();
            for module in ["kvm_intel", "kvm_amd"] {
                let path = format!("/sys/module/{module}/parameters/nested");
                if let Ok(value) = tokio::fs::read_to_string(&path).await {
                    let value = value.trim();
                    if value == "Y" || value == "1" {
                        info.nested_virt_supported = true;
                    }
                    break;
                }
            }
        } else if cfg!(target_os = "macos") {
            if let Some(output) = run_command_text("sysctl", &["-n", "kern.hv_vmm_present"]).await {
                if output.trim() == "1" {
                    info.is_virtual = true;
                    info.hypervisor = Some("hypervisor".to_string());
                    info.vm_type = Some("hypervisor".to_string());
                }
            }
        }

        info
    }

    async fn detect_sensors(&self) -> Option<SensorData> {
        let mut sensors = SensorData {
            cpu_temperature_c: None,
            gpu_temperature_c: None,
            fan_speeds_rpm: HashMap::new(),
            power_watts: None,
        };

        // Try to read CPU temp from thermal zones (Linux)
        if let Ok(mut entries) = tokio::fs::read_dir("/sys/class/thermal").await {
            while let Ok(Some(entry)) = entries.next_entry().await {
                let path = entry.path();
                if let Ok(name) = tokio::fs::read_to_string(path.join("type")).await {
                    if name.trim().contains("cpu") || name.trim().contains("core") {
                        if let Ok(temp) = tokio::fs::read_to_string(path.join("temp")).await {
                            if let Ok(temp_mc) = temp.trim().parse::<i32>() {
                                sensors.cpu_temperature_c = Some(temp_mc as f32 / 1000.0);
                                break;
                            }
                        }
                    }
                }
            }
        }

        // Try nvidia-smi for GPU temp
        if let Some(out) = run_command_text(
            "nvidia-smi",
            &[
                "--query-gpu=temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
        )
        .await
        {
            if let Some(temp) = out.lines().next() {
                if let Ok(t) = temp.trim().parse::<f32>() {
                    sensors.gpu_temperature_c = Some(t);
                }
            }
        }

        if sensors.cpu_temperature_c.is_none()
            && sensors.gpu_temperature_c.is_none()
            && sensors.fan_speeds_rpm.is_empty()
            && sensors.power_watts.is_none()
        {
            // No supported sensor source produced a reading; report the
            // absence honestly instead of returning an empty sensor block.
            return None;
        }
        Some(sensors)
    }
}

impl Default for HardwareDetector {
    fn default() -> Self {
        Self::new()
    }
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

async fn run_command_text(program: &str, args: &[&str]) -> Option<String> {
    // A hanging system tool must not block hardware detection.
    let mut command = Command::new(program);
    command.args(args);
    command.kill_on_drop(true);
    let output = tokio::time::timeout(Duration::from_secs(5), command.output())
        .await
        .ok()?
        .ok()?;
    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    let text = if stdout.is_empty() { stderr } else { stdout };
    if text.is_empty() {
        None
    } else {
        Some(text)
    }
}

async fn detect_cache_sizes() -> (u64, u64, u64) {
    if cfg!(target_os = "linux") {
        return parsers::parse_linux_caches(Path::new("/sys/devices/system/cpu/cpu0/cache"));
    }
    if cfg!(target_os = "macos") {
        if let Some(output) = run_command_text(
            "sysctl",
            &["-n", "hw.l1icachesize", "hw.l2cachesize", "hw.l3cachesize"],
        )
        .await
        {
            let values: Vec<u64> = output
                .lines()
                .filter_map(|line| line.trim().parse::<u64>().ok())
                .collect();
            let get = |idx: usize| {
                values
                    .get(idx)
                    .map(|bytes| parsers::bytes_to_kb(*bytes))
                    .unwrap_or(0)
            };
            return (get(0), get(1), get(2));
        }
    }
    (0, 0, 0)
}

async fn detect_cpu_features() -> Vec<String> {
    if cfg!(target_os = "linux") {
        if let Ok(cpuinfo) = tokio::fs::read_to_string("/proc/cpuinfo").await {
            return parsers::parse_cpuinfo_flags(&cpuinfo);
        }
    } else if cfg!(target_os = "macos") {
        if let Some(output) = run_command_text(
            "sysctl",
            &["-n", "machdep.cpu.features", "machdep.cpu.leaf7_features"],
        )
        .await
        {
            return parsers::parse_sysctl_features(&output);
        }
    }
    Vec::new()
}

fn classify_linux_disk(name: &str, lsblk: Option<&str>) -> StorageType {
    let lower = name.to_lowercase();
    if lower.contains("nvme") {
        return StorageType::Nvme;
    }
    if lower.contains("mmc") {
        return StorageType::Emmc;
    }
    match lsblk.and_then(|output| parsers::classify_rotation(output, name)) {
        Some(true) => StorageType::Ssd,
        Some(false) => StorageType::Hdd,
        None => StorageType::Unknown,
    }
}

async fn classify_macos_disk(mount_point: &str) -> StorageType {
    let Some(output) = run_command_text("diskutil", &["info", mount_point]).await else {
        return StorageType::Unknown;
    };
    let (solid_state, protocol) = parsers::parse_diskutil(&output);
    if let Some(proto) = protocol {
        let proto = proto.to_lowercase();
        if proto.contains("nvme") || proto.contains("apple fabric") {
            return StorageType::Nvme;
        }
    }
    match solid_state {
        Some(true) => StorageType::Ssd,
        Some(false) => StorageType::Hdd,
        None => StorageType::Unknown,
    }
}

fn is_virtual_interface(name: &str) -> bool {
    let lower = name.to_lowercase();
    const PREFIXES: [&str; 12] = [
        "veth", "br-", "docker", "virbr", "tun", "tap", "utun", "bridge", "awdl", "llw", "gif",
        "stf",
    ];
    lower == "lo" || lower.starts_with("lo0") || PREFIXES.iter().any(|p| lower.starts_with(p))
}
