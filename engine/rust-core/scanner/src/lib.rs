//! High-performance system scanner for Hosting Deployer.
//! Provides parallel, cached system probing with structured output.

pub mod cache;
pub mod models;
pub mod probes;
pub mod runner;

pub use cache::ProbeCache;
pub use models::*;
pub use runner::ScannerRunner;

use thiserror::Error;

#[derive(Error, Debug)]
pub enum ScannerError {
    #[error("Probe execution failed: {0}")]
    ProbeFailed(String),
    #[error("Cache error: {0}")]
    CacheError(String),
    #[error("Serialization error: {0}")]
    Serialization(#[from] serde_json::Error),
    #[error("IO error: {0}")]
    Io(#[from] std::io::Error),
    #[error("Sysinfo error: {0}")]
    Sysinfo(String),
}

pub type Result<T> = std::result::Result<T, ScannerError>;
