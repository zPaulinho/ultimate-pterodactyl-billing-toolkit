# Official Technical Sources Registry

All technical requirements, compatibility matrices, and architectural decisions in this project are grounded in the sources documented below. Unverified items are explicitly marked `[UNVERIFIED]`.

---

## 1. Pterodactyl Panel v1.x

### Source 1.1 — Pterodactyl Panel 1.0 Getting Started Documentation
- **Title:** Getting Started — Pterodactyl Panel 1.0 Documentation
- **URL:** https://pterodactyl.io/panel/1.0/getting_started.html
- **Source type:** Official project documentation
- **Date accessed:** 2026-12-18
- **Relevant version:** Pterodactyl Panel v1.x (`v1.11.x` – `v1.12.x`)
- **Technical information extracted:**
  - Supported Linux OSes: Ubuntu 22.04 LTS, Ubuntu 24.04 LTS; Debian 11 (Bullseye), 12 (Bookworm), 13 (Trixie); RHEL / Rocky Linux / AlmaLinux 8 and 9 (with extra repositories for PHP).
  - PHP 8.2 or 8.3 (recommended) with extensions: `cli`, `openssl`, `gd`, `mysql`, `PDO`, `mbstring`, `tokenizer`, `bcmath`, `xml`/`dom`, `curl`, `zip`, `fpm`.
  - Database: MySQL 5.7.22+ (8+ recommended) or MariaDB 10.2+.
  - Cache/Queue: Redis (`redis-server`), Nginx (recommended) or Apache/Caddy, Composer v2, `git`, `curl`, `tar`, `unzip`.
  - Queue worker via systemd (`pteroq.service`) and scheduler via cron (`php /var/www/pterodactyl/artisan schedule:run`).
- **Implementation decisions based on it:**
  - `pterodactyl/v1/` installer module enforces OS, PHP 8.2/8.3, required extensions, MariaDB/MySQL, Redis, Nginx, systemd `pteroq`, and cron validation before proceeding.

### Source 1.2 — Pterodactyl Panel GitHub Releases (`v1.11.0`, `v1.12.0`)
- **Title:** Releases · pterodactyl/panel
- **URL:** https://github.com/pterodactyl/panel/releases
- **Source type:** Official GitHub repository & releases
- **Date accessed:** 2026-12-18
- **Relevant version:** `v1.11.0` (2022-12-05), `v1.12.0` (2026-01-06)
- **Technical information extracted:**
  - `v1.12.0` resolved security CVEs (CVE-2025-68954, CVE-2025-69197, CVE-2025-69198), scheduled task execution issues, and acts as the required prerequisite milestone before upgrading to v2.0.
  - Distribution via `panel.tar.gz` release asset or container image `ghcr.io/pterodactyl/panel`.
- **Implementation decisions based on it:**
  - Version manager queries GitHub Releases API dynamically and prevents direct v1.11 -> v2.0 upgrades without stepping through `v1.12+` and following v2 migration procedures.

### Source 1.3 — Pterodactyl Panel 1.0 Additional Configuration (Database Hosts, Nodes, SSL)
- **Title:** Additional Configuration / Database Hosts — Pterodactyl Documentation
- **URL:** https://pterodactyl.io/panel/1.0/additional_configuration.html
- **Source type:** Official project documentation
- **Date accessed:** 2026-12-18
- **Relevant version:** Pterodactyl v1.x
- **Technical information extracted:**
  - Database hosts for customer servers require a dedicated MySQL/MariaDB user (`GRANT ALL PRIVILEGES ON *.* TO 'user'@'host' WITH GRANT OPTION`) and `bind-address = 0.0.0.0` (plus firewall restriction to Panel/Node IPs).
  - Panel internal database and customer Database Host are separate concerns.
- **Implementation decisions based on it:**
  - `pterodactyl/database_hosts/` enforces separation between internal Panel DB credentials and customer Database Host provisioning, defaulting host grant scope to specific Panel/Node IPs rather than `%` unless explicitly chosen by the user.

---

## 2. Pterodactyl Panel v2.0 & Marketplace

