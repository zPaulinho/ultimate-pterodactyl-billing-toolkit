# Pterodactyl & Ecosystem Compatibility Matrix

**Last Verified:** 2026-12-18

## 1. Pterodactyl Panel Versions
| Dimension | Pterodactyl v1 (`v1.11.x` – `v1.12.0`) | Pterodactyl v2 (`v2.0.0`) |
| :--- | :--- | :--- |
| **Release Status** | Stable / Maintenance (`v1.12.0` = 2026-01-06) | Stable (`v2.0.0` = Dec 2026) |
| **Ubuntu Support** | 22.04 LTS, 24.04 LTS | 22.04 LTS, 24.04 LTS, 26.04 LTS |
| **Debian Support** | 11, 12, 13 | 12, 13 |
| **RHEL / Rocky / Alma** | 8, 9 (native docs) | Docker recommended (`[UNVERIFIED]` native v2) |
| **Windows / macOS Host** | Unsupported (SSH remote only) | Unsupported (SSH remote only) |
| **PHP Version** | 8.2 or 8.3 | 8.3 or 8.4 |
| **Additional PHP Ext.** | `cli, openssl, gd, mysql, PDO, mbstring, tokenizer, bcmath, xml/dom, curl, zip, fpm` | Same + `intl` |
| **MariaDB** | >= 10.2 (10.11+ recommended) | 10.11 or 11+ |
| **MySQL** | >= 5.7.22 (8+ recommended) | 8 or 9 |
| **PostgreSQL / SQLite** | Unsupported | Unsupported |
| **Redis** | Required | Required |
| **Docker Image** | `ghcr.io/pterodactyl/panel:latest` (v1 tag) | `ghcr.io/pterodactyl/panel` (v2 tag, AMD64 & ARM64) |
| **Wings Compatibility** | Wings `v1.11.x` – `v1.13.6` | Wings `v1.13.6` |
| **Extension Format** | None official (3rd-party Blueprint / manual) | Official `.pteroext` + Extension SDK (`v2.0.0`) |
| **Theming Mechanism** | Blade/React core overrides (fragile) or Blueprint | Built-in design tokens (no rebuild required) |
| **Paymenter Compatibility** | Paymenter v1.x (all) | Paymenter `>= v1.6.0` (native v2 support) |

## 2. Wings Daemon (`v1.13.6`)
- **Virtualization:** Bare metal (`none`) or `kvm` required; OpenVZ / standard LXC unsupported without nested virtualization.
- **Kernel:** Linux `>= 6.1` has swap accounting built-in; `< 6.1` requires `swapaccount=1`.
- **Docker:** Docker Engine required on host.
- **Ports:** `8080` (API/WebSocket), `2022` (SFTP).
