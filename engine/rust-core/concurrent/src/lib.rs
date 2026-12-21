//! Concurrency primitives, task scheduling, and resource management.

pub mod cache;
pub mod limiter;
pub mod monitor;
pub mod scheduler;
pub mod task_pool;

pub use cache::{AsyncCache, CacheEntry};
pub use limiter::{ConcurrencyLimiter, ResourceQuota};
pub use monitor::{BottleneckReport, ResourceMonitor, ResourceSnapshot};
pub use scheduler::{StepNode, StepScheduler, StepStatus};
pub use task_pool::TaskPool;

use thiserror::Error;

#[derive(Error, Debug, Clone)]
pub enum ConcurrentError {
    #[error("Task execution failed: {0}")]
    TaskFailed(String),
    #[error("Scheduler error: {0}")]
    SchedulerError(String),
    #[error("Resource limit exceeded: {0}")]
    ResourceLimit(String),
    #[error("Cache error: {0}")]
    CacheError(String),
    #[error("Monitor error: {0}")]
    MonitorError(String),
}

pub type Result<T> = std::result::Result<T, ConcurrentError>;

impl From<serde_json::Error> for ConcurrentError {
    fn from(err: serde_json::Error) -> Self {
        ConcurrentError::CacheError(format!("Serialization error: {err}"))
    }
}

impl From<std::io::Error> for ConcurrentError {
    fn from(err: std::io::Error) -> Self {
        ConcurrentError::CacheError(format!("I/O error: {err}"))
    }
}
