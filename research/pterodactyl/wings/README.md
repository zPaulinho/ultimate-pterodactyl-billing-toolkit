# Pterodactyl Wings Technical Research

- **Latest Verified Stable Release:** `v1.13.6` (released 2026-12-01)
- **Compatibility:** Compatible with **both** Pterodactyl Panel v1.x and Pterodactyl Panel v2.0 (no separate Wings v2 branch exists).
- **Primary Sources:**
  - https://github.com/pterodactyl/wings/releases
  - https://pterodactyl.io/wings/1.0/installing.html
  - https://docs.pterodactyl.io/

## 1. Architecture & Role
- Written in Go; runs on each compute node that hosts game server containers.
- Communicates directly with the host Docker daemon via `/var/run/docker.sock`.
- Exposes HTTP/HTTPS REST + WebSocket API (default port `8080`, or `443` behind reverse proxy) and built-in SFTP server (default port `2022`).

## 2. Host & Virtualization Requirements
- **Operating Systems:**
  - Ubuntu: 22.04 LTS, 24.04 LTS, 26.04 LTS
  - Debian: 11 (v1 docs), 12, 13
  - RHEL / Rocky / AlmaLinux: 8, 9 (supported in v1 ecosystem)
  - Windows / macOS: **Not supported** for production Wings nodes.
- **Virtualization:**
  - Supported: Bare metal (`none`) or **KVM** (`systemd-detect-virt`).
  - Unsupported / High-Failure Risk: OpenVZ, Virtuozzo, and unprivileged LXC without nested virtualization and cgroup/swap capabilities.
- **Kernel Swap Accounting:**
  - Kernels < 6.1 require `swapaccount=1` in `/etc/default/grub` (`GRUB_CMDLINE_LINUX_DEFAULT`) followed by `update-grub` and reboot; Linux kernels >= 6.1 enable swap accounting by default.
- **Dependencies:** Docker Engine (enabled on boot), `curl`, TLS certificates (Let's Encrypt/Certbot or custom CA) when Panel uses HTTPS.

## 3. Deployment Methods
1. **Native systemd service (Official primary method):**
   - Binary installed to `/usr/local/bin/wings` (`chmod u+x`).
   - Config at `/etc/pterodactyl/config.yml` (generated via Panel Node Configuration or `wings configure --panel-url ... --token ... --node ...`).
   - Managed via `/etc/systemd/system/wings.service`.
2. **Docker Compose (`ghcr.io/pterodactyl/wings`):**
   - Used in container-first hosts/homelabs; requires bind-mounting `/var/run/docker.sock`, `/var/lib/docker/containers/`, `/var/lib/pterodactyl/`, `/etc/pterodactyl/`, `/var/log/pterodactyl/`, `/tmp/pterodactyl/`, and mapping ports `8080` and `2022`.

## 4. Known Pitfalls & Diagnostics
- **Cloudflare Proxy ("Orange Cloud"):** Breaks Wings WebSocket/HTTP streaming and large transfers; Wings FQDN must be DNS-only ("Grey Cloud").
- **TLS / x509 Errors:** Panel HTTPS requires Wings HTTPS with a valid trusted certificate matching the Node FQDN; mixed-content HTTP Wings on HTTPS Panel is rejected by browsers for console WebSockets.
- **Offline Node Impact:** Unreachable Wings endpoints can trigger 502/504 timeouts in Panel UI/API calls; post-install validation must verify Panel <-> Wings heartbeat and port `8080`/`2022` reachability.
