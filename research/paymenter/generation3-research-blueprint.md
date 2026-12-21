# Generation 3 — Paymenter Suite: Research & Architecture Blueprint (Part 1 of 4)

**Project:** AutoPteroBill (Universal Hosting Deployer)  
**Generation:** 3 — Paymenter Management, Optimization & Customization Suite  
**Part:** 1 of 4 — Research & Architecture Blueprint  
**Status:** Research complete; no implementation code yet (per rule 3: blueprint before code)  
**Date:** 2026-12-20  
**Sources:** All official Paymenter docs + GitHub (see Section 2); no unverified claims presented as fact.

---

## 1. Executive Summary

Generation 3 adds a complete **Paymenter** (billing/storefront layer) management, optimization and customization suite on top of Generation 1 (Universal Hosting Deployer) and Generation 2 (Rust engine, performance, eggs, themes, layouts, modes, i18n, security). Paymenter runs on the same infrastructure as Pterodactyl but is a separate Laravel application. Generation 3 makes Paymenter a first-class citizen of the Deployer:

- **Installer & Lifecycle Manager**: requirements checker, guided installer (bare-metal + Docker), domain/SSL assistant, updates with backup/preview/rollback, staging, health/diagnostics, multi-instance, uninstall/repair.
- **Performance Optimizer**: measure-first subsystem reusing Gen 2 Rust engine + Gen 2 optimizer; Laravel/PHP-FPM/Redis/DB/Nginx/frontend tuning; reproducible benchmarks; load testing on staging only.
- **Customization**: extension gateway/server installer (marketplace + manual ZIP), theme builder/editor, custom pages/footer.
- **Integration**: ties Paymenter to the existing Egg Manager and Pterodactyl tooling (Gen 1/2) so a hosting business manages panel + billing from one Deployer.

**Architecture rule:** hybrid — Rust for hot paths (scanning, hardware, concurrency), Python/Laravel for business logic and UI. Generation 1 and 2 remain fully intact.

---

## 2. Research Findings (sources cited)

All findings below are sourced from official Paymenter documentation and GitHub releases accessed 2026-12-20. Where a source could not be confirmed, it is marked `[UNVERIFIED]`.

### 2.1 Official Paymenter — Stack & Requirements

Source: https://paymenter.org/docs/installation/install (Installation)  
Source: https://paymenter.org/docs/installation/docker (Docker)  
Source: https://paymenter.org/docs/installation/webserver (Webserver)  
Source: https://paymenter.org/releases/ (Releases)

| Area | Detail |
|------|--------|
| **Latest version** | `v1.6.0` (2026-12-18). `v1.5.x` added Livewire v4 + Filament v5, session/login hardening, new API endpoints, mail test action. |
| **Supported OS** | Ubuntu 22.04, 24.04; Debian 11, 12, 13; CentOS 8, 9. **Windows NOT supported.** |
| **PHP** | 8.3+ (`common`, `cli`, `gd`, `mysql`, `mbstring`, `bcmath`, `xml`, `fpm`, `curl`, `zip`, `intl`, `redis`). |
| **Database** | MariaDB (10.11+ / `mariadb:lts`). MySQL supported per deployment docs but MariaDB is the documented default. |
| **Cache/Queue** | Redis, Nginx (recommended) or Apache, Composer 2, Node.js 22 (for building theme/Tailwind assets). |
| **Install layout** | `/var/www/paymenter`, `paymenter.tar.gz` release asset. `php artisan key:generate --force`, `php artisan storage:link`, `php artisan app:init`, `php artisan app:user:create`. |
| **Queue worker** | systemd service `paymenter.service` running `php artisan queue:work` (user `www-data`/`nginx`). |
| **Scheduler** | Cron `* * * * * php /var/www/paymenter/artisan schedule:run` (user `www-data`). |
| **Docker stack** | `docker-compose.example.yml`: `ghcr.io/paymenter/paymenter:latest`, `mariadb:lts`, `redis:alpine`, `node:22-alpine` (`asset-builder` profile). Init via `docker compose exec paymenter php artisan app:init`. |
| **Permissions** | `chmod -R 755 storage/* bootstrap/cache/`, `chown -R www-data:www-data /var/www/paymenter/*`. |
| **Encryption key** | `APP_KEY` in `.env` encrypts sensitive data; loss = irrecoverable encrypted data. Must be backed up. |
| **Updating** | `php artisan app:upgrade` (automatic) or manual: `php artisan down` → download `paymenter.tar.gz` → extract → `chmod` → `php artisan migrate --force --seed` → `php artisan optimize:clear` → `chown` → `php artisan up`. Docker: `docker compose down -v && pull && up -d --force-recreate` then switch to default theme. |

