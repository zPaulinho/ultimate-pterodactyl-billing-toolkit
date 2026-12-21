//! Cross-platform system probes.
//!
//! Structured values are gathered natively through `sysinfo` and direct file
//! reads. External commands are only used where no portable native API is
//! available (installed package versions, service managers, listening ports,
//! network addresses) and every command failure degrades gracefully to an
//! empty/unknown value instead of failing the whole scan.

use crate::models::ProbeResult;
use crate::ScannerError;
use futures::future::BoxFuture;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::process::Stdio;
use std::time::{Duration, Instant};
use sysinfo::{Disks, Networks, System};
use tokio::process::Command;

pub type ProbeFuture = BoxFuture<'static, Result<String, ScannerError>>;
pub type ProbeFactory = fn() -> ProbeFuture;

/// Registry of every probe name and its factory.
pub fn probe_registry() -> Vec<(&'static str, ProbeFactory)> {
    vec![
        ("os_release", probe_os_release),
        ("kernel_arch", probe_kernel_arch),
        ("cpu", probe_cpu),
        ("memory", probe_memory),
        ("disk", probe_disk),
        ("net_ifaces", probe_net_ifaces),
        ("dns", probe_dns),
        ("virt", probe_virt),
        ("cmdline", probe_cmdline),
        ("versions", probe_versions),
        ("php_mods", probe_php_mods),
        ("ports", probe_ports),
        ("services", probe_services),
        ("existing_apps", probe_existing_apps),
        ("privileges", probe_privileges),
    ]
}

/// Run every probe once without consulting a cache (useful for diagnostics).
pub async fn run_all_probes() -> Vec<ProbeResult> {
    let futures = probe_registry()
        .into_iter()
        .map(|(name, factory)| async move {
            let start = Instant::now();
            let result = factory().await;
            let duration_ms = start.elapsed().as_millis() as u64;
            match result {
                Ok(output) => ProbeResult {
                    name: name.to_string(),
                    success: true,
                    output,
                    error: None,
                    duration_ms,
                },
                Err(error) => ProbeResult {
                    name: name.to_string(),
                    success: false,
                    output: String::new(),
                    error: Some(error.to_string()),
                    duration_ms,
                },
            }
        });
    futures::future::join_all(futures).await
}

// ---------------------------------------------------------------------------
// Command helpers
// ---------------------------------------------------------------------------

/// Run a command and return `(success, combined_text)`.
///
/// Both stdout and stderr are kept because some tools (`nginx -v`, older
/// `systemd-detect-virt`) write meaningful text to stderr. `None` means the
/// executable could not be spawned at all.
async fn run_raw(program: &str, args: &[&str]) -> Option<(bool, String)> {
    let mut command = Command::new(program);
    command.args(args);
    command.stdin(Stdio::null());
    command.stdout(Stdio::piped());
    command.stderr(Stdio::piped());
    command.kill_on_drop(true);
    // External probes are best-effort; a stuck tool must never stall a scan.
    let output = tokio::time::timeout(Duration::from_secs(5), command.output())
        .await
        .ok()?
        .ok()?;
    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    let text = if stdout.is_empty() { stderr } else { stdout };
    Some((output.status.success(), text))
}

/// Return the trimmed text of a successful command, if it produced any.
async fn run_text(program: &str, args: &[&str]) -> Option<String> {
    match run_raw(program, args).await {
        Some((true, text)) if !text.is_empty() => Some(text),
        _ => None,
    }
}

// ---------------------------------------------------------------------------
// Parsing helpers (pure functions, unit-tested below)
// ---------------------------------------------------------------------------

/// Parse `/etc/os-release` content into key/value pairs.
pub fn parse_os_release(content: &str) -> HashMap<String, String> {
    let mut parsed = HashMap::new();
    for line in content.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if let Some((key, value)) = line.split_once('=') {
            let cleaned = value
                .trim()
                .trim_matches('"')
                .trim_matches('\'')
                .to_string();
            parsed.insert(key.trim().to_string(), cleaned);
        }
    }
    parsed
}

/// Normalize CPU architecture names to the Python controller convention.
pub fn normalize_arch(raw: &str) -> String {
    match raw.trim().to_lowercase().as_str() {
        "x86_64" | "amd64" => "amd64".to_string(),
        "aarch64" | "arm64" => "arm64".to_string(),
        "i386" | "i686" | "x86" => "386".to_string(),
        "" => "unknown".to_string(),
        other => other.to_string(),
    }
}

