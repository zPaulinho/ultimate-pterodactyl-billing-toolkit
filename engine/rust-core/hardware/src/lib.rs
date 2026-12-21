//! Hardware detection and capability analysis.

pub mod detector;
pub mod models;
pub mod parsers;

pub use detector::HardwareDetector;
pub use models::*;

use thiserror::Error;

#[derive(Error, Debug)]
pub enum HardwareError {
    #[error("Detection failed: {0}")]
    DetectionFailed(String),
    #[error("Sysinfo error: {0}")]
    Sysinfo(String),
    #[error("IO error: {0}")]
    Io(#[from] std::io::Error),
    #[error("Serialization error: {0}")]
    Serialization(#[from] serde_json::Error),
}

pub type Result<T> = std::result::Result<T, HardwareError>;