### Source 2.1 — Pterodactyl Panel v2.0 Documentation & Release (`v2.0.0`)
- **Title:** Pterodactyl 2.0 Documentation & `v2.0.0` GitHub Release
- **URL:** https://docs.pterodactyl.io/ and https://github.com/pterodactyl/panel/releases/tag/v2.0.0
- **Source type:** Official documentation and GitHub release
- **Date accessed:** 2026-12-18
- **Relevant version:** `v2.0.0-beta.1` (2026-10-14) through `v2.0.0` stable (December 2026)
- **Technical information extracted:**
  - Stack: Laravel 13, React 19, Vite, TanStack Router & Query, Tailwind CSS 4.
  - Native OS support: Ubuntu 22.04, 24.04, 26.04; Debian 12, 13.
  - PHP 8.3 or 8.4 + Composer 2; extensions include `intl` in addition to v1 extensions.
  - Database: MariaDB 10.11 or 11+, MySQL 8 or 9 (PostgreSQL and SQLite unsupported).
  - Docker: Official Panel image packages web app, Nginx, queue worker, and scheduler in one container; supports `AMD64` and `ARM64`; requires external MariaDB/MySQL and Redis plus persistent `/app/var` volume.
  - Built-in Extension SDK (`v2.0.0` contract), `.pteroext` package format (`php artisan p:extension:install <path|link>`), design-token theming without full frontend rebuilds, One-Click Egg Importer.
  - Upgrading from v1.x requires parallel directory deployment (`https://docs.pterodactyl.io/v2/upgrading/upgrading-from-v1`), not in-place `p:upgrade`.
- **Implementation decisions based on it:**
  - `pterodactyl/v2/` is completely isolated from `pterodactyl/v1/` with distinct compatibility constraints (PHP 8.3/8.4, MariaDB 10.11+/MySQL 8+, Debian 12/13), distinct extension installer (`p:extension:install`), and distinct upgrade workflow.

### Source 2.2 — Pterodactyl Marketplace
- **Title:** Pterodactyl Marketplace
- **URL:** https://pterodactyl.io/marketplace
- **Source type:** Official project marketplace
- **Date accessed:** 2026-12-18
- **Relevant version:** Pterodactyl Panel v2.0
- **Technical information extracted:**
  - Hosts official and community `.pteroext` extensions and themes for Panel 2.0.
  - Native CLI installation via `php artisan p:extension:install`.
  - `[UNVERIFIED]` Whether `pterodactyl.io/marketplace` exposes an unauthenticated public JSON REST API for automated discovery without HTML scraping or marketplace auth tokens.
- **Implementation decisions based on it:**
  - Implement pluggable extension adapters: official `.pteroext` CLI adapter for v2, manual/curated metadata catalog + URL/archive adapter, and explicit warning/opt-in isolation for v1 third-party modification frameworks (e.g., Blueprint), never assuming v2 `.pteroext` compatibility on v1.

### Source 2.3 — Pterodactyl Application & Client API Documentation
- **Title:** Pterodactyl API Reference (`docs.pterodactyl.io` & `dashflo.net`)
- **URL:** https://dashflo.net/docs/api/pterodactyl/v1/ and https://docs.pterodactyl.io/
- **Source type:** Official documentation & canonical community API reference
- **Date accessed:** 2026-12-18
- **Relevant version:** v1 & v2
- **Technical information extracted:**
  - Application API at `/api/application` (`ptla_` Bearer token), Client API at `/api/client` (`ptlc_` Bearer token).
  - Node CRUD (`/api/application/nodes`), Node config (`/api/application/nodes/{id}/configuration`), Allocations (`/api/application/nodes/{id}/allocations`), Database Hosts (`/api/application/database-hosts`).
  - **Breaking change in v2.0:** `/api/application/nests` and nest-grouped egg routes removed/deprecated (`404` on `/api/application/nests`); replaced by top-level `GET /api/application/eggs` (`eggs: read`) and Tags.
- **Implementation decisions based on it:**
  - `pterodactyl/api.py` uses version-aware API adapters (`V1ApiAdapter` vs `V2ApiAdapter`) so Node/Allocation/DB-Host calls and Egg/Tag queries never break across v1 and v2.

---

## 3. Pterodactyl Wings