/// Extract the first version-like token (digits and dots, at least `x.y`)
/// from free-form command output. Handles prefixes such as `v2.29.7`,
/// `nginx/1.24.0` and suffixes such as `10.11.8-MariaDB`.
pub fn parse_version_token(token: &str) -> Option<String> {
    let start = token.find(|c: char| c.is_ascii_digit())?;
    let candidate: String = token[start..]
        .chars()
        .take_while(|c| c.is_ascii_digit() || *c == '.')
        .collect();
    let trimmed = candidate.trim_matches('.');
    if trimmed.contains('.') && trimmed.chars().any(|c| c.is_ascii_digit()) {
        let parts: Vec<&str> = trimmed.split('.').collect();
        if parts.len() >= 2 && parts.iter().all(|p| !p.is_empty()) {
            return Some(trimmed.to_string());
        }
    }
    None
}

/// Extract a version from arbitrary command output, optionally starting after
/// a marker word (for outputs that contain more than one version token).
pub fn extract_version_after(text: &str, marker: Option<&str>) -> Option<String> {
    let source = match marker {
        Some(m) => text.split_once(m).map(|(_, rest)| rest).unwrap_or(text),
        None => text,
    };
    source.split_whitespace().find_map(parse_version_token)
}

/// Parse listening ports from `ss`, `netstat`, `lsof` or Windows `netstat`
/// output. Returns a sorted, deduplicated list.
pub fn parse_listening_ports(output: &str) -> Vec<u16> {
    let mut ports = Vec::new();
    for line in output.lines() {
        let upper = line.to_ascii_uppercase();
        if !upper.contains("LISTEN") {
            continue;
        }
        let tokens: Vec<&str> = line.split_whitespace().collect();

        // lsof: ... TCP 127.0.0.1:5432 (LISTEN)
        if let Some(idx) = tokens.iter().position(|t| *t == "(LISTEN)") {
            if idx > 0 {
                if let Some(port) = port_from_address(tokens[idx - 1]) {
                    ports.push(port);
                    continue;
                }
            }
        }

        // ss / netstat / Windows netstat: the first address-like token after
        // the state/queue columns is the local address.
        for token in &tokens {
            if let Some(port) = port_from_address(token) {
                ports.push(port);
                break;
            }
        }
    }
    ports.sort_unstable();
    ports.dedup();
    ports
}

fn port_from_address(token: &str) -> Option<u16> {
    let token = token.trim();
    if token.is_empty() || token == "*" || token == "*:*" || token == "*.*" {
        return None;
    }
    let port_part = if let Some((_, right)) = token.rsplit_once(':') {
        right
    } else if token.contains('.') {
        // BSD/macOS netstat uses `127.0.0.1.22` / `*.*`.
        token.rsplit_once('.').map(|(_, right)| right)?
    } else {
        return None;
    };
    let port_part = port_part.trim_matches(|c: char| !c.is_ascii_digit());
    if port_part.is_empty() {
        return None;
    }
    port_part.parse::<u16>().ok().filter(|p| *p > 0)
}

/// Parse `ifconfig -a` output into interface name -> IP addresses.
pub fn parse_ifconfig_addresses(output: &str) -> HashMap<String, Vec<String>> {
    let mut map: HashMap<String, Vec<String>> = HashMap::new();
    let mut current: Option<String> = None;
    for line in output.lines() {
        if !line.starts_with(char::is_whitespace) && !line.trim().is_empty() {
            let name = line
                .split(|c: char| c == ':' || c.is_whitespace())
                .next()
                .unwrap_or("")
                .to_string();
            if !name.is_empty() {
                map.entry(name.clone()).or_default();
                current = Some(name);
            }
            continue;
        }
        let Some(iface) = current.as_ref() else {
            continue;
        };
        let tokens: Vec<&str> = line.split_whitespace().collect();
        if tokens.len() >= 2 && (tokens[0] == "inet" || tokens[0] == "inet6") {
            let addr = tokens[1].split('%').next().unwrap_or(tokens[1]).to_string();
            if !addr.is_empty() {
                map.entry(iface.clone()).or_default().push(addr);
            }
        }
    }
    for addrs in map.values_mut() {
        addrs.dedup();
    }
    map
}

/// Parse `ip -j addr show` JSON output into interface name -> IP addresses.
pub fn parse_ip_json_addresses(output: &str) -> HashMap<String, Vec<String>> {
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
        let mut addrs = Vec::new();
        if let Some(addr_info) = iface["addr_info"].as_array() {
            for addr in addr_info {
                if let Some(local) = addr["local"].as_str() {
                    addrs.push(local.to_string());
                }
            }
        }
        map.entry(name.to_string()).or_insert(addrs);
    }
    map
}

