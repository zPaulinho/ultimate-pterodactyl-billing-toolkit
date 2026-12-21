# Pterodactyl Panel v1.x Technical Research

- **Status:** Mature / Maintenance (`v1.11.x` – `v1.12.0`+)
- **Latest Verified Milestone:** `v1.12.0` (released 2026-01-06; `v1.11.0` released 2022-12-05)
- **Primary Sources:**
  - https://pterodactyl.io/panel/1.0/getting_started.html
  - https://github.com/pterodactyl/panel/releases

## 1. Architecture
- **Backend:** PHP (Laravel framework), Composer v2, MySQL/MariaDB, Redis (cache, sessions, queue).
- **Frontend:** Blade admin views + React client SPA (compiled assets distributed in release tarball `panel.tar.gz`).
- **Background Processing:**
  - `pteroq.service` (systemd): `php /var/www/pterodactyl/artisan queue:work --queue=high,standard,low --sleep=3 --tries=3`
  - Cron (`* * * * *`): `php /var/www/pterodactyl/artisan schedule:run >> /dev/null 2>&1`

## 2. Official System & Software Requirements
- **Supported Operating Systems:**
  - Ubuntu: 22.04 LTS (requires `ppa:ondrej/php`), 24.04 LTS
  - Debian: 11 (Bullseye), 12 (Bookworm), 13 (Trixie) (requires Sury PHP repository for 8.2/8.3 on older releases)
  - RHEL / Rocky Linux / AlmaLinux: 8 and 9 (requires EPEL + Remi PHP repositories; `redis.service` unit name instead of `redis-server.service`)
  - Windows / macOS: **Not supported** for production hosting.
- **PHP:** PHP 8.2 or 8.3 (recommended) with extensions: `cli`, `openssl`, `gd`, `mysql`, `PDO`, `mbstring`, `tokenizer`, `bcmath`, `xml` (or `dom`), `curl`, `zip`, `fpm`.
- **Database:** MySQL >= 5.7.22 (MySQL 8+ recommended) OR MariaDB >= 10.2.
- **Cache/Queue:** Redis (`redis-server`).
- **Web Server:** Nginx (recommended), Apache, or Caddy with PHP-FPM.
- **Docker Option:** Official container image `ghcr.io/pterodactyl/panel` (requires external MariaDB/MySQL, Redis, persistent `/app/var` volume for `.env`, `APP_KEY`, `HASHIDS_SALT`).

## 3. Non-Interactive CLI Provisioning Commands
- `php artisan key:generate --force`
- `php artisan p:environment:setup` (supports CLI flags for `--url`, `--timezone`, `--cache`, `--session`, `--queue`, etc.)
- `php artisan p:environment:database` (supports `--host`, `--port`, `--database`, `--username`, `--password`)
- `php artisan p:environment:mail` (SMTP configuration)
- `php artisan migrate --seed --force`
- `php artisan p:user:make --email=... --username=... --name-first=... --name-last=... --password=... --admin=1`

## 4. Customization & Extensions Constraints
- Pterodactyl v1.x has **no official plugin/extension SDK or `.pteroext` marketplace format**.
- Direct edits to Blade/React source files are fragile and overwritten by panel updates (`p:upgrade`).
- Third-party frameworks (e.g., Blueprint) exist in the community to patch v1 panels, but carry update/maintenance risks and are **not official Pterodactyl components**.
- CSS/branding customization in v1 must avoid destructive core overrides whenever possible, or require explicit backup + rebuild tracking.

## 5. Known Issues & Security Notes
- `v1.12.0` patches CVE-2025-68954, CVE-2025-69197, CVE-2025-69198 and is required before migrating to v2.0.
- Reverse proxy deployments must set `TRUSTED_PROXIES` and matching `APP_URL` to prevent CSRF/redirect loops.
- SELinux on RHEL/Rocky/AlmaLinux requires `httpd_can_network_connect` and proper context on `/var/www/pterodactyl` if SELinux is enforcing.