### 2.2 Extension System (Gateways, Servers, Others)

Source: https://paymenter.org/development/extensions/ (Extensions overview)  
Source: https://paymenter.org/development/extensions/gateway (Gateway Extension)  
Source: https://paymenter.org/development/extensions/server (Server Extension)  
Source: https://paymenter.org/docs/guides/gateways (Gateways guide)  
Source: https://paymenter.org/docs/guides/servers (Servers guide)

**Classification: Officially supported by Paymenter.**

Extension types:
- **Gateways** (payment processing): `canUseGateway($total, $currency, $type, $items)` → bool; `pay(Invoice $invoice, $total)` → URL or view. Built-in: Mollie, PayPal, Stripe. Marketplace/community: Payfim, Paymos, OxaPay, GrineoPay (crypto/other).
- **Servers** (provisioning): `getProductConfig()`, `getCheckoutConfig(Product $product, ...)`, `createServer/suspendServer/unsuspendServer/terminateServer/upgradeServer(Service $service, $settings, $properties)`, `getActions(Service $service, ...)`. Built-in: cPanel, Convoy, DirectAdmin, Enhance, Plesk, Proxmox (paid), Pterodactyl, VirtFusion, Virtualizor.
- **Others** (misc: admin pages, lifecycle hooks, navigation, head/body/footer injections).

Lifecycle hooks: `boot`, `enabled`, `disabled`, `updated`, `installed`, `uninstalled`, `upgraded`. Installed/uninstalled can run/rollback migrations via `ExtensionHelper::runMigrations()` / `rollbackMigrations()`.

Extension creation: `php artisan app:extension:create`. Disable: `php artisan app:extension:disable <name>`. Extensions live in `extensions/<Type>/<Name>/`.

Installation: Admin panel → Extensions → Upload Extension (ZIP) → copies to `extensions/<Type>/<Name>/` → admin enables. Config via `getConfig()` array with validation rules.

**Sandboxing note:** Paymenter docs do **not** describe a sandbox for extensions. Extensions run full PHP within the Paymenter process (register routes, views, middleware, policies, permissions, events). Rule 2.5 applies: inspect before installing, never execute automatically.

### 2.3 Theme System

Source: https://paymenter.org/development/theme (Create a Theme)  
Source: https://paymenter.org/development/theme/assets (Building assets)  
Source: https://paymenter.org/docs/customization/create-a-gateway-extension (customizing extension views)

**Classification: Officially supported by Paymenter.**

- Themes live in `themes/<name>/` with `views/`, `resources/` (CSS/JS), `vite.config.js`, `theme.php`.
- Create: `php artisan app:theme:create` (copies default theme, sets up structure, updates `vite.config.js` and `theme.php`).
- Build: `npm install` (Node 22), `npm run build [theme-name]` (Tailwind CSS).
- Activate: `php artisan app:settings:change theme <name>`; fallback to `default` if a theme breaks after update.
- Customizing extension views: `themes/<name>/views/vendor/<extension-type>/<extension-name>/<view>.blade.php`.
- Theme config in `theme.php`: `name`, `author`, `url`, `config` array (color, textarea, etc.), accessed via `theme('key', default)`.

### 2.4 REST API (OpenAPI 3.1.2)

Source: https://paymenter.org/api/ (API Reference)

**Classification: Officially supported by Paymenter (requires v1.2.0+).**