// ---------------------------------------------------------------------------
// Probes
// ---------------------------------------------------------------------------

pub fn probe_os_release() -> ProbeFuture {
    Box::pin(async move {
        if let Ok(content) = tokio::fs::read_to_string("/etc/os-release").await {
            if !content.trim().is_empty() {
                let parsed = parse_os_release(&content);
                return Ok(json!({
                    "id": parsed.get("ID").cloned().unwrap_or_default(),
                    "name": parsed.get("NAME").cloned().unwrap_or_default(),
                    "version": parsed.get("VERSION_ID").cloned().unwrap_or_default(),
                    "pretty": parsed
                        .get("PRETTY_NAME")
                        .cloned()
                        .or_else(|| parsed.get("NAME").cloned())
                        .unwrap_or_default(),
                })
                .to_string());
            }
        }

        // Non-Linux hosts (macOS, Windows, BSD): derive from sysinfo.
        let os = std::env::consts::OS;
        let id = os;
        let name = System::name().unwrap_or_else(|| os.to_string());
        let version = System::os_version().unwrap_or_default();
        let pretty = System::long_os_version()
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| format!("{name} {version}").trim().to_string());
        Ok(json!({
            "id": id,
            "name": name,
            "version": version,
            "pretty": pretty,
        })
        .to_string())
    })
}

pub fn probe_kernel_arch() -> ProbeFuture {
    Box::pin(async move {
        let kernel = match System::kernel_version().filter(|k| !k.trim().is_empty()) {
            Some(k) => k,
            None => run_text("uname", &["-r"]).await.unwrap_or_default(),
        };
        let arch = normalize_arch(std::env::consts::ARCH);
        Ok(json!({ "kernel": kernel, "arch": arch }).to_string())
    })
}

pub fn probe_cpu() -> ProbeFuture {
    Box::pin(async move {
        let sys = System::new_all();
        let cpus = sys.cpus();
        let model = cpus
            .first()
            .map(|cpu| cpu.brand().trim().to_string())
            .filter(|brand| !brand.is_empty())
            .unwrap_or_else(|| "Unknown".to_string());
        // The Python probe counts CPUs with `nproc` (logical processors), so
        // scanner parity uses logical CPU count here. The hardware crate
        // reports physical cores and threads separately.
        let cores = cpus.len().max(1);
        Ok(json!({ "model": model, "cores": cores }).to_string())
    })
}

pub fn probe_memory() -> ProbeFuture {
    Box::pin(async move {
        let sys = System::new_all();
        let total_mb = sys.total_memory() / (1024 * 1024);
        let available_mb = sys.available_memory() / (1024 * 1024);
        Ok(json!({ "total_mb": total_mb, "available_mb": available_mb }).to_string())
    })
}

pub fn probe_disk() -> ProbeFuture {
    Box::pin(async move {
        let disks = Disks::new_with_refreshed_list();
        let list = disks.list();
        let root_candidates = ["/", "C:\\", "C:/"];
        let chosen = list
            .iter()
            .find(|disk| {
                let mount = disk.mount_point().to_string_lossy();
                root_candidates
                    .iter()
                    .any(|candidate| mount == *candidate || mount.starts_with("/"))
            })
            .or_else(|| list.first());

        let (total_gb, available_gb, filesystem) = match chosen {
            Some(disk) => {
                let total = disk.total_space() as f64 / (1024_f64 * 1024.0 * 1024.0);
                let available = disk.available_space() as f64 / (1024_f64 * 1024.0 * 1024.0);
                let fs = disk.file_system().to_string_lossy();
                let fs = if fs.trim().is_empty() {
                    "unknown".to_string()
                } else {
                    fs.to_string()
                };
                (
                    (total * 100.0).round() / 100.0,
                    (available * 100.0).round() / 100.0,
                    fs,
                )
            }
            None => (0.0, 0.0, "unknown".to_string()),
        };
        Ok(json!({
            "total_gb": total_gb,
            "available_gb": available_gb,
            "root_filesystem": filesystem,
        })
        .to_string())
    })
}