### Source 3.1 — Pterodactyl Wings Repository & Docs
- **Title:** Wings Installation & Releases · pterodactyl/wings
- **URL:** https://github.com/pterodactyl/wings/releases and https://pterodactyl.io/wings/1.0/installing.html
- **Source type:** Official repository & documentation
- **Date accessed:** 2026-12-18
- **Relevant version:** `v1.13.6` (released 2026-12-01; compatible with both Panel v1 and Panel v2)
- **Technical information extracted:**
  - Go binary daemon managing game containers via Docker socket (`/var/run/docker.sock`).
  - Supported host OSes: Ubuntu 22.04/24.04/26.04, Debian 11/12/13, RHEL/Rocky/Alma 8/9 (v2 docs focus on Ubuntu 22.04/24.04/26.04 & Debian 12/13). Windows/macOS are NOT supported as production Wings hosts.
  - Virtualization: Bare metal or KVM (`systemd-detect-virt` -> `none` or `kvm`) required; OpenVZ/Virtuozzo/standard LXC commonly fail without custom nested features.
  - Swap accounting (`swapaccount=1` on kernels < 6.1; enabled by default on Linux kernel 6.1+).
  - Ports: `8080` (HTTP/HTTPS daemon API) and `2022` (SFTP).
  - Supports native systemd service (primary official method) and Docker Compose (`ghcr.io/pterodactyl/wings`) for container-oriented hosts.
- **Implementation decisions based on it:**
  - System scanner checks `systemd-detect-virt`, kernel version (`>= 6.1` vs `swapaccount=1` in `/proc/cmdline` or `docker info`), Docker daemon status, and ports `8080`/`2022` before Wings deployment.

---

## 4. Paymenter

### Source 4.1 — Paymenter Official Documentation & GitHub Releases
- **Title:** Paymenter Docs & GitHub Releases (`Paymenter/Paymenter`)
- **URL:** https://paymenter.org/docs and https://github.com/Paymenter/Paymenter/releases
- **Source type:** Official documentation & GitHub repository
- **Date accessed:** 2026-12-18
- **Relevant version:** `v1.6.0` (latest release as of 2026-12-18)
- **Technical information extracted:**
  - `v1.6.0` added refunds/credit notes/immutable invoices, passkey sign-in, admin extension update checks, and **native Pterodactyl v2 support**.
  - Supported OSes: Ubuntu 22.04, 24.04; Debian 11, 12, 13; CentOS 8, 9. Windows NOT supported.
  - Stack: PHP 8.3 (`common`, `cli`, `gd`, `mysql`, `mbstring`, `bcmath`, `xml`, `fpm`, `curl`, `zip`, `intl`, `redis`), MariaDB (10.11+ / `mariadb:lts`), Redis, Nginx (or Apache), Composer, Node.js (for building custom themes/Tailwind assets).
  - Native install: `/var/www/paymenter`, `paymenter.tar.gz`, `php artisan key:generate --force`, `php artisan storage:link`, `php artisan app:user:create`, cron `* * * * * php /var/www/paymenter/artisan schedule:run`, systemd `paymenter.service` running `queue:work`.
  - Docker install: `docker-compose.example.yml` using `ghcr.io/paymenter/paymenter:latest`, `mariadb:lts`, `redis:alpine`, and `node:22-alpine` (`asset-builder` profile); initialized with `php artisan app:init`.
  - Built-in Pterodactyl server extension connects via Panel URL + Application API key (`Allocations`, `Eggs`, `Locations`, `Nodes`, `Servers`, `Users`, plus `Tags` read for v2).
  - REST API at `/api` (since v1.2.0+), Bearer token, JSON:API query conventions.
  - Extensions repo (`github.com/Paymenter/Extensions`) & Marketplace (`https://paymenter.org/marketplace/extensions`); themes in `themes/` (`php artisan app:theme:create`, `npm run build`, fallback `php artisan app:settings:change theme default`).
- **Implementation decisions based on it:**
  - Paymenter module checks version >= `v1.6.0` before enabling automated Pterodactyl v2 integration; validates `paymenter.service` queue worker and `storage/` permissions (`www-data` or `nginx`) after deployment.

---

## 5. Docker, Operating Systems & Cross-Platform Tooling