- REST API at `<paymenter-url>/api`, Bearer token auth, JSON:API conventions, OpenAPI 3.1.2 document available (`openapi.json` / `.yaml`).
- Endpoint groups: Affiliates, Categories, Users, Products, Orders, Services, Credits, Invoices, InvoiceItems, Tickets, TicketMessages, Models.
- Example: `GET /v1/admin/affiliates`, `POST /v1/admin/affiliates`, `GET /v1/admin/invoices/{invoice}`, etc.
- Pagination: `per_page`, `page`; sorting: `sort` (e.g. `-id`); includes: `include=user,orders`.
- Auth: `Authorization: Bearer YOUR_SECRET_TOKEN`.
- OAuth2: `Admin → OAuth Clients → Create OAuth Client` (name, redirect URL) → Client ID/Secret. Flow: `/oauth/authorize?...` → exchange code at `/api/oauth/token` → user info at `/api/me` with Bearer token.

### 2.5 Webhooks & Events

Source: https://paymenter.org/development/event-list (Event hooks / model events)

**Classification: Officially supported by Paymenter.**

- **Model events** (listen to `Created`, `Updated`, `Deleted`): `Auth/Login`, `Cart`, `CartItem`, `Invoice`, `InvoiceItem`, `Order`, `Properties`, `Property`, `Service`, `ServiceCancellation`, `ServiceUpgrade`, `Setting`, `Ticket`, `TicketMessage`, `User`. e.g. `Event::listen(\App\Events\Invoice\Created::class, ...)`.
- **Lifecycle hooks**: `navigation`, `navigation.dashboard`, `navigation.account-dropdown`, `pages.home`, `head`, `body`, `footer`.
- **Gateway webhooks**: Stripe webhook auto-configured by Paymenter app; PayPal webhook URL `<domain>/extensions/paypal/webhook` (tick "all events"); Mollie uses API key (no webhook setup documented).

### 2.6 CLI Commands (Artisan)

Source: https://paymenter.org/docs/guides/cli (CLI)

| Command | Purpose |
|---------|---------|
| `php artisan app:cron-job` | Run automated tasks (scheduled, every minute via cron) |
| `php artisan app:extension:create` | Create a new extension |
| `php artisan app:extension:disable <name>` | Disable an extension |
| `php artisan app:fetch-emails` | Fetch ticket emails via IMAP |
| `php artisan app:init` | Setup initial application (URL, name) |
| `php artisan app:logs` | Post application logs (debug) |
| `php artisan app:settings:change <setting> [value]` | Change a setting |
| `php artisan app:telemetry {--simulate}` | Anonymous telemetry (auto once/day via cron) |
| `php artisan app:theme:create` | Create a new theme |
| `php artisan app:upgrade` | Upgrade to latest version |
| `php artisan app:user:create` | Create a new user |
| `php artisan app:user:password-reset <email>` | Reset password |
| `php artisan schedule:run` | Run scheduled tasks (cron entry) |
| `php artisan schedule:list` | View scheduled tasks |
| `php artisan queue:work` | Queue worker (systemd service) |

### 2.7 Pterodactyl Integration

Source: https://paymenter.org/docs/extensions/pterodactyl (Pterodactyl)  
Source: https://paymenter.org/releases/v1.6-release (v1.6 native Pterodactyl v2 support)

**Classification: Officially supported by Paymenter.**

- Paymenter connects to Pterodactyl via Panel URL + Application API key.
- Pterodactyl API key permissions needed: Allocations, Eggs, Locations, Nodes, Servers, Users, plus Tags read for v2.
- **Configurable product options** (Pterodactyl server extension): `nest_id`, `egg_id`, `location`, `node`, `additional_allocations`, `databases`, `backups`, `startup`, `cpu`, `io`, `disk`, `memory`, `swap`, `servername`. Plus egg environment variables (e.g. `MC_VERSION`, `SERVER_JAR`, `FIVEM_LICENSE`).
- **Port Array**: JSON like `{"SERVER_PORT": 7777, "NONE": [7778, 7779], "QUERY_PORT": 2701, "RCON_PORT": 27020}` — auto-assigns ports, increments if unavailable.
- **v1.6.0**: native Pterodactyl v2 panel support (uses top-level `GET /api/application/eggs` + Tags, since `/api/application/nests` was removed in Pterodactyl v2).
- Provisioning flow: invoice paid (webhook) → automatic Pterodactyl server creation/suspension/upgrade/termination.
- Known issue: Paymenter < v1.6.0 fails against Pterodactyl v2 due to removed `/api/application/nests` routes (404). Version check required before enabling v2 integration.