pub fn probe_net_ifaces() -> ProbeFuture {
    Box::pin(async move {
        let networks = Networks::new_with_refreshed_list();
        let mut names: Vec<String> = networks.list().keys().cloned().collect();
        names.sort();

        let mut addresses: HashMap<String, Vec<String>> = HashMap::new();
        match std::env::consts::OS {
            "linux" => {
                if let Some(out) = run_text("ip", &["-j", "addr", "show"]).await {
                    addresses.extend(parse_ip_json_addresses(&out));
                }
            }
            "macos" => {
                if let Some(out) = run_text("ifconfig", &["-a"]).await {
                    addresses.extend(parse_ifconfig_addresses(&out));
                }
            }
            _ => {}
        }

        for name in addresses.keys() {
            if !names.contains(name) {
                names.push(name.clone());
            }
        }
        names.sort();
        names.dedup();

        let entries: Vec<Value> = names
            .into_iter()
            .map(|name| {
                let addrs = addresses.remove(&name).unwrap_or_default();
                let addr_info: Vec<Value> = addrs
                    .into_iter()
                    .map(|local| json!({ "local": local }))
                    .collect();
                json!({ "ifname": name, "addr_info": addr_info })
            })
            .collect();
        Ok(serde_json::to_string(&entries)?)
    })
}

pub fn probe_dns() -> ProbeFuture {
    Box::pin(async move {
        match tokio::fs::read_to_string("/etc/resolv.conf").await {
            Ok(content) => Ok(content),
            Err(_) => Ok(String::new()),
        }
    })
}

pub fn probe_virt() -> ProbeFuture {
    Box::pin(async move {
        let virt = match std::env::consts::OS {
            "linux" => match run_raw("systemd-detect-virt", &[]).await {
                Some((_, text)) if !text.trim().is_empty() => text.trim().to_lowercase(),
                _ => "unknown".to_string(),
            },
            "macos" => match run_raw("sysctl", &["-n", "kern.hv_vmm_present"]).await {
                Some((true, text)) if text.trim() == "1" => "hypervisor".to_string(),
                Some((true, _)) => "none".to_string(),
                _ => "unknown".to_string(),
            },
            _ => "unknown".to_string(),
        };
        Ok(virt)
    })
}

pub fn probe_cmdline() -> ProbeFuture {
    Box::pin(async move {
        Ok(tokio::fs::read_to_string("/proc/cmdline")
            .await
            .unwrap_or_default()
            .trim()
            .to_string())
    })
}

pub fn probe_versions() -> ProbeFuture {
    Box::pin(async move {
        let mut versions = serde_json::Map::new();

        if let Some(line) =
            run_text("docker", &["version", "--format", "{{.Server.Version}}"]).await
        {
            if let Some(version) = extract_version_after(&line, None) {
                versions.insert("docker".into(), json!(version));
            }
        }
        if !versions.contains_key("docker") {
            // The daemon may be unavailable while the CLI is installed.
            if let Some(line) = run_text("docker", &["--version"]).await {
                if let Some(version) = extract_version_after(&line, None) {
                    versions.insert("docker".into(), json!(version));
                }
            }
        }
        if let Some(line) = run_text("docker", &["compose", "version", "--short"]).await {
            if let Some(version) = extract_version_after(&line, None) {
                versions.insert("docker_compose".into(), json!(version));
            }
        }
        if let Some(line) = run_text("mariadb", &["--version"]).await {
            if let Some(version) = extract_version_after(&line, Some("Distrib"))
                .or_else(|| extract_version_after(&line, None))
            {
                versions.insert("mariadb".into(), json!(version));
            }
        }
        if let Some(line) = run_text("mysql", &["--version"]).await {
            let lower = line.to_lowercase();
            if lower.contains("mariadb") {
                if !versions.contains_key("mariadb") {
                    if let Some(version) = extract_version_after(&line, Some("Distrib"))
                        .or_else(|| extract_version_after(&line, None))
                    {
                        versions.insert("mariadb".into(), json!(version));
                    }
                }
            } else if let Some(version) = extract_version_after(&line, None) {
                versions.insert("mysql".into(), json!(version));
            }
        }
        if let Some(line) = run_text("redis-server", &["--version"]).await {
            if let Some(version) = extract_version_after(&line, None) {
                versions.insert("redis".into(), json!(version));
            }
        }
        if let Some(line) = run_text("nginx", &["-v"]).await {
            if let Some(version) = extract_version_after(&line, None) {
                versions.insert("nginx".into(), json!(version));
            }
        }
        if let Some(output) = run_text("php", &["-v"]).await {
            let version = output
                .lines()
                .map(str::trim)
                .find(|line| {
                    !line.contains("Warning")
                        && !line.contains("Error")
                        && !line.contains("Notice")
                        && (line.starts_with("PHP ") || line.contains("(cli)"))
                })
                .and_then(|line| {
                    extract_version_after(line, Some("PHP"))
                        .or_else(|| extract_version_after(line, None))
                });
            if let Some(version) = version {
                versions.insert("php".into(), json!(version));
            }
        }

        Ok(Value::Object(versions).to_string())
    })
}

