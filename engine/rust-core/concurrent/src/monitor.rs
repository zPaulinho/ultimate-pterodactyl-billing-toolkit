//! Resource monitoring and bottleneck detection.

use crate::Result;
use parking_lot::RwLock;
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use sysinfo::{Networks, System};
use tokio::sync::Mutex;
use tokio::task::JoinHandle;
use tracing::{info, warn};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ResourceSnapshot {
    pub timestamp: u64,
    pub cpu_percent: f32,
    pub memory_used_mb: u64,
    pub memory_total_mb: u64,
    pub swap_used_mb: u64,
    pub swap_total_mb: u64,
    pub disk_read_mbps: f64,
    pub disk_write_mbps: f64,
    pub network_rx_mbps: f64,
    pub network_tx_mbps: f64,
    pub load_average: [f64; 3],
    pub active_tasks: usize,
    pub open_files: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BottleneckReport {
    pub timestamp: u64,
    pub bottlenecks: Vec<Bottleneck>,
    pub overall_score: u8, // 0-100, higher is better
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Bottleneck {
    pub resource: String,
    pub severity: BottleneckSeverity,
    pub current_value: f64,
    pub threshold: f64,
    pub description: String,
    pub recommendation: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum BottleneckSeverity {
    Info,
    Warning,
    Critical,
}

#[derive(Debug, Clone)]
pub struct MonitorConfig {
    pub sample_interval_ms: u64,
    pub history_size: usize,
    pub cpu_threshold_percent: f32,
    pub memory_threshold_percent: f32,
    pub disk_threshold_mbps: f64,
    pub network_threshold_mbps: f64,
    pub enable_bottleneck_detection: bool,
}

impl Default for MonitorConfig {
    fn default() -> Self {
        Self {
            sample_interval_ms: 1000,
            history_size: 300, // 5 minutes at 1s interval
            cpu_threshold_percent: 80.0,
            memory_threshold_percent: 85.0,
            disk_threshold_mbps: 500.0,
            network_threshold_mbps: 800.0,
            enable_bottleneck_detection: true,
        }
    }
}

pub struct ResourceMonitor {
    config: MonitorConfig,
    system: Arc<Mutex<System>>,
    networks: Arc<Mutex<Networks>>,
    history: Arc<RwLock<VecDeque<ResourceSnapshot>>>,
    bottlenecks: Arc<RwLock<VecDeque<BottleneckReport>>>,
    prev_network: Arc<Mutex<NetworkStats>>,
    monitoring_task: Option<JoinHandle<()>>,
}

#[derive(Debug, Clone)]
struct NetworkStats {
    rx_bytes: u64,
    tx_bytes: u64,
    timestamp: Instant,
}

impl Default for NetworkStats {
    fn default() -> Self {
        Self {
            rx_bytes: 0,
            tx_bytes: 0,
            timestamp: Instant::now(),
        }
    }
}

impl ResourceMonitor {
    pub fn new(config: MonitorConfig) -> Self {
        let mut sys = System::new_all();
        sys.refresh_all();
        let history_size = config.history_size;

        Self {
            config,
            system: Arc::new(Mutex::new(sys)),
            networks: Arc::new(Mutex::new(Networks::new_with_refreshed_list())),
            history: Arc::new(RwLock::new(VecDeque::with_capacity(history_size))),
            bottlenecks: Arc::new(RwLock::new(VecDeque::with_capacity(100))),
            prev_network: Arc::new(Mutex::new(NetworkStats::default())),
            monitoring_task: None,
        }
    }

    pub fn start(&mut self) {
        let system = self.system.clone();
        let networks = self.networks.clone();
        let history = self.history.clone();
        let bottlenecks = self.bottlenecks.clone();
        let prev_network = self.prev_network.clone();
        let config = self.config.clone();

        let task = tokio::spawn(async move {
            let mut interval =
                tokio::time::interval(Duration::from_millis(config.sample_interval_ms.max(1)));
            loop {
                interval.tick().await;
                if let Err(e) = Self::sample_once(
                    &system,
                    &networks,
                    &history,
                    &bottlenecks,
                    &prev_network,
                    &config,
                )
                .await
                {
                    warn!("Monitor sampling error: {}", e);
                }
            }
        });

        self.monitoring_task = Some(task);
        info!("Resource monitor started");
    }

    async fn sample_once(
        system: &Arc<Mutex<System>>,
        networks: &Arc<Mutex<Networks>>,
        history: &Arc<RwLock<VecDeque<ResourceSnapshot>>>,
        bottlenecks: &Arc<RwLock<VecDeque<BottleneckReport>>>,
        prev_network: &Arc<Mutex<NetworkStats>>,
        config: &MonitorConfig,
    ) -> Result<()> {
        let mut sys = system.lock().await;
        sys.refresh_cpu_usage();
        sys.refresh_memory();

        let cpu_percent = sys.global_cpu_info().cpu_usage();
        let memory_used = sys.used_memory();
        let memory_total = sys.total_memory();
        let swap_used = sys.used_swap();
        let swap_total = sys.total_swap();
        let physical_cores = sys.physical_core_count().unwrap_or(1);

        // Disk I/O is not exposed by sysinfo 0.30; values remain 0 until a
        // platform-specific provider is added.
        let disk_read_mbps = 0.0;
        let disk_write_mbps = 0.0;
        drop(sys);

        // Network I/O (deltas since previous sample converted to MiB/s)
        let (network_rx_mbps, network_tx_mbps) = {
            let mut nets = networks.lock().await;
            nets.refresh();
            let mut prev_net = prev_network.lock().await;
            let now = Instant::now();
            let mut total_rx = 0u64;
            let mut total_tx = 0u64;

            for data in nets.list().values() {
                total_rx = total_rx.saturating_add(data.total_received());
                total_tx = total_tx.saturating_add(data.total_transmitted());
            }

            let elapsed = now.duration_since(prev_net.timestamp).as_secs_f64();
            let rx_mbps = if elapsed > 0.0 && total_rx > prev_net.rx_bytes {
                (total_rx - prev_net.rx_bytes) as f64 / elapsed / 1_048_576.0
            } else {
                0.0
            };
            let tx_mbps = if elapsed > 0.0 && total_tx > prev_net.tx_bytes {
                (total_tx - prev_net.tx_bytes) as f64 / elapsed / 1_048_576.0
            } else {
                0.0
            };

            prev_net.rx_bytes = total_rx;
            prev_net.tx_bytes = total_tx;
            prev_net.timestamp = now;

            (rx_mbps, tx_mbps)
        };

        // Load average
        let load_avg = System::load_average();
        let load_average = [load_avg.one, load_avg.five, load_avg.fifteen];

        let snapshot = ResourceSnapshot {
            timestamp: current_timestamp(),
            cpu_percent,
            memory_used_mb: memory_used / (1024 * 1024),
            memory_total_mb: memory_total / (1024 * 1024),
            swap_used_mb: swap_used / (1024 * 1024),
            swap_total_mb: swap_total / (1024 * 1024),
            disk_read_mbps,
            disk_write_mbps,
            network_rx_mbps,
            network_tx_mbps,
            load_average,
            active_tasks: 0, // Injected by higher-level callers when available
            open_files: 0,   // Requires platform-specific procfs/API
        };

        // Add to history
        {
            let mut hist = history.write();
            hist.push_back(snapshot.clone());
            while hist.len() > config.history_size {
                hist.pop_front();
            }
        }

        // Bottleneck detection
        if config.enable_bottleneck_detection {
            let report = Self::detect_bottlenecks(&snapshot, config, physical_cores);
            let mut bn = bottlenecks.write();
            bn.push_back(report);
            while bn.len() > 100 {
                bn.pop_front();
            }
        }

        Ok(())
    }

    fn detect_bottlenecks(
        snapshot: &ResourceSnapshot,
        config: &MonitorConfig,
        physical_cores: usize,
    ) -> BottleneckReport {
        let mut bottlenecks = Vec::new();
        let mut score = 100u8;

        // CPU
        if snapshot.cpu_percent > config.cpu_threshold_percent {
            let severity = if snapshot.cpu_percent > 95.0 {
                BottleneckSeverity::Critical
            } else {
                BottleneckSeverity::Warning
            };
            bottlenecks.push(Bottleneck {
                resource: "CPU".to_string(),
                severity,
                current_value: snapshot.cpu_percent as f64,
                threshold: config.cpu_threshold_percent as f64,
                description: format!("CPU usage at {:.1}%", snapshot.cpu_percent),
                recommendation: "Reduce concurrent tasks or upgrade CPU".to_string(),
            });
            score = score.saturating_sub(20);
        }

        // Memory
        let memory_percent = if snapshot.memory_total_mb > 0 {
            (snapshot.memory_used_mb as f64 / snapshot.memory_total_mb as f64) * 100.0
        } else {
            0.0
        };
        if memory_percent > config.memory_threshold_percent as f64 {
            let severity = if memory_percent > 95.0 {
                BottleneckSeverity::Critical
            } else {
                BottleneckSeverity::Warning
            };
            bottlenecks.push(Bottleneck {
                resource: "Memory".to_string(),
                severity,
                current_value: memory_percent,
                threshold: config.memory_threshold_percent as f64,
                description: format!("Memory usage at {:.1}%", memory_percent),
                recommendation: "Free memory or add RAM".to_string(),
            });
            score = score.saturating_sub(15);
        }

        // Disk I/O
        let disk_io = snapshot.disk_read_mbps + snapshot.disk_write_mbps;
        if disk_io > config.disk_threshold_mbps {
            let severity = if disk_io > config.disk_threshold_mbps * 2.0 {
                BottleneckSeverity::Critical
            } else {
                BottleneckSeverity::Warning
            };
            bottlenecks.push(Bottleneck {
                resource: "Disk I/O".to_string(),
                severity,
                current_value: disk_io,
                threshold: config.disk_threshold_mbps,
                description: format!("Disk I/O at {:.1} MB/s", disk_io),
                recommendation: "Use faster storage or reduce I/O".to_string(),
            });
            score = score.saturating_sub(10);
        }

        // Network
        let network_io = snapshot.network_rx_mbps + snapshot.network_tx_mbps;
        if network_io > config.network_threshold_mbps {
            let severity = if network_io > config.network_threshold_mbps * 2.0 {
                BottleneckSeverity::Critical
            } else {
                BottleneckSeverity::Warning
            };
            bottlenecks.push(Bottleneck {
                resource: "Network".to_string(),
                severity,
                current_value: network_io,
                threshold: config.network_threshold_mbps,
                description: format!("Network I/O at {:.1} MB/s", network_io),
                recommendation: "Check for excessive transfers or upgrade network".to_string(),
            });
            score = score.saturating_sub(10);
        }

        // Load average (1-minute > 2x physical cores indicates saturation)
        let load_threshold = physical_cores.max(1) as f64 * 2.0;
        if snapshot.load_average[0] > load_threshold {
            bottlenecks.push(Bottleneck {
                resource: "Load Average".to_string(),
                severity: BottleneckSeverity::Warning,
                current_value: snapshot.load_average[0],
                threshold: load_threshold,
                description: format!("1-min load average: {:.2}", snapshot.load_average[0]),
                recommendation: "System overloaded, reduce concurrent tasks".to_string(),
            });
            score = score.saturating_sub(10);
        }

        BottleneckReport {
            timestamp: snapshot.timestamp,
            bottlenecks,
            overall_score: score,
        }
    }

    pub fn get_history(&self) -> Vec<ResourceSnapshot> {
        self.history.read().iter().cloned().collect()
    }

    pub fn get_latest(&self) -> Option<ResourceSnapshot> {
        self.history.read().back().cloned()
    }

    pub fn get_bottlenecks(&self) -> Vec<BottleneckReport> {
        self.bottlenecks.read().iter().cloned().collect()
    }

    pub fn get_latest_bottleneck(&self) -> Option<BottleneckReport> {
        self.bottlenecks.read().back().cloned()
    }

    pub fn is_running(&self) -> bool {
        self.monitoring_task.is_some()
    }

    pub fn stop(mut self) {
        if let Some(task) = self.monitoring_task.take() {
            task.abort();
        }
        info!("Resource monitor stopped");
    }
}

fn current_timestamp() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn test_monitor_start_stop() {
        let mut monitor = ResourceMonitor::new(MonitorConfig::default());
        monitor.start();
        tokio::time::sleep(Duration::from_millis(100)).await;
        assert!(monitor.get_latest().is_some());
        monitor.stop();
    }
}
