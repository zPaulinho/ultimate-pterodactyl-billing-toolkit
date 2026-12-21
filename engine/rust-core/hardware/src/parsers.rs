//! Pure parsing helpers for hardware detection.

use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::path::Path;

#[derive(Debug, Default, Clone, PartialEq)]
pub struct IfaceAddrs {
    pub ipv4: Vec<String>,
    pub ipv6: Vec<String>,
    pub mtu: Option<u32>,
    pub is_up: Option<bool>,
}

/// Normalize CPU architecture names used in reports.
pub fn normalize_arch(raw: &str) -> String {
    match raw.trim().to_lowercase().as_str() {
        "x86_64" | "amd64" => "amd64".to_string(),
        "aarch64" | "arm64" => "arm64".to_string(),
        "i386" | "i686" | "x86" => "386".to_string(),
        "" => "unknown".to_string(),
        other => other.to_string(),
    }
}

/// Parse a sysfs cache size such as `32K`, `1M` or plain kilobytes.
pub fn parse_cache_size_kb(raw: &str) -> u64 {
    let value = raw.trim().to_uppercase();
    if value.is_empty() {
        return 0;
    }
    let (digits, multiplier) = if let Some(rest) = value.strip_suffix('K') {
        (rest, 1)
    } else if let Some(rest) = value.strip_suffix('M') {
        (rest, 1024)
    } else {
        (value.as_str(), 1)
    };
    digits
        .trim()
        .parse::<u64>()
        .map(|n| n.saturating_mul(multiplier))
        .unwrap_or(0)
}

/// Convert a byte count into kilobytes.
pub fn bytes_to_kb(bytes: u64) -> u64 {
    bytes / 1024
}

/// Parse CPU feature flags from `/proc/cpuinfo`.
pub fn parse_cpuinfo_flags(cpuinfo: &str) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut flags = Vec::new();
    for line in cpuinfo.lines() {
        let trimmed = line.trim();
        let Some((key, value)) = trimmed.split_once(':') else {
            continue;
        };
        let key = key.trim();
        if !key.eq_ignore_ascii_case("flags") && !key.eq_ignore_ascii_case("features") {
            continue;
        }
        for token in value.split_whitespace() {
            let lower = token.to_lowercase();
            if seen.insert(lower.clone()) {
                flags.push(lower);
            }
        }
        break;
    }
    flags
}

/// Parse macOS `sysctl` feature output (whitespace separated flags).
pub fn parse_sysctl_features(output: &str) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut features = Vec::new();
    for token in output.split_whitespace() {
        let lower = token.to_lowercase();
        if !lower.is_empty() && seen.insert(lower.clone()) {
            features.push(lower);
        }
    }
    features
}

/// Read Linux sysfs cache information under `cache_root`.
/// Returns `(l1_kb, l2_kb, l3_kb)`.
pub fn parse_linux_caches(cache_root: &Path) -> (u64, u64, u64) {
    let mut l1 = 0u64;
    let mut l2 = 0u64;
    let mut l3 = 0u64;
    let Ok(entries) = std::fs::read_dir(cache_root) else {
        return (0, 0, 0);
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(level_raw) = std::fs::read_to_string(path.join("level")) else {
            continue;
        };
        let Ok(level) = level_raw.trim().parse::<u32>() else {
            continue;
        };
        let size = std::fs::read_to_string(path.join("size"))
            .map(|raw| parse_cache_size_kb(&raw))
            .unwrap_or(0);
        match level {
            1 => l1 = l1.saturating_add(size),
            2 => l2 = l2.saturating_add(size),
            3 => l3 = l3.saturating_add(size),
            _ => {}
        }
    }
    (l1, l2, l3)
}

