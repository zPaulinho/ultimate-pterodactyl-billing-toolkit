use hosting_deployer_hardware::HardwareDetector;

#[tokio::test]
async fn detects_cpu_memory_and_storage() {
    let mut detector = HardwareDetector::new();
    let report = detector
        .detect()
        .await
        .expect("hardware detection should succeed");

    assert!(!report.cpu.model.is_empty(), "CPU model should be detected");
    assert!(report.cpu.cores >= 1);
    assert!(report.cpu.threads >= report.cpu.cores);
    assert!(report.memory.total_bytes > 0, "total memory should be > 0");
    assert!(
        !report.storage.is_empty(),
        "at least one storage device expected"
    );
    assert!(!report.timestamp.is_empty());
}

#[tokio::test]
async fn capability_analysis_is_bounded() {
    let mut detector = HardwareDetector::new();
    let report = detector.detect().await.unwrap();
    let analysis = report.analyze_capabilities();
    assert!(analysis.score <= 100);
    assert!(!analysis.recommended_workloads.is_empty() || !analysis.warnings.is_empty());
}

#[test]
fn gpu_and_network_fields_are_optional() {
    use hosting_deployer_hardware::{GpuInfo, NetworkInterface};
    // Types must remain constructible/serializable for platform fallbacks.
    let iface = NetworkInterface {
        name: "lo".into(),
        mac_address: String::new(),
        ipv4_addresses: vec!["127.0.0.1".into()],
        ipv6_addresses: vec![],
        speed_mbps: 0,
        duplex: "unknown".into(),
        mtu: 1500,
        is_up: true,
        is_virtual: false,
        driver: None,
    };
    assert!(serde_json::to_string(&iface).unwrap().contains("127.0.0.1"));
    let gpu = GpuInfo {
        name: "test".into(),
        vendor: "test".into(),
        memory_bytes: 0,
        driver_version: String::new(),
        compute_capability: None,
    };
    assert_eq!(gpu.memory_bytes, 0);
}
