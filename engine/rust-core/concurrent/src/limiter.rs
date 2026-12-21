//! Resource quotas and concurrency limiting.

use super::ConcurrentError;
use crate::Result;
use parking_lot::RwLock;
use std::collections::HashMap;
use std::sync::Arc;
use tokio::sync::Semaphore;
use tracing::debug;

#[derive(Debug, Clone)]
pub struct ResourceQuota {
    pub max_cpu_percent: f32,
    pub max_memory_mb: u64,
    pub max_disk_mb: u64,
    pub max_network_mbps: u64,
    pub max_concurrent_tasks: usize,
    pub max_file_descriptors: u64,
}

impl Default for ResourceQuota {
    fn default() -> Self {
        Self {
            max_cpu_percent: 80.0,
            max_memory_mb: 8192,
            max_disk_mb: 51200,
            max_network_mbps: 1000,
            max_concurrent_tasks: 4,
            max_file_descriptors: 10000,
        }
    }
}

pub struct ConcurrencyLimiter {
    quotas: Arc<RwLock<ResourceQuota>>,
    semaphores: Arc<RwLock<HashMap<String, Arc<Semaphore>>>>,
    current_usage: Arc<RwLock<ResourceUsage>>,
    default_limit: usize,
}

#[derive(Debug, Clone, Default)]
pub struct ResourceUsage {
    pub cpu_percent: f32,
    pub memory_mb: u64,
    pub disk_mb: u64,
    pub network_mbps: u64,
    pub active_tasks: usize,
    pub open_files: u64,
}

impl ConcurrencyLimiter {
    pub fn new(default_limit: usize, quotas: Option<ResourceQuota>) -> Self {
        Self {
            quotas: Arc::new(RwLock::new(quotas.unwrap_or_default())),
            semaphores: Arc::new(RwLock::new(HashMap::new())),
            current_usage: Arc::new(RwLock::new(ResourceUsage::default())),
            default_limit,
        }
    }

    pub fn default_limit(&self) -> usize {
        self.default_limit
    }

    pub fn get_semaphore(&self, name: &str, limit: usize) -> Arc<Semaphore> {
        let mut semaphores = self.semaphores.write();
        semaphores
            .entry(name.to_string())
            .or_insert_with(|| Arc::new(Semaphore::new(limit)))
            .clone()
    }

    pub async fn acquire(&self, name: &str, limit: usize) -> Result<SemaphorePermit> {
        let semaphore = self.get_semaphore(name, limit);
        let permit =
            semaphore.clone().acquire_owned().await.map_err(|_| {
                ConcurrentError::ResourceLimit(format!("Semaphore {} closed", name))
            })?;

        self.current_usage.write().active_tasks += 1;
        debug!(
            "Acquired permit for {} (active: {})",
            name,
            self.current_usage.read().active_tasks
        );

        Ok(SemaphorePermit {
            _permit: permit,
            name: name.to_string(),
            limiter: self.current_usage.clone(),
        })
    }

    pub fn try_acquire(&self, name: &str, limit: usize) -> Result<Option<SemaphorePermit>> {
        let semaphore = self.get_semaphore(name, limit);

        match semaphore.clone().try_acquire_owned() {
            Ok(permit) => {
                self.current_usage.write().active_tasks += 1;
                Ok(Some(SemaphorePermit {
                    _permit: permit,
                    name: name.to_string(),
                    limiter: self.current_usage.clone(),
                }))
            }
            Err(_) => Ok(None),
        }
    }

    pub fn update_usage(&self, usage: ResourceUsage) {
        *self.current_usage.write() = usage;
    }

    pub fn get_usage(&self) -> ResourceUsage {
        self.current_usage.read().clone()
    }

    pub fn get_quotas(&self) -> ResourceQuota {
        self.quotas.read().clone()
    }

    pub fn set_quotas(&self, quotas: ResourceQuota) {
        *self.quotas.write() = quotas;
    }

    pub fn check_quota(&self, required: &ResourceUsage) -> Result<()> {
        let quotas = self.quotas.read();
        let current = self.current_usage.read();

        if current.cpu_percent + required.cpu_percent > quotas.max_cpu_percent {
            return Err(ConcurrentError::ResourceLimit(format!(
                "CPU quota exceeded: {:.1}% + {:.1}% > {:.1}%",
                current.cpu_percent, required.cpu_percent, quotas.max_cpu_percent
            )));
        }

        if current.memory_mb + required.memory_mb > quotas.max_memory_mb {
            return Err(ConcurrentError::ResourceLimit(format!(
                "Memory quota exceeded: {}MB + {}MB > {}MB",
                current.memory_mb, required.memory_mb, quotas.max_memory_mb
            )));
        }

        if current.disk_mb + required.disk_mb > quotas.max_disk_mb {
            return Err(ConcurrentError::ResourceLimit(format!(
                "Disk quota exceeded: {}MB + {}MB > {}MB",
                current.disk_mb, required.disk_mb, quotas.max_disk_mb
            )));
        }

        if current.active_tasks + required.active_tasks > quotas.max_concurrent_tasks {
            return Err(ConcurrentError::ResourceLimit(format!(
                "Task quota exceeded: {} + {} > {}",
                current.active_tasks, required.active_tasks, quotas.max_concurrent_tasks
            )));
        }

        Ok(())
    }
}

pub struct SemaphorePermit {
    _permit: tokio::sync::OwnedSemaphorePermit,
    name: String,
    limiter: Arc<RwLock<ResourceUsage>>,
}

impl Drop for SemaphorePermit {
    fn drop(&mut self) {
        let mut usage = self.limiter.write();
        usage.active_tasks = usage.active_tasks.saturating_sub(1);
        debug!(
            "Released permit for {} (active: {})",
            self.name, usage.active_tasks
        );
    }
}

impl ResourceQuota {
    pub fn for_system(cpu_cores: u32, total_memory_mb: u64) -> Self {
        Self {
            max_cpu_percent: 80.0,
            max_memory_mb: (total_memory_mb as f32 * 0.8) as u64,
            max_disk_mb: 100000, // Will be updated with actual disk space
            max_network_mbps: 1000,
            max_concurrent_tasks: (cpu_cores as usize).min(8),
            max_file_descriptors: 10000,
        }
    }
}
