# Paymenter Installation Technical Research

- **Latest Verified Stable Release:** `v1.6.0`
- **Primary Sources:**
  - https://paymenter.org/docs
  - https://github.com/Paymenter/Paymenter/releases
  - https://github.com/Paymenter/Paymenter/blob/master/docker-compose.example.yml

## 1. Supported Operating Systems
- **Native Linux:** Ubuntu 22.04, 24.04; Debian 11, 12, 13; CentOS 8, 9.
- **Windows / macOS:** **Not supported** for native production hosting (remote SSH deployment to Linux or local Docker dev only).

## 2. Software Stack & Dependencies (Native)
- **PHP:** PHP **8.3** + Composer v2.
- **Required PHP Extensions:** `common`, `cli`, `gd`, `mysql`, `mbstring`, `bcmath`, `xml`, `fpm`, `curl`, `zip`, `intl`, `redis`.
- **Database:** MariaDB (`10.11+` / `mariadb:lts`) or MySQL.
- **Cache/Queue:** Redis (`redis-server`).
- **Web Server:** Nginx (recommended) or Apache.
- **Utilities:** `tar`, `unzip`, `git`, `curl`, Node.js (v22+ recommended for custom theme/extension Vite/Tailwind builds).

## 3. Native Installation Workflow (`/var/www/paymenter`)
1. Download `https://github.com/paymenter/paymenter/releases/latest/download/paymenter.tar.gz` and extract.
2. Permissions: `chmod -R 755 storage/* bootstrap/cache/` and ownership to web server user (`www-data` on Debian/Ubuntu, `nginx` on RHEL).
3. Environment: `cp .env.example .env`, `php artisan key:generate --force`, `php artisan storage:link`.
4. Database & migrations, then create admin user: `php artisan app:user:create`.
5. Cron job (`www-data` crontab): `* * * * * php /var/www/paymenter/artisan schedule:run >> /dev/null 2>&1`
6. Systemd queue worker (`/etc/systemd/system/paymenter.service`): `ExecStart=/usr/bin/php /var/www/paymenter/artisan queue:work` (must be enabled and running for server provisioning).

## 4. Official Docker Compose Workflow
- Template: `docker-compose.example.yml`
- Services:
  - `database`: `mariadb:lts` (`--default-authentication-plugin=mysql_native_password`, `MYSQL_DATABASE=paymenter`, `MYSQL_USER=paymenter`)
  - `cache`: `redis:alpine`
  - `paymenter`: `ghcr.io/paymenter/paymenter:latest` (`DB_CONNECTION=mariadb`, `CACHE_STORE=redis`)
  - `asset-builder` (profile `build`): `node:22-alpine` for `npm install && npm run build` on custom themes/extensions.
- Initialization: `docker compose exec paymenter php artisan app:init`
- Persistent volumes required for `./themes`, `./extensions`, `./storage/logs`, `./storage/public`, `./database`, and `.env` / `/app/var`.