pub fn probe_php_mods() -> ProbeFuture {
    Box::pin(async move {
        let mut modules: Vec<String> = Vec::new();
        if let Some(output) = run_text("php", &["-m"]).await {
            for line in output.lines() {
                let trimmed = line.trim();
                if trimmed.is_empty() || trimmed.starts_with('[') {
                    continue;
                }
                let lower = trimmed.to_lowercase();
                if lower.contains("warning")
                    || lower.contains("error")
                    || lower.contains("notice")
                    || lower.contains("deprecated")
                {
                    continue;
                }
                if lower == "php" || lower.starts_with("php ") {
                    continue;
                }
                modules.push(trimmed.to_lowercase());
            }
        }
        modules.sort();
        modules.dedup();
        Ok(serde_json::to_string(&modules)?)
    })
}

pub fn probe_ports() -> ProbeFuture {
    Box::pin(async move {
        let raw = match std::env::consts::OS {
            "macos" => run_raw("lsof", &["-nP", "-iTCP", "-sTCP:LISTEN"]).await,
            "windows" => run_raw("netstat", &["-ano", "-p", "tcp"]).await,
            _ => match run_raw("ss", &["-tln"]).await {
                Some(result) => Some(result),
                None => run_raw("netstat", &["-tln"]).await,
            },
        };
        let ports = raw
            .map(|(_, text)| parse_listening_ports(&text))
            .unwrap_or_default();
        Ok(serde_json::to_string(&ports)?)
    })
}