### 2.8 RBAC, Multi-currency, Taxes, Coupons, Invoices, Tickets, Languages, Emails

Source: https://paymenter.org/docs/guides/tickets (Tickets)  
Source: https://raw.githubusercontent.com/Paymenter/Paymenter/master/config/permissions.php (permissions config)  
Source: marketplace/search results (GrineoPay, codigoagente.blog articles)

| Area | Detail |
|------|--------|
| **Roles/Permissions** | RBAC system (Filament-based admin). Custom roles with specific permissions assigned to users. Permissions config in `config/permissions.php` (e.g. `tickets.create/update/viewAny/delete`, billing, invoices, services). "Support" role can handle tickets without seeing billing. |
| **Multi-currency** | Multiple currencies supported; configurable per customer/invoice. |
| **Taxes** | Automatic tax calculation based on customer location; tax rates per country or globally; inclusive or exclusive tax calculation. |
| **Coupons** | Configurable from admin panel; discount amounts/percentages. |
| **Invoices** | Invoice items, refunds (v1.6.0), credit/debit adjustment notes (immutable issued invoice + adjustment note), payment status tracking. |
| **Tickets** | Departments, disable tickets globally, disallow clients from closing tickets, email piping via IMAP (fetch replies as ticket messages), ticket message avatars (v1.5). |
| **Languages** | 24 languages shipped; `allowed_languages` setting controls which are offered to users. |
| **Emails** | Mail settings test action (v1.5); ticket email piping via IMAP; notifications for invoices/payments. |

### 2.9 Security Advisories (CVEs)

Source: GitHub Security Advisories (GHSA-pgcq-8grm-5rx9, GHSA-prhx-9q2h-ph2x), Rapid7, SentinelOne, rescuephp.com, khalidaboubakr.com

| CVE / Advisory | Severity | Version affected | Fixed in | Description |
|----------------|----------|------------------|----------|-------------|
| CVE-2026-103026 (GHSA-prhx-9q2h-ph2x) | High | < 1.5.7 | 1.5.7 | Unauthenticated arbitrary method invocation in Livewire `HasConfirmation` trait; reach inherited `fill()`, overwrite `#[Locked]` properties (checkout totals, pricing, user associations). |
| GHSA-pgcq-8grm-5rx9 | — | — | — | Race condition in `payWithCredit()`: credit double-spend via `lockForUpdate()` without transaction. |
| CVE-2026-71537 (SentinelOne) | — | — | — | Race condition in concurrent downgrade requests (`Upgrade.php::doUpgrade()`). |
| CVE-2026-44583 / 44584 / 44585 | 5.3 / 4.3 / 5.4 | < 1.5.0 | 1.5.0 | Resolved in v1.5.0 (details shared post-patch window). |

**Implication:** Generation 3 must enforce Paymenter >= v1.5.7 (preferably v1.6.0) before enabling any integration, and the installer's requirements checker must flag outdated/insecure versions.

### 2.10 Community Extensions & Themes

Source: https://paymenter.org/marketplace (Marketplace — showed 0 items at fetch time, loads dynamically)  
Source: https://github.com/Paymenter/Extensions (Extensions repo — public archive)  
Source: various marketplace/search results

**Classification: Community-supported (not official Paymenter core).**

- Official extensions repo (`github.com/Paymenter/Extensions`) is a **public archive** — not actively maintained as primary distribution channel.
- Marketplace (`paymenter.org/marketplace/extensions`) hosts community extensions/themes; provenance, maintenance status and licenses vary.
- Examples found (community): Payfim crypto gateway, Paymos crypto gateway, OxaPay gateway, GrineoPay crypto gateway, Sleek-Theme (GPLv3), Voslin-Theme (MIT, under construction), paymenter-division-enhanced-theme, Custom Page & Footer editor, ThemeManager, Venom premium theme, AdvancedPterodactyl (Pterodactyl v2), paymenter-pterodactyl-v2 (ziroxonline111).
- **Risk:** community extensions are untrusted input (rule 2.5). Generation 3 must: inspect before installing, show license/provenance/maintenance status, sandbox where possible (not natively supported by Paymenter), never auto-execute, require explicit approval, and classify each as official/community/experimental/custom in UI and docs.

