//! Standalone scanner benchmark (no external benchmark framework required).
//!
//! Run with:
//!     cargo run --release -p hosting_deployer_scanner --example scanner_benchmark -- 3
//!
//! Each iteration creates a fresh runner with caching disabled so the probe
//! pipeline is measured rather than the TTL cache.

use hosting_deployer_scanner::cache::CacheConfig;
use hosting_deployer_scanner::ScannerRunner;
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
        let config = CacheConfig {
            max_entries: 64,
            default_ttl_seconds: 0,
            cleanup_interval_seconds: 0,
            persist_path: None,
        };
        let runner = ScannerRunner::new(config, 8);
        let started = Instant::now();
        let report = runner.scan("benchmark".to_string()).await?;
        let elapsed_ms = started.elapsed().as_secs_f64() * 1000.0;
        durations.push(elapsed_ms);
        println!(
            "scan {iteration}: {elapsed_ms:.2} ms (os={}, cpu_cores={}, ram_total_mb={}, probes={})",
            report.os_id,
            report.cpu_cores,
            report.ram_total_mb,
            runner.cache_entries()
        );
    }

    let mean_ms = durations.iter().sum::<f64>() / durations.len() as f64;
    println!("mean: {mean_ms:.2} ms over {iterations} iteration(s)");
    Ok(())
}