/// Parse `ifconfig -a` output into interface address information.
pub fn parse_ifconfig(output: &str) -> HashMap<String, IfaceAddrs> {
    let mut map: HashMap<String, IfaceAddrs> = HashMap::new();
    let mut current: Option<String> = None;
    for line in output.lines() {
        if !line.starts_with(char::is_whitespace) && !line.trim().is_empty() {
            let name = line
                .split(|c: char| c == ':' || c.is_whitespace())
                .next()
                .unwrap_or("")
                .to_string();
            if name.is_empty() {
                continue;
            }
            let is_up = line
                .find('<')
                .and_then(|start| {
                    line[start..]
                        .find('>')
                        .map(|end| &line[start + 1..start + end])
                })
                .map(|flags| flags.split(',').any(|flag| flag.trim() == "UP"));
            let tokens: Vec<&str> = line.split_whitespace().collect();
            let mtu = tokens
                .iter()
                .position(|t| *t == "mtu")
                .and_then(|pos| tokens.get(pos + 1))
                .and_then(|v| v.parse::<u32>().ok());
            let info = IfaceAddrs {
                is_up,
                mtu,
                ..Default::default()
            };
            map.insert(name.clone(), info);
            current = Some(name);
            continue;
        }
        let Some(iface) = current.as_ref() else {
            continue;
        };
        let tokens: Vec<&str> = line.split_whitespace().collect();
        if tokens.len() < 2 {
            continue;
        }
        let addr = tokens[1].split('%').next().unwrap_or(tokens[1]).to_string();
        if addr.is_empty() {
            continue;
        }
        if let Some(entry) = map.get_mut(iface) {
            match tokens[0] {
                "inet" => {
                    if !entry.ipv4.contains(&addr) {
                        entry.ipv4.push(addr);
                    }
                }
                "inet6" if !entry.ipv6.contains(&addr) => {
                    entry.ipv6.push(addr);
                }
                _ => {}
            }
        }
    }
    map
}

/// Parse `ip -j addr show` output into interface address information.
pub fn parse_ip_json(output: &str) -> HashMap<String, IfaceAddrs> {
    let mut map = HashMap::new();
    let Ok(value) = serde_json::from_str::<Value>(output) else {
        return map;
    };
    let Some(interfaces) = value.as_array() else {
        return map;
    };
    for iface in interfaces {
        let Some(name) = iface["ifname"].as_str() else {
            continue;
        };
        let mtu = iface["mtu"].as_u64().map(|m| m as u32);
        let is_up = iface["operstate"]
            .as_str()
            .map(|state| state.eq_ignore_ascii_case("up") || state.eq_ignore_ascii_case("unknown"));
        let mut info = IfaceAddrs {
            mtu,
            is_up,
            ..Default::default()
        };
        if let Some(addr_info) = iface["addr_info"].as_array() {
            for entry in addr_info {
                let Some(local) = entry["local"].as_str() else {
                    continue;
                };
                match entry["family"].as_str().unwrap_or("") {
                    "inet" => info.ipv4.push(local.to_string()),
                    "inet6" => info.ipv6.push(local.to_string()),
                    _ => {}
                }
            }
        }
        map.insert(name.to_string(), info);
    }
    map
}

/// Decide whether a disk is a solid-state drive from `lsblk -dn -o NAME,ROTA`
/// output. Returns `Some(true)` for SSD (ROTA=0), `Some(false)` for HDD
/// (ROTA=1) and `None` when the device cannot be matched.
pub fn classify_rotation(lsblk_output: &str, disk_name: &str) -> Option<bool> {
    let cleaned = disk_name.trim().trim_start_matches("/dev/").to_lowercase();
    if cleaned.is_empty() {
        return None;
    }
    let stripped_digits = cleaned.trim_end_matches(|c: char| c.is_ascii_digit());
    let stripped_partition = stripped_digits.strip_suffix('p').unwrap_or(stripped_digits);
    let matches_target = |name: &str| {
        name == cleaned
            || name == stripped_digits
            || name == stripped_partition
            || cleaned.starts_with(&format!("{}p", name))
    };
    let mut best: Option<(usize, bool)> = None;
    for line in lsblk_output.lines() {
        let tokens: Vec<&str> = line.split_whitespace().collect();
        if tokens.len() < 2 {
            continue;
        }
        let name = tokens[0].trim_start_matches("/dev/").to_lowercase();
        let rota = tokens[1];
        let is_ssd = match rota {
            "0" => true,
            "1" => false,
            _ => continue,
        };
        if matches_target(&name) {
            let score = name.len();
            if best.map(|(current, _)| score > current).unwrap_or(true) {
                best = Some((score, is_ssd));
            }
        }
    }
    best.map(|(_, is_ssd)| is_ssd)
}

