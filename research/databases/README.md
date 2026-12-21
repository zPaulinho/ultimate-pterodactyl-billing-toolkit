# Database Infrastructure Technical Research

- **Primary Sources:**
  - https://pterodactyl.io/panel/1.0/additional_configuration.html
  - https://docs.pterodactyl.io/
  - https://paymenter.org/docs

## 1. Engine Support & Version Constraints
- **Pterodactyl Panel v1:** MySQL >= 5.7.22 (8+ recommended) or MariaDB >= 10.2.
- **Pterodactyl Panel v2:** MariaDB 10.11 or 11+, MySQL 8 or 9. PostgreSQL & SQLite are **unsupported**.
- **Paymenter:** MariaDB 10.11+ (`mariadb:lts` in Docker) or MySQL.
- **Standard Recommendation:** Provision **MariaDB 10.11 LTS** (or MariaDB 11.x where packaged natively on Ubuntu 24.04/Debian 12+) as the unified default, supporting existing MySQL 8+ servers when detected.

## 2. Internal Application DB vs Customer Database Hosts
- **Internal Panel / Paymenter Databases:**
  - Scoped exclusively to `127.0.0.1` (or private Docker bridge network `pterodactyl_network` / `paymenter_nw`) with least-privilege privileges on a single schema (`pterodactyl` or `paymenter`).
- **Pterodactyl Customer Database Hosts (for Game Servers):**
  - Requires a separate administrative database user with `GRANT ALL PRIVILEGES ON *.* TO '<user>'@'<panel_or_node_ip>' WITH GRANT OPTION;` so the Panel can dynamically create/drop per-server databases and users.
  - Requires `bind-address = 0.0.0.0` (e.g., `/etc/mysql/mariadb.conf.d/99-pterodactyl.cnf`) when Wings/containers or remote Panel connect over network/Docker bridge.
  - Security guardrail: Bind host grant and firewall (`ufw`/`nftables` port `3306`) strictly to the Panel IP and Node/Docker bridge subnets rather than exposing `3306` to the public internet.
  - Support optional TLS (`require_secure_transport`) validation when configured.