### 2.11 Laravel Production Best Practices

Source: general Laravel knowledge applied to Paymenter stack (Laravel + Filament + Livewire v4 + Tailwind + Vite)

- **Caching**: `php artisan config:cache`, `route:cache`, `view:cache`, `event:cache` in production; clear after theme/extension changes (`optimize:clear`).
- **OPcache**: `opcache.enable=1`, `opcache.validate_timestamps=0` in production, `opcache.memory_consumption` tuned to RAM.
- **JIT**: only with measured evidence; not default-recommended for billing workloads.
- **Octane**: evaluate only if compatible with Filament/Livewire; document risks (stateful long-running requests, memory leaks).
- **Queues**: Redis driver, systemd-supervised `queue:work`, retry/backoff, monitor failed jobs.
- **Scheduler**: cron every minute (`schedule:run`).
- **Redis**: cache/sessions/queues; memory limits (`maxmemory`), eviction policy (`allkeys-lru`), persistence (RDB/AOF) per durability needs.
- **DB**: slow query log, index suggestions (never automatic schema changes), `innodb_buffer_pool_size`, connection pooling, backups before migrations.
- **Web server**: Nginx `fastcgi_pass` to PHP-FPM socket, `client_max_body_size 100m+`, gzip/brotli, HTTP/2, keepalive, TLS 1.2/1.3, rate limiting, `TRUSTED_PROXIES` + `APP_URL` consistency behind reverse proxy/Cloudflare.
- **Secrets**: never in logs/reports/TUI; `.env` and `APP_KEY` backed up separately; SSH host key verification for remote installs.

---

## 3. Architecture Design

### 3.1 Module Layout (reusing Gen 2)

```
AutoPteroBill/
├── engine/rust-core/              # Gen 2: scanner, hardware, concurrent, python-bindings (untouched)
├── paymenter/                     # NEW: Generation 3 Paymenter suite
│   ├── installer/                 # requirements checker, guided installer, domain/SSL, Docker/bare-metal
│   ├── lifecycle/                 # updates (backup/preview/rollback), staging, multi-instance, uninstall/repair
│   ├── optimizer/                 # performance optimizer (Laravel/PHP-FPM/Redis/DB/Nginx/frontend)
│   ├── extensions/                # gateway/server extension installer (marketplace + ZIP)
│   ├── themes/                    # theme builder/editor (reuse Gen 2 themes concepts adapted to Paymenter)
│   ├── health/                    # health & diagnostics, log viewer, exportable report
│   ├── bridge/                    # Python↔Paymenter API/CLI bridge (reuses Gen 2 rust_bridge patterns)
│   └── ui/                        # Beginner/Advanced mode views (reuse Gen 2 interface/)
├── core/                          # Gen 1/2 (untouched)
├── performance/                   # Gen 2 (untouched)
├── interface/                     # Gen 2 Beginner/Advanced modes (untouched, extended for Paymenter)
├── localization/                  # Gen 2 EN/ES (untouched, extended with Paymenter keys)
├── tests/                         # Gen 1/2 + Gen 3 tests
├── engine/rust-core/...           # Gen 2 (untouched)
├── GENERATION2_BLUEPRINT.md       # Gen 2 (updated)
├── GENERATION3_PAYMENTER_BLUEPRINT.md  # NEW: this document (Part 1)
└── MEMORY.md                      # updated with Gen 3 status
```

**Reuse from Gen 2:**
- Rust core (`engine/rust-core/`) for system scanning, hardware detection, concurrency limiting during Paymenter operations.
- `performance/` optimizer scaffolding for the Paymenter performance subsystem.
- `interface/` Beginner/Advanced modes for guided vs. advanced Paymenter workflows.
- `localization/` EN/ES i18n for all Paymenter-facing strings.
- `core/ui` Rich TerminalUI for terminal workflows (unchanged).
- Backup/rollback system from Gen 1/2 for Paymenter updates and theme changes.