/// Parse `diskutil info <device>` output. Returns `(solid_state, protocol)`.
pub fn parse_diskutil(output: &str) -> (Option<bool>, Option<String>) {
    let mut solid_state = None;
    let mut protocol = None;
    for line in output.lines() {
        let Some((key, value)) = line.split_once(':') else {
            continue;
        };
        let key = key.trim();
        let value = value.trim();
        if key == "Solid State" {
            if value.starts_with("Yes") {
                solid_state = Some(true);
            } else if value.starts_with("No") {
                solid_state = Some(false);
            }
        } else if key == "Protocol" && !value.is_empty() {
            protocol = Some(value.to_string());
        }
    }
    (solid_state, protocol)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_cache_sizes() {
        assert_eq!(parse_cache_size_kb("32K"), 32);
        assert_eq!(parse_cache_size_kb("1M"), 1024);
        assert_eq!(parse_cache_size_kb("512"), 512);
        assert_eq!(parse_cache_size_kb("bogus"), 0);
        assert_eq!(bytes_to_kb(32768), 32);
    }

    #[test]
    fn parses_cpu_flags() {
        let info =
            "processor\t: 0\nflags\t\t: fpu vme sse2 avx2\n\nprocessor\t: 1\nflags\t\t: fpu sse2\n";
        assert_eq!(
            parse_cpuinfo_flags(info),
            vec!["fpu", "vme", "sse2", "avx2"]
        );
        assert_eq!(
            parse_sysctl_features("FPU SSE4.1 AVX2"),
            vec!["fpu", "sse4.1", "avx2"]
        );
    }

    #[test]
    fn parses_diskutil_output() {
        let text = "   Device Node: /dev/disk2s4s1\n   Protocol:          PCI\n   Solid State:       Yes\n";
        assert_eq!(parse_diskutil(text), (Some(true), Some("PCI".into())));
        assert_eq!(parse_diskutil("Solid State: No\n"), (Some(false), None));
        assert_eq!(parse_diskutil("nothing"), (None, None));
    }

    #[test]
    fn classifies_rotational_disks() {
        let lsblk = "sda 1\nnvme0n1 0\nsdb 0\n";
        assert_eq!(classify_rotation(lsblk, "sda"), Some(false));
        assert_eq!(classify_rotation(lsblk, "nvme0n1"), Some(true));
        assert_eq!(classify_rotation(lsblk, "sda1"), Some(false));
        assert_eq!(classify_rotation(lsblk, "nvme0n1p2"), Some(true));
        assert_eq!(classify_rotation(lsblk, "unknown"), None);
    }

    #[test]
    fn parses_ifconfig_and_ip_json() {
        let ifconfig = "en0: flags=8863<UP,BROADCAST,RUNNING> mtu 1500\n\tinet 192.168.1.20 netmask 0xffffff00\n\tinet6 fe80::1%en0 prefixlen 64\nlo0: flags=8049<UP,LOOPBACK,RUNNING> mtu 16384\n\tinet 127.0.0.1 netmask 0xff000000\n";
        let parsed = parse_ifconfig(ifconfig);
        let en0 = parsed.get("en0").unwrap();
        assert_eq!(en0.ipv4, vec!["192.168.1.20"]);
        assert_eq!(en0.ipv6, vec!["fe80::1"]);
        assert_eq!(en0.mtu, Some(1500));
        assert_eq!(en0.is_up, Some(true));

        let ip_json = r#"[{"ifname":"eth0","mtu":1500,"operstate":"UP","addr_info":[{"family":"inet","local":"10.0.0.5"},{"family":"inet6","local":"fe80::2"}]}]"#;
        let parsed_ip = parse_ip_json(ip_json);
        let eth0 = parsed_ip.get("eth0").unwrap();
        assert_eq!(eth0.ipv4, vec!["10.0.0.5"]);
        assert_eq!(eth0.ipv6, vec!["fe80::2"]);
        assert_eq!(eth0.is_up, Some(true));
    }

    #[test]
    fn normalizes_architecture() {
        assert_eq!(normalize_arch("x86_64"), "amd64");
        assert_eq!(normalize_arch("aarch64"), "arm64");
        assert_eq!(normalize_arch("riscv64"), "riscv64");
    }
}