pub fn probe_services() -> ProbeFuture {
    Box::pin(async move {
        let services: Vec<String> = match std::env::consts::OS {
            "linux" => run_raw(
                "systemctl",
                &[
                    "list-units",
                    "--type=service",
                    "--state=running",
                    "--no-legend",
                    "--no-pager",
                ],
            )
            .await
            .map(|(_, text)| {
                text.lines()
                    .filter_map(|line| line.split_whitespace().next().map(str::to_string))
                    .filter(|name| !name.is_empty())
                    .collect()
            })
            .unwrap_or_default(),
            "macos" => run_raw("launchctl", &["list"]).await
                .map(|(_, text)| {
                    text.lines()
                        .filter_map(|line| {
                            let parts: Vec<&str> = line.split_whitespace().collect();
                            if parts.len() >= 3
                                && parts[0].parse::<u32>().is_ok()
                                && parts[1] == "0"
                            {
                                Some(parts[2].to_string())
                            } else {
                                None
                            }
                        })
                        .take(100)
                        .collect()
                })
                .unwrap_or_default(),
            "windows" => run_raw(
                "powershell",
                &[
                    "-NoProfile",
                    "-Command",
                    "Get-Service | Where-Object {$_.Status -eq 'Running'} | Select-Object -ExpandProperty Name",
                ],
            )
            .await
            .map(|(_, text)| {
                text.lines()
                    .map(str::trim)
                    .filter(|line| !line.is_empty())
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default(),
            _ => Vec::new(),
        };
        Ok(serde_json::to_string(&services)?)
    })
}

pub fn probe_existing_apps() -> ProbeFuture {
    Box::pin(async move {
        let mut apps: Vec<&str> = Vec::new();
        for (path, key) in [
            ("/var/www/pterodactyl/artisan", "pterodactyl_v1"),
            ("/var/www/pterodactyl-v2/artisan", "pterodactyl_v2"),
            ("/usr/local/bin/wings", "wings"),
            ("/etc/pterodactyl/config.yml", "wings"),
            ("/var/www/paymenter/artisan", "paymenter"),
        ] {
            if tokio::fs::metadata(path).await.is_ok() && !apps.contains(&key) {
                apps.push(key);
            }
        }
        Ok(serde_json::to_string(&apps)?)
    })
}

pub fn probe_privileges() -> ProbeFuture {
    Box::pin(async move {
        let is_root = if cfg!(target_os = "windows") {
            run_raw("net", &["session"])
                .await
                .map(|(success, _)| success)
                .unwrap_or(false)
        } else {
            run_raw("id", &["-u"])
                .await
                .map(|(success, text)| success && text.trim() == "0")
                .unwrap_or(false)
        };
        Ok(json!({ "is_root": is_root }).to_string())
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_os_release_variants() {
        let parsed = parse_os_release(
            "NAME=\"Ubuntu\"\nID=ubuntu\nVERSION_ID='24.04'\n# comment\nPRETTY_NAME=\"Ubuntu 24.04 LTS\"\n",
        );
        assert_eq!(parsed.get("ID").map(String::as_str), Some("ubuntu"));
        assert_eq!(parsed.get("VERSION_ID").map(String::as_str), Some("24.04"));
        assert_eq!(
            parsed.get("PRETTY_NAME").map(String::as_str),
            Some("Ubuntu 24.04 LTS")
        );
    }

    #[test]
    fn extracts_versions_from_command_output() {
        assert_eq!(
            extract_version_after("Docker version 27.3.1, build ce12230", None).as_deref(),
            Some("27.3.1")
        );
        assert_eq!(
            extract_version_after("v2.29.7", None).as_deref(),
            Some("2.29.7")
        );
        assert_eq!(
            extract_version_after(
                "mariadb  Ver 15.1 Distrib 10.11.8-MariaDB, for debian-linux-gnu",
                Some("Distrib")
            )
            .as_deref(),
            Some("10.11.8")
        );
        assert_eq!(
            extract_version_after("Redis server v=7.0.15 sha=00000000:0", None).as_deref(),
            Some("7.0.15")
        );
        assert_eq!(
            extract_version_after("nginx version: nginx/1.24.0 (Ubuntu)", None).as_deref(),
            Some("1.24.0")
        );
        assert_eq!(
            extract_version_after("PHP 8.3.12 (cli) (built: Sep 27 2024)", Some("PHP")).as_deref(),
            Some("8.3.12")
        );
        assert_eq!(extract_version_after("no version here", None), None);
    }

    #[test]
    fn parses_ports_from_ss_netstat_and_lsof() {
        let ss = "State Recv-Q Send-Q Local Address:Port Peer Address:Port\nLISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 511 [::]:80 [::]:*\n";
        assert_eq!(parse_listening_ports(ss), vec![22, 80]);

        let lsof = "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\nnginx 12 root 6u IPv4 0x1 0t0 TCP *:443 (LISTEN)\nredis 14 redis 7u IPv4 0x2 0t0 TCP 127.0.0.1:6379 (LISTEN)\n";
        assert_eq!(parse_listening_ports(lsof), vec![443, 6379]);

        let mac_netstat = "tcp4 0 0 127.0.0.1.5432 *.* LISTEN\ntcp6 0 0 *.22 *.* LISTEN\n";
        assert_eq!(parse_listening_ports(mac_netstat), vec![22, 5432]);

        let windows = "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       123\n  UDP    0.0.0.0:53             *:*                                   456\n";
        assert_eq!(parse_listening_ports(windows), vec![135]);
    }

    #[test]
    fn parses_ifconfig_and_ip_json_addresses() {
        let ifconfig = "lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384\n\tinet 127.0.0.1 netmask 0xff000000\n\tinet6 ::1 prefixlen 128\nen0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n\tinet 192.168.1.20 netmask 0xffffff00 broadcast 192.168.1.255\n\tinet6 fe80::1%en0 prefixlen 64 secured scopeid 0x4\n";
        let parsed = parse_ifconfig_addresses(ifconfig);
        assert_eq!(
            parsed.get("lo0").unwrap(),
            &vec!["127.0.0.1".to_string(), "::1".to_string()]
        );
        assert_eq!(parsed.get("en0").unwrap()[0], "192.168.1.20");
        assert_eq!(parsed.get("en0").unwrap()[1], "fe80::1");

        let ip_json =
            r#"[{"ifname":"eth0","addr_info":[{"local":"10.0.0.5"},{"local":"fe80::2"}]}]"#;
        let parsed_ip = parse_ip_json_addresses(ip_json);
        assert_eq!(parsed_ip.get("eth0").unwrap().len(), 2);
    }

    #[test]
    fn normalizes_architectures() {
        assert_eq!(normalize_arch("x86_64"), "amd64");
        assert_eq!(normalize_arch("aarch64"), "arm64");
        assert_eq!(normalize_arch("arm64"), "arm64");
        assert_eq!(normalize_arch("riscv64"), "riscv64");
        assert_eq!(normalize_arch(""), "unknown");
    }
}