### 3.2 Paymenter Installer & Lifecycle Manager

**4.1 Requirements checker** — validates PHP 8.3+, extensions (`common cli gd mysql mbstring bcmath xml fpm curl zip intl redis`), Composer, MariaDB 10.11+, Redis, Nginx/Apache, permissions, disk, RAM, ports (80/443), DNS, SSL, firewall. Output: pass/warning/fail with explanations. Never modifies without approval.

**4.2 Guided installation** — Beginner wizard (recommended defaults: `/var/www/paymenter`, MariaDB, Redis, Nginx, `www-data`, systemd + cron). Advanced (manual paths, users, DB, queue/cache/session drivers, mail, timezone, web server). Local + remote (SSH with verified host keys via Paramiko). Docker and bare-metal with documented tradeoffs (Docker Desktop on Win/macOS = dev only; production on Linux via SSH).

**4.3 Domain & SSL assistant** — DNS checks, Let's Encrypt guidance, reverse proxy + Cloudflare compatibility notes (Cloudflare "Orange Cloud" breaks Wings/Paymenter API; DNS-only recommended unless tuned).

**4.4 Updates** — detect installed vs latest (GitHub Releases API), read changelog, warn about breaking changes (e.g. v1.5→v1.6 Pterodactyl v2 route changes, CVEs), validate upgrade path, backup (files, DB, `.env`), preview, approve, rollback.

**4.5 Staging** — create staging copy of production (sanitized data option), test updates/themes there, promote with approval. Never test on production without consent (rule 5.9).

**4.6 Health & diagnostics** — web, PHP-FPM, DB, Redis, queue workers, scheduler/cron, disk, permissions, SSL expiry, mail. Log viewer with filters and plain-language explanations. Exportable diagnostic report with secrets removed (rule 2.6).

**4.7 Multi-instance** — production, staging, multiple brands where technically feasible (separate `/var/www/paymenter-*` installations, separate DBs, separate queue workers).

**4.8 Uninstall/repair** — repair permissions, re-run migrations safely, clear caches, rebuild assets, with confirmation.

### 3.3 Performance Optimizer (Gen 5.1–5.11)

**Measure first, optimize second.** Reuses Gen 2 `performance/` optimizer + Rust engine.

- **Application**: config/route/view/event caching; OPcache review (preload, `validate_timestamps`, memory); JIT only with evidence; Octane only if compatible, document risks.
- **PHP-FPM**: pool tuning from real RAM + measured per-process memory.
- **Queues/scheduler**: systemd/Supervisor worker supervision, worker count, retry/backoff, stuck/failed jobs, backlog alerts.
- **Cache/sessions**: Redis; memory limits, eviction, persistence.
- **Database**: slow query analysis, index suggestions (suggestions only, never automatic schema changes), table bloat, buffer pool/connection tuning, backup before maintenance.
- **Web server**: Nginx/Apache tuning, gzip/brotli, static caching, HTTP/2/3, keepalive, FastCGI buffers, rate limiting, TLS settings.
- **Frontend**: asset size analysis, caching headers, image optimization, CDN guidance.
- **Benchmarks**: reproducible before/after (home, store, product, checkout, client area, admin, API): response time, throughput, memory, CPU, query count/time.
- **Load testing**: staging only, never production without explicit consent.
- **Resource profiles**: small VPS / medium / large / custom; limits for weak controller computers.
- **Continuous watch**: detect regressions after updates/theme changes.
- Every change: previewed, individually approvable, reversible. Never sacrifice billing accuracy or payment security for speed.

### 3.4 Security Model

- Rule 2.5: extensions/themes/scripts are untrusted — inspect before install, never auto-execute, explicit approval, backup before overwrite, rollback where possible.
- Rule 2.6: no secrets/tokens/customer/payment data in logs/reports/TUI.
- Enforce Paymenter >= v1.5.7 (prefer v1.6.0) before integration (CVE mitigations).
- SSH host key verification for remote installs; `APP_KEY` backed up separately.
- HTTPS-only downloads (rule from Gen 2).

### 3.5 i18n Integration (EN/ES)

