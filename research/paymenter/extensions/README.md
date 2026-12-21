# Paymenter Extensions, Themes & Pterodactyl Integration Research

- **Primary Sources:**
  - https://paymenter.org/docs
  - https://paymenter.org/marketplace/extensions
  - https://github.com/Paymenter/Extensions
  - https://github.com/Paymenter/Paymenter/releases

## 1. Built-in Pterodactyl Server Integration
- Paymenter ships a **built-in Pterodactyl server driver** (no paid external bridge required for core provisioning).
- **Version Compatibility:**
  - Paymenter `< v1.6.0`: Supports Pterodactyl v1 only (fails on v2 `/api/application/nests` removal).
  - Paymenter `>= v1.6.0`: Adds **native Pterodactyl v2 support** alongside v1 support.
- **Required Pterodactyl Application API Key (`ptla_...`) Scopes:**
  - Read & Write: `Allocations`, `Eggs`, `Locations`, `Nodes`, `Servers`, `Users`.
  - Pterodactyl v2: Also requires Read access to `Tags`.
- **Supported Operations & Configurable Product Options:**
  - Server provisioning, suspension, unsuspension, termination.
  - Options: `nest_id` (v1), `egg_id`, `location`, `node`, `cpu`, `memory`, `disk`, `swap`, `io`, `databases`, `backups`, `additional_allocations`, `startup`, `servername`, egg env vars, and Port Arrays.
- **Critical Dependency:** Laravel queue worker (`paymenter.service` running `queue:work`) MUST be active; otherwise provisioning/suspension jobs stay queued indefinitely.

## 2. Extensions Management
- **Sources:** Official `Paymenter/Extensions` GitHub repo and `https://paymenter.org/marketplace/extensions`.
- **Admin Upload Flow:** Admin Panel -> Extensions -> Upload `.zip` -> Install -> Enable.
- **Filesystem / SFTP Flow:** Extract to `/var/www/paymenter/extensions/{Category}/{ExtensionName}/`, set ownership (`chown -R www-data:www-data`), then install/enable in Admin Panel.
- **v1.6.0 Enhancement:** Built-in extension update checks from the admin panel.
- `[UNVERIFIED]`: No documented unauthenticated public REST catalog API on `paymenter.org/marketplace` for automated one-click remote discovery without curated manifest/user-supplied `.zip` or URL.

## 3. Themes Management
- Themes reside in `themes/<name>/` (containing `theme.php`, `vite.config.js`, `views/`, `resources/`).
- Scaffolding CLI: `php artisan app:theme:create`
- Tailwind CSS Asset Build: `npm install && npm run build <theme-name>` (or `docker compose run --rm asset-builder npm run build` in Docker).
- Emergency CLI Recovery: `php artisan app:settings:change theme default`