### Source 5.1 — Docker Engine & Docker Desktop Documentation
- **Title:** Docker Engine Install & Docker Desktop WSL2/macOS Architecture
- **URL:** https://docs.docker.com/engine/install/ and https://docs.docker.com/desktop/features/wsl/
- **Source type:** Official vendor documentation
- **Date accessed:** 2026-12-18
- **Relevant version:** Docker Engine & Docker Compose v2 (`docker compose`)
- **Technical information extracted:**
  - Official Linux Engine installation repositories for Ubuntu, Debian, Fedora, and RHEL.
  - Docker Desktop on Windows runs daemon inside WSL 2 Linux VM (`/mnt/c` cross-OS bind mounts have severe I/O penalty).
  - Docker Desktop on macOS runs daemon inside Hypervisor.framework Linux VM (VirtioFS/gRPC-FUSE file translation, static resource caps).
  - Docker Desktop is a developer/controller tool, not equivalent to Linux host Docker Engine for production Pterodactyl Wings.
- **Implementation decisions based on it:**
  - Controller detects Docker Desktop on Windows/macOS strictly for local dev/dry-run/testing or local container tooling, while routing production Panel/Wings/Paymenter deployments to supported Linux targets via SSH.

### Source 5.2 — Microsoft OpenSSH & WSL2 Documentation
- **Title:** OpenSSH for Windows Overview & WSL Documentation
- **URL:** https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_overview
- **Source type:** Official vendor documentation
- **Date accessed:** 2026-12-18
- **Relevant version:** Windows 10 (1809+) / Windows 11
- **Technical information extracted:**
  - Built-in OpenSSH client (`C:\Windows\System32\OpenSSH\ssh.exe`), optional capability `OpenSSH.Client~~~~0.0.1.0`.
  - WSL2 provides Linux kernel VM; file permissions (`chmod 600` on SSH keys) require special handling between Windows `%USERPROFILE%\.ssh` and WSL `~/.ssh`.
- **Implementation decisions based on it:**
  - Use Paramiko (pure Python SSH/SFTP) as primary cross-platform SSH transport so Windows controllers do not fail if `OpenSSH.Client` optional feature is missing, while supporting OpenSSH `~/.ssh/known_hosts` and key formats cleanly.

---

## 6. Community & Issue Tracker Findings (GitHub Issues & Discord Context)

### Source 6.1 — Pterodactyl & Paymenter GitHub Issues & Community Discussions
- **Title:** GitHub Issues (`pterodactyl/panel`, `pterodactyl/wings`, `Paymenter/Paymenter`) & Official Discord Context (`discord.gg/pterodactyl`)
- **URL:** https://github.com/pterodactyl/panel/issues, https://github.com/pterodactyl/wings/issues, https://github.com/Paymenter/Paymenter/issues
- **Source type:** Official GitHub issue trackers & public community reports (`[UNVERIFIED]` private Discord channels not accessed)
- **Date accessed:** 2026-12-18
- **Relevant version:** Panel v1.x/v2.0, Wings v1.13.x, Paymenter v1.x
- **Technical information extracted:**
  - **Cloudflare Proxy ("Orange Cloud") on Wings nodes:** Breaks Panel <-> Wings API/WebSocket communication and large file transfers; Wings node DNS must be DNS-only ("Grey Cloud") unless specifically tunneled with WebSocket/timeout tuning.
  - **Reverse Proxy / `TRUSTED_PROXIES` / `APP_URL` mismatches:** Causes CSRF failures, redirect loops, and 502s when Panel is behind Nginx/Cloudflare without `TRUSTED_PROXIES` and matching `APP_URL` scheme.
  - **`client_max_body_size` & timeouts:** Default Nginx 1MB upload limit breaks server archive transfers/uploads; requires `100m`+ and extended FastCGI timeouts.
  - **Paymenter storage permissions & inactive `queue:work`:** Most common cause of silent failure in Paymenter -> Pterodactyl server provisioning.
  - **Pterodactyl v2 `/api/application/nests` 404:** Older Paymenter versions (< v1.6.0) fail against Pterodactyl v2 due to removed nest routes.
- **Implementation decisions based on it:**
  - Pre-flight & post-flight validators explicitly test: DNS proxy headers/Cloudflare detection warnings for Wings FQDNs, `TRUSTED_PROXIES` + `APP_URL` consistency, Nginx upload limits, Wings <-> Panel TLS & `8080`/`2022` reachability, and active `pteroq` / `paymenter` queue worker services.