Rule 2.7: everything user-facing through i18n. Gen 2 `localization/` extended with Paymenter keys (installer, optimizer, extensions, themes, health). Key parity validator from Gen 2 reused.

### 3.6 Beginner/Advanced Modes

Rule 2.8: every feature works in Beginner (guided, explained, safe defaults) and Advanced (full control, detailed logs). Gen 2 `interface/` extended with Paymenter wizards; interactive `TerminalUI` wiring remains pending (known limitation from Gen 2).

---

## 4. Feature Classification

Per rule 2.1, every feature classified as: officially supported by Paymenter / community-supported / experimental / requires custom development. Shown in UI and docs.

| Feature | Classification | Basis |
|---------|---------------|-------|
| Paymenter core install (bare-metal/Docker) | Officially supported | Official docs |
| Pterodactyl server extension (v1 + v2) | Officially supported | Official docs (v1.6+ native v2) |
| Gateways: Mollie, PayPal, Stripe | Officially supported | Official docs |
| Gateways: Payfim, Paymos, OxaPay, GrineoPay | Community-supported | Marketplace (third-party) |
| Theme system (create/build/activate) | Officially supported | Official docs |
| Extension installer (ZIP upload + enable) | Officially supported | Official docs |
| REST API (OpenAPI 3.1.2) | Officially supported | Official docs (v1.2+) |
| OAuth2 SSO | Officially supported | Official docs |
| WHMCS importer | Officially supported | Official docs |
| Email piping (IMAP tickets) | Officially supported | Official docs |
| Multi-instance (staging/production brands) | Requires custom development | Not documented as native multi-tenant; Deployer manages separate installs |
| Load testing on production | Experimental / prohibited by policy | Rule 5.9: staging only |
| Octane evaluation | Experimental | Compatibility with Filament/Livewire unverified |
| Community extensions/themes | Community-supported | Varying provenance/maintenance/license |

---

## 5. Implementation Plan (Phases)

**Phase 3a — Research & Architecture (this document)** — complete upon delivery of this blueprint.

**Phase 3b — Paymenter Installer & Lifecycle Manager** — requirements checker, guided installer, domain/SSL, updates (backup/preview/rollback), staging, health, multi-instance, uninstall/repair.

**Phase 3c — Paymenter Performance Optimizer** — measure-first subsystem, PHP-FPM/Redis/DB/Nginx/frontend tuning, benchmarks, load testing, resource profiles, continuous watch.

**Phase 3d — Paymenter Extensions & Themes** — gateway/server extension installer, theme builder/editor, custom pages/footer.

**Phase 3e — Integration & QA** — tie to Egg Manager + Pterodactyl tooling, i18n EN/ES, Beginner/Advanced modes, full test suite, benchmarks, security review.

---

## 6. Known Limitations & Honest Assessment

- **Marketplace fetch returned 0 items** at time of research (loads dynamically via JS); community extension catalog is not a static verified list. Generation 3 will not claim specific community extensions are maintained/safe without independent verification.
- **No extension sandbox** exists in Paymenter; extensions run full PHP in-process. Generation 3 adds inspection/approval workflows but cannot sandbox beyond Paymenter's native capabilities.
- **Windows not supported** as Paymenter host; controller may run on Windows/macOS for local dev only, production targets Linux via SSH.
- **Docker Desktop on Win/macOS** is dev/dry-run only; not equivalent to Linux Docker Engine for production.
- **`APP_KEY` loss** = irrecoverable encrypted data; backup is mandatory and cannot be automated without user explicit handling of the key file.
- **v1.6.0 required** for native Pterodactyl v2 support; older Paymenter against Pterodactyl v2 fails (404 on removed `/api/application/nests`).
- **Interactive TerminalUI wiring** for Paymenter Beginner/Advanced modes remains library-level only (inherited Gen 2 limitation).
- **Benchmarks/load tests** must be measured, not assumed; no performance claims made until implemented and tested (rule 2.9).

---

## 7. Next Steps (upon Part 2–4 delivery)

Once Parts 2, 3 and 4 of this master prompt are delivered, implementation begins per the phases above, starting with Phase 3b (Installer & Lifecycle Manager) and Phase 3c (Performance Optimizer), reusing Gen 1/2 modules without modification.
