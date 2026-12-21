//! Standalone hardware detection benchmark (no external framework required).
//!
//! Run with:
//!     cargo run --release -p hosting_deployer_hardware --example hardware_benchmark -- 3

use hosting_deployer_hardware::HardwareDetector;
use std::time::Instant;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let iterations = std::env::args()
        .nth(1)
        .and_then(|value| value.parse::<usize>().ok())
        .unwrap_or(3)
        .max(1);

    let mut durations = Vec::with_capacity(iterations);
    for iteration in 0..iterations {
        let mut detector = HardwareDetector::new();
        let started = Instant::now();
        let report = detector.detect().await?;
        let elapsed_ms = started.elapsed().as_secs_f64() * 1000.0;
        durations.push(elapsed_ms);
        println!(
            "detect {iteration}: {elapsed_ms:.2} ms (cpu={}, cores={}, threads={}, storage={}, network={})",
            report.cpu.model,
            report.cpu.cores,
            report.cpu.threads,
            report.storage.len(),
            report.network.len()
        );
    }

    let mean_ms = durations.iter().sum::<f64>() / durations.len() as f64;
    println!("mean: {mean_ms:.2} ms over {iterations} iteration(s)");
    Ok(())
}
