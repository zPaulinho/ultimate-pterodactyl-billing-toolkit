# Pterodactyl Panel v2.0 Technical Research

- **Status:** Stable (`v2.0.0`, December 2026; preceded by `v2.0.0-beta.1` on 2026-10-14 through `v2.0.0-beta.4`)
- **Development Branch:** `2.0-develop` -> `v2.0.0` tag
- **Primary Sources:**
  - https://docs.pterodactyl.io/
  - https://github.com/pterodactyl/panel/releases/tag/v2.0.0
  - https://pterodactyl.io/marketplace

## 1. Architectural Shift from v1.x
- **Modernized Stack:** Laravel 13, React 19, Vite, TanStack Router & Query, Tailwind CSS 4.
- **Unified SPA UI:** Replaces the legacy Blade admin area with a unified React application for both client and admin interfaces.
- **Design Token Theming:** Supports theme customization natively via design tokens without requiring manual full-stack frontend source rebuilds.
- **Built-in Extension SDK (v2.0.0 Contract):** Versioned extension system allowing `.pteroext` packages (React frontend + Laravel backend) to register slots, pages, tabs, table columns, and authenticated API routes cleanly.
- **One-Click Egg Importer:** Built-in catalog import for game server eggs.
- **Tags instead of Nest Hierarchy:** Nests no longer group eggs in the v2 data/API model; Eggs are top-level resources organized with Tags.

## 2. Official System & Software Requirements
- **Supported Operating Systems (Native):**
  - Ubuntu: 22.04 LTS, 24.04 LTS, 26.04 LTS
  - Debian: 12 (Bookworm), 13 (Trixie)
  - *(Note: RHEL/Rocky/AlmaLinux native v2 guidance should not be assumed without verifying `docs.pterodactyl.io` updates; Docker is available for broader Linux hosts.)*
- **PHP:** PHP **8.3** or **8.4** + Composer 2.
- **Required PHP Extensions:** `cli`, `openssl`, `gd`, `mysql`, `PDO`, `mbstring`, `tokenizer`, `bcmath`, `xml`/`dom`, `curl`, `zip`, `intl`, `fpm`.
- **Database:** MariaDB **10.11 or 11+** OR MySQL **8 or 9**. PostgreSQL and SQLite are **unsupported**.
- **Cache/Queue:** Redis (`redis-server`), `pteroq.service`, cron `schedule:run`.
- **Docker Deployment:**
  - Official container image (`ghcr.io/pterodactyl/panel` v2 tag) bundles app, Nginx, queue worker, and scheduler in a single streamlined container.
  - Architectures: `AMD64` and `ARM64`.
  - Requires external MariaDB/MySQL and Redis containers/services plus persistent volume for `/app/var` (`.env`, `APP_KEY`, `HASHIDS_SALT`).

## 3. Extension & Marketplace Workflow
- **Official Marketplace:** `https://pterodactyl.io/marketplace`
- **CLI Management:**
  - `php artisan p:extension:install /path/to/extension.pteroext --enable` (also accepts marketplace link where supported)
  - `php artisan p:extension:make {id}` (for scaffolding)
- Extensions survive core updates because `p:upgrade` checks integrity prior to entering maintenance mode and never overwrites isolated extension hooks.

## 4. Upgrade Path & Separation Rules
- **CRITICAL:** Pterodactyl v1.x CANNOT be upgraded in-place to v2.0 via `p:upgrade`.
- Upgrading from v1 requires:
  1. Updating v1 to at least `v1.12.0`.
  2. Deploying v2.0 in a parallel directory and running the official migration guide (`https://docs.pterodactyl.io/v2/upgrading/upgrading-from-v1`).
- Therefore, `pterodactyl/v1/` and `pterodactyl/v2/` installers, dependency checks, API adapters, and extension managers MUST remain strictly separated.
