# GENERATION 2 BLUEPRINT — UNIVERSAL HOSTING DEPLOYER (ADVANCED)

> **Status**: Ready for Implementation  
> **Based on**: Complete audit of Generation 1 (82 Python modules, 86 tests passing), local Pterodactyl v2 inspection, official egg repositories research  
> **Date**: 2026-12-19

---

## 1. EXISTING ARCHITECTURE ANALYSIS (GENERATION 1)

### 1.1 Current Project Structure (COMPLETE — 82 modules, 86 tests)

```
HostingDeployer/
├── main.py                                    # Entry point
├── core/                    # 11 modules — application logic
│   ├── application.py       # HostingDeployerApp orchestrator
│   ├── menu.py              # TerminalUI — Rich-based UI (35+ paymenter i18n keys)
│   ├── scanner.py           # SystemScanner — read-only inventory
│   ├── compatibility.py     # CompatibilityEngine — version matrix (YAML-driven)
│   ├── installer_engine.py  # InstallerEngine — step runner (explain→confirm→execute→verify→rollback)
│   ├── dependency_manager.py# DependencyManager — PHP, Docker, MariaDB, Redis, Nginx
│   ├── configuration_manager.py # Config + i18n (EN/ES, 200+ keys)
│   ├── logger.py            # AuditLogger + secret redaction
│   ├── security.py          # SecretRegistry, InputValidator, SSH host keys
│   ├── exceptions.py        # Custom exceptions with remediation
│   └── backup_manager.py    # BackupManager — tar.gz + SHA256 + rotation
├── deployment/              # 4 modules — execution
│   ├── base.py              # CommandExecutor, DryRunExecutor
│   ├── local.py             # LocalExecutor
│   ├── ssh.py               # SSHExecutor (Paramiko, known_hosts)
│   └── remote.py            # Remote deployment helpers
├── infrastructure/          # 5 managers — shared services
│   ├── docker/manager.py    # Docker Engine + Compose v2
│   ├── mariadb/manager.py   # MariaDB install + schema/user provisioning (STDIN password)
│   ├── nginx/manager.py     # Nginx site deploy + backup + nginx -t
│   ├── redis/manager.py     # Redis install + systemd unit name per OS
│   └── ssl/manager.py       # Certbot + Let's Encrypt
├── platforms/               # 4 detectors — cross-platform controller
│   ├── base.py              # ControllerEnvironment model
│   ├── linux/detector.py    # /etc/os-release, docker, systemd-detect-virt
│   ├── macos/detector.py    # sw_vers, Homebrew, Docker Desktop
│   └── windows/detector.py  # WSL2, OpenSSH, PowerShell, Docker Desktop
├── pterodactyl/             # 14 modules — Panel v1/v2, Wings, extensions
│   ├── v1/                  # Panel v1 installer, templates, models
│   ├── v2/                  # Panel v2 installer, templates, models
│   ├── wings/manager.py     # Wings deployment + diagnostics
│   ├── api.py               # Version-aware API client (v1/v2 adapters)
│   ├── allocations/manager.py
│   ├── database_hosts/manager.py
│   ├── nodes/manager.py
│   ├── extensions/          # Marketplace + manual install
│   ├── themes/              # Themes + branding + CSS
│   ├── css/manager.py
│   └── version_manager.py
├── paymenter/               # 9 modules — Paymenter billing
│   ├── installer.py         # Native + Docker workflows
│   ├── models.py            # Pydantic config models
│   ├── templates.py         # Nginx, systemd, .env, Docker Compose
│   ├── version_manager.py   # GitHub releases + baseline v1.6.1
│   ├── integration.py       # Pterodactyl driver validation
│   ├── api.py               # Paymenter API client
│   ├── themes.py            # Theme manager
│   ├── extensions.py        # Extension ZIP install
│   └── utils.py
├── resources/
│   ├── languages/en.yaml, es.yaml   # 200+ i18n keys
│   ├── themes/ (4 themes)           # Obsidian Green, Midnight Blue, Pure Light, Purple Night
│   └── templates/css/
├── configs/compatibility.yaml       # Version matrix for 4 products
├── tests/                           # 15 test files, 86 tests passing
└── research/                        # 8 source docs + sources.md
```

### 1.2 Generation 1 Completion Status — ALL PHASES DONE

| Phase | Feature | Status |
|-------|---------|--------|
| 1 | Research & Blueprint | ✅ Complete |
| 2 | Core Engine (app, scanner, compatibility, installer engine) | ✅ Complete |
| 3 | Pterodactyl v1 Installer | ✅ Complete |
| 4 | Pterodactyl v2 Installer | ✅ Complete |
| 5 | Customization (themes, CSS, extensions, branding) | ✅ Complete |
| 6 | Infrastructure (DB Hosts, Nodes, Wings, Allocations) | ✅ Complete |
| 7 | Paymenter Module | ✅ Complete |
| 8 | Backup & Disaster Recovery | ✅ Complete |
| 9 | Quality Assurance (86 tests) | ✅ Complete |

**Key architectural decisions already made**:
- **Modular, decoupled layers**: presentation (TerminalUI) → application (HostingDeployerApp) → business logic (installers) → infrastructure (managers)
- **Security by default**: SecretRegistry redacts all secrets, STDIN for passwords, no CLI args for credentials
- **Dry-run mode**: DryRunExecutor wraps any executor, records planned ops, executes only read-only
- **Compatibility matrix**: YAML-driven, evaluates OS, PHP, DB, Docker, virtualization per product/mode
- **Installer engine**: Step-based with explain/confirm/execute/validate/rollback, audit logging
- **Cross-platform controller**: Detects Linux/macOS/Windows, routes production to Linux via SSH

---

## 2. LOCAL PTERODACTYL v2 REFERENCE ANALYSIS

### 2.1 Inspection Results (`/Users/antonio/Ptero`)

| Component | Finding | Relevance to Gen 2 |
|-----------|---------|-------------------|
| **Panel** | Custom image `pterodactyl-panel:2.0-local`, port 9090, Spanish locale, custom env | Gen 1 v2 installer should support custom images + locale config |
| **Wings** | `ghcr.io/pterodactyl/wings:latest`, privileged, host Docker socket, detailed config.yml | WingsManager must support custom config.yml + resource limits |
| **Database** | MariaDB 11.4 (not 10.11), performance.cnf, healthchecks | Compatibility matrix needs MariaDB 11.x support |
| **Redis** | 7.4-alpine, maxmemory 512mb, LRU eviction, lazyfree | RedisManager should configure these |
| **Game DB** | Separate MariaDB for game servers | DatabaseHostManager already supports this |
| **Networking** | `pterodactyl_nw` bridge, custom subnet 172.21.0.0/16, IPv6 | WingsManager network config should match |
| **Volumes** | Named volumes for persistence | Docker Compose templates must declare volumes |
| **Resources** | CPU/memory limits + reservations (Docker deploy resources) | WingsManager should support resource limits |
| **Wings Config** | `/wings/etc/config.yml` — detailed (remote, docker, throttles, backups) | WingsManager must generate equivalent config |
| **Extensions** | Empty `extensions/` dir — ready for egg imports | Egg Importer target |
| **Nginx/Proxy** | Panel on 9090, Wings 8080/2022 — no external proxy shown | SSLManager + NginxManager for production |

### 2.2 Actionable Improvements for Generation 1 (to incorporate in Gen 2)
1. **Add MariaDB 11.x support** to compatibility matrix
2. **Support custom Docker images** in v2 installer (Panel + Wings)
3. **Generate Wings config.yml** matching reference (resource limits, network, throttles)
4. **Add Docker resource limits** to compose templates
5. **Support IPv6 Docker networks** in WingsManager
6. **Add locale configuration** to v2 installer prompts

---

## 3. EGG REPOSITORY RESEARCH

### 3.1 Official Repositories
| Repository | URL | Type | Categories |
|------------|-----|------|------------|
| **game-eggs** | `github.com/pterodactyl/game-eggs` | Official | Minecraft, Steam Games, Other Games |
| **application-eggs** | `github.com/pterodactyl/application-eggs` | Official | Discord Bots, Databases, Voice, Web Apps, Programming |

### 3.2 Egg JSON Structure (PTDL_v2)
```json
{
  "meta": { "version": "PTDL_v2", "update_url": null },
  "name": "Paper",
  "author": "parker@pterodactyl.io",
  "description": "High performance Spigot fork...",
  "features": ["eula", "java_version", "pid_limit"],
  "docker_images": { "Java 21": "ghcr.io/pterodactyl/yolks:java_21", ... },
  "startup": "java -Xms128M -XX:MaxRAMPercentage=95.0 -jar {{SERVER_JARFILE}}",
  "config": { "files": "...", "startup": "{...}", "logs": "{}", "stop": "stop" },
  "scripts": { "installation": { "script": "#!/bin/ash\n...", "container": "ghcr.io/pterodactyl/installers:alpine", "entrypoint": "ash" } },
  "variables": [
    { "name": "Minecraft Version", "env_variable": "MINECRAFT_VERSION", "default_value": "latest", "user_viewable": true, "user_editable": true, "rules": "nullable|string|max:20", "field_type": "text" }
  ]
}
```

### 3.3 Egg Categories (from eggs.pterodactyl.io)
| Top Category | Subcategories | Repository |
|--------------|---------------|------------|
| **Games** | Minecraft (Java/Bedrock), Steam Games, Other Games | game-eggs |
| **Applications** | Discord Bots, Databases, Voice, Web Apps, Programming | application-eggs |

### 3.4 Egg Metadata Available via Website
Each egg row exposes via `data-*` attributes:
- `data-name`, `data-category`, `data-runtimes`, `data-steam`, `data-updated`
- `data-download` URL (raw.githubusercontent.com), `data-filename`

### 3.5 Egg Download URLs
Pattern: `https://raw.githubusercontent.com/pterodactyl/{game-eggs|application-eggs}/main/{path}/egg-{name}.json`

---

## 4. RUST MIGRATION FEASIBILITY

### 4.1 Performance-Critical Components Analysis

| Component | Current (Python) | Rust Benefit | Migration Priority | Effort |
|-----------|------------------|--------------|-------------------|--------|
| **System Scanner** (`core/scanner.py` — 400+ lines) | subprocess + parsing | 10-50x faster probes, native `libmount`, `libudev` | **HIGH** | Medium |
| **Hardware Detection** (`platforms/*/detector.py`) | subprocess calls | Direct syscalls, no process spawn | **HIGH** | Medium |
| **Dependency Manager** (`core/dependency_manager.py`) | apt/dnf/yum subprocess | libalpm, libdnf, libapt bindings | **MEDIUM** | High |
| **Installer Engine** (`core/installer_engine.py`) | Python step orchestration | Async task graph, better concurrency | **MEDIUM** | Medium |
| **SSH/Remote Deployment** (`deployment/ssh.py`) | Paramiko | `ssh2`/`libssh` — faster, less memory | **MEDIUM** | High |
| **File Operations** (write_file, read_file) | Python I/O | `tokio::fs` — async, zero-copy | **LOW** | Low |
| **Configuration Processing** (YAML/JSON) | PyYAML/pydantic | `serde` + `serde_yaml` — faster parse | **LOW** | Low |
| **Concurrent Task Execution** | ThreadPoolExecutor | `tokio` runtime — native async | **MEDIUM** | Medium |

### 4.2 Recommended Migration Strategy: **Hybrid Approach**
- **Phase 2a**: Build `engine/rust-core` as a **separate crate** with C-ABI (`cdylib`)
- **Phase 2b**: Python bindings via `PyO3`/`maturin` — import as `hosting_deployer_rust`
- **Phase 2c**: Gradual substitution — scanner first, then hardware detection
- **Keep**: All business logic (installers, models, UI) in Python — Rust only for hot paths

### 4.3 Cross-Platform Build Targets
```toml
# Cargo.toml targets
[build]
target = [
  "x86_64-unknown-linux-gnu",
  "aarch64-unknown-linux-gnu",
  "x86_64-apple-darwin",
  "aarch64-apple-darwin",
  "x86_64-pc-windows-msvc",
  "aarch64-pc-windows-msvc"
]
```

### 4.4 TUI Evaluation
- **Ratatui** (Rust) — excellent for new terminal UI, but Generation 1's `TerminalUI` (Rich-based) is fully functional
- **Recommendation**: Keep Rich-based UI for Generation 2; Ratatui only if we rewrite the entire frontend in Rust (not planned)

---

## 5. PERFORMANCE OPTIMIZER DESIGN

### 5.1 Architecture
```
performance/
├── cache/
│   ├── CacheManager          # Redis/Memory hybrid cache
│   ├── ProbeCache            # Cached scanner results (TTL-based)
│   └── DependencyCache       # Cached package versions
├── concurrency/
│   ├── TaskPool              # tokio-based async pool (replaces ThreadPoolExecutor)
│   ├── StepScheduler         # DAG-aware step execution
│   └── ConcurrencyLimiter    # Semaphore-based resource limits
├── optimizer/
│   ├── ResourceMonitor       # CPU/RAM/Disk/Net sampling (1s interval)
│   ├── BottleneckDetector    # Analyzes step timing + resource usage
│   └── InstallationProfiler  # Benchmarks vs baseline
└── benchmarks/
    ├── BenchmarkRunner       # Automated benchmark suite
    └── BaselineStore         # Historical performance data
```

### 5.2 Key Optimizations
| Area | Optimization |
|------|--------------|
| **Scanner** | Parallel probe execution, cached results (TTL 5min) |
| **Dependency Install** | Parallel package installation where safe (Docker + MariaDB + Redis) |
| **Installer Engine** | DAG-based step execution — independent steps run concurrently |
| **SSH** | Connection pooling, multiplexed channels |
| **Resource Monitoring** | Background sampler (1s interval) feeds `BottleneckDetector` |
| **Caching** | Probe results, GitHub API responses, package metadata cached |

### 5.3 Hardware Adaptation
- Detect CPU cores → set `max_concurrent_steps = min(cores, 4)`
- Detect RAM → adjust cache sizes, batch sizes
- Detect SSD vs HDD → adjust I/O concurrency
- Respect `ulimit` and cgroup limits in containers

---

## 6. ADVANCED EGG MANAGER TECHNICAL DESIGN

### 6.1 Module Structure
```
eggs/
├── models/                  # Pydantic models (COMPLETE)
├── repository/              # GitHub API client + caching (COMPLETE)
├── browser/                 # Search, filter, inspect (COMPLETE)
├── importer/                # Download → validate → import via Panel API (COMPLETE)
├── compatibility/           # v1/v2 schema, docker images, variables (COMPLETE)
├── updater/                 # Sync → diff → preview → approve → update (COMPLETE)
├── optimizer/               # RAM/CPU/Storage/Java/Docker/Startup analysis (COMPLETE)
└── __init__.py              # Public API exports
```

### 6.2 Security Considerations (IMPLEMENTED)
- **Never execute installation scripts directly** — they run in Panel's container
- **Validate JSON schema** before accepting any egg (PTDL_v1 / PTDL_v2)
- **Inspect scripts** for dangerous patterns (`curl | bash`, `wget | sh`, `eval`, etc.)
- **Download via HTTPS only** — verify against known repositories
- **User approval required** for every import/update
- **Backup existing eggs** before overwrite

### 6.3 Compatibility Analyzer (v1 ↔ v2)
| Check | v1 → v2 Migration |
|-------|-------------------|
| **Metadata version** | `PTDL_v1` → `PTDL_v2` |
| **Docker images** | Legacy `pterodactyl/` → `ghcr.io/pterodactyl/yolks:` |
| **Scripts** | Single `script` → `scripts.installation` with container/entrypoint |
| **Variables** | Ensure `field_type`, `rules.enum` for select |
| **Startup** | Add `-XX:MaxRAMPercentage`, Aikar flags |
| **Features** | `java_version` requires multi-Java docker images |

### 6.4 Egg Optimizer Analysis
| Analysis | Method |
|----------|--------|
| **Java Version** | Map MC version → Java (1.20.4→21, 1.18.2→17, 1.16.5→8) |
| **Startup Flags** | Detect deprecated (CMS), recommend Aikar flags, MaxRAMPercentage |
| **Docker Images** | Flag legacy registries, recommend yolks, pin versions |
| **Resource Estimates** | Base + per-player formulas by category (MC Paper: 1GB base + 80MB/player) |

---

## 7. THEME STUDIO ARCHITECTURE (IMPLEMENTED)

### 7.1 Module Structure
```
themes/
├── library/                 # Built-in + user themes (COMPLETE)
├── studio/                  # Main customization controller (COMPLETE)
│   ├── palettes.py          # PaletteManager + built-in palettes (COMPLETE)
│   ├── models.py            # Theme, ThemeMetadata, BrandingConfig, ColorScheme (COMPLETE)
│   ├── css_editor/          # CSSEditor + validation + presets (COMPLETE)
│   ├── login_designer/      # LoginDesigner + presets (COMPLETE)
│   └── dashboard_designer/  # DashboardDesigner + layouts (COMPLETE)
└── resources/themes/        # 4 built-in themes (Obsidian Green, Midnight Blue, Pure Light, Purple Night)
```

### 7.2 Key Features (ALL IMPLEMENTED)
| Feature | Implementation |
|---------|----------------|
| **Theme Library** | 4 built-in themes + user theme install/uninstall/import/export |
| **Color Customization** | ColorCustomizer + ColorWheel (complementary, triadic, analogous, shades) + ContrastChecker (WCAG) |
| **Typography Manager** | Font families, sizes, weights, line heights via CSS variables |
| **Gradient Editor** | Linear, radial, conic, mesh gradients |
| **Effect Manager** | Shadows, borders, transitions, focus rings |
| **CSS Editor** | Syntax validation, minification, formatting, variable extraction, live preview |
| **Login Designer** | 4 presets (minimal, branded, gaming, corporate) + particle animations |
| **Dashboard Designer** | 4 layouts (standard, minimal, admin, operator) + 8 card components + drag-reorder |

### 7.3 Pterodactyl v1 vs v2 Theme Compatibility
| Feature | v1 | v2 |
|---------|-----|-----|
| CSS Variables | Limited | Full (design tokens) |
| Extension Themes | Manual | `.pteroext` packages |
| Login Page | Custom CSS | Native customization |
| Dashboard | Fixed | Configurable |
| **Implementation** | Custom CSS injection + backup/restore | Design token system + extension themes |

---

## 8. LAYOUT MANAGER ARCHITECTURE (IMPLEMENTED)

### 8.1 Module Structure
```
layout/
├── __init__.py              # Public layout exports
├── sidebar/                 # SidebarManager (COMPLETE)
├── dashboard/               # LayoutManager + grid matrix builder (COMPLETE)
├── navigation/              # NavigationManager (permission tree, active route, breadcrumbs)
└── profiles/                # ProfileManager (Beginner/Advanced/Minimal/Administrator/Custom)
```

### 8.2 Sidebar Manager (IMPLEMENTED)
- **Default configs** for v1 (6 top-level items) and v2 (9 top-level items + nested children)
- **Operations**: add/remove/update/move/reorder/visibility/badge
- **Sections**: MAIN, ADMIN, SETTINGS, CUSTOM
- **CSS generation** with collapsed state, mobile overlay, badges (valid `color-mix` active state; partial color schemes supported)
- **Import/Export** JSON config with validation (unsafe IDs, malformed structure, duplicates rejected; failed import leaves existing config untouched)
- **Safety**: deep-copied defaults per instance, move validation before detach (no item loss), cycle prevention when reparenting

### 8.3 Dashboard Layout Manager (IMPLEMENTED)
- **4 predefined layouts**: standard, dashboard, admin, minimal (deep-copied per instance)
- **CSS Grid areas**: validated areas + proper `grid-template-areas` row matrix; overlap/duplicate/unsafe names rejected
- **Card components**: 8 types (stats, servers, resources, activity, quick-actions, health, server-resources, backup-status)
- **Responsive breakpoints**: mobile (640px), tablet (1024px), desktop (1280px)
- **Density modes**: compact/comfortable/spacious
- **Color schemes**: partial schemes merge with defaults; `:root` layout variables emitted; `apply_layout` forwards `color_scheme`

### 8.4 Navigation Profiles (IMPLEMENTED)
| Profile | Sidebar | Dashboard | Target User |
|---------|---------|-----------|-------------|
| **Beginner** | Simplified (5 top-level items) | `minimal` dashboard layout (3 cards) | New admins |
| **Advanced** | Full (9 top-level items + nested) | `admin` dashboard layout (6 cards, spacious) | Experienced |
| **Minimal** | Collapsed, icon-first (4 items) | `minimal` dashboard layout (3 cards) | Small screens |
| **Administrator** | All items + admin section flag | `admin` dashboard + `standard` grid layout | Root admins |
| **Custom** | User-defined (not modified automatically) | `default` dashboard + `standard` grid layout | Power users |

---

## 9. BEGINNER / ADVANCED MODE (IMPLEMENTED — LIBRARY LEVEL)

### 9.1 Architecture
```
interface/
├── beginner/                # GuidedMode (COMPLETE)
├── advanced/                # AdvancedMode (COMPLETE)
└── mode_switcher/           # ModeManager + ConfigAdapter (COMPLETE)
```

### 9.2 Beginner Mode Features
- **Guided configuration**: Step-by-step with explanations
- **Simplified menus**: Reduced options, recommended defaults
- **Technical explanations**: "What this does" for each setting
- **Installation wizards**: Full walkthrough with confirmations
- **Clear error messages**: "What happened + how to fix" (not stack traces)
- **Simplified Egg importing**: Curated list, one-click install
- **Guided theme installation**: Color picker only, no CSS

### 9.3 Advanced Mode Features
- **Full configuration access**: All options exposed
- **Advanced networking**: VLAN, custom DNS, proxy config
- **Manual resource configuration**: CPU/RAM/Disk limits per server
- **Detailed logs**: Raw output, API debug, performance metrics
- **Advanced Egg management**: Full repo access, compatibility override
- **Custom deployment options**: Custom images, custom compose, custom scripts
- **Detailed diagnostics**: Bottleneck reports, resource history, benchmark results
- **Performance controls**: Concurrency limits, cache tuning, scheduler tuning

### 9.4 Mode Switching
- **Single source of truth**: Config stored once, mode = view filter only
- **PreferenceStore**: Persists mode choice atomically in JSON (default `~/.config/hosting-deployer/preferences.json`; corrupt/invalid files fall back safely)
- **ConfigAdapter**: Deep-copied mode views; advanced-only keys hidden in Beginner; merging changes back preserves hidden values and rejects non-dict section replacements that would erase them
- **ModeManager**: mode state, toggle, localized descriptions, lazy handler selection (`GuidedMode`/`AdvancedMode`), reload from preference store

### 9.5 Implementation Status & Limitations
- **Implemented and tested (44 tests in `tests/test_interface_modes.py`)**: menus, explanations, wizard steps/validation, friendly errors, curated egg filters + guarded import wrapper, color-only guided theme install, advanced option builders (network/resource/logging/egg/deployment/performance), diagnostics payload, detailed error formatting, preference persistence and lossless config adaptation.
- **Limitations**: these modules are library-level. The interactive Rich `TerminalUI` flows are not yet wired to the mode switcher, so the modes are not selectable from the main menu yet. Wizard steps collect/validate answers but do not themselves execute deployments; curated egg imports still rely on `EggImporter` approval callbacks and official repositories.

---

## 10. MULTILINGUAL SYSTEM (EN/ES) — ENHANCEMENT PLAN

### 10.1 Current State (PHASE 9 IMPLEMENTED)
- **319 keys per language** in `resources/languages/{en,es}.yaml` (216 Gen1 + 103 new Gen2 keys)
- **Full parity** validated by `localization/__init__.py` (`validate_language_directory`) and `tests/test_localization.py` (8 tests)
- **LocalizationManager** with English fallback and stable dot-notation keys
- **Gen2 keys added**: `mode.beginner.*` (mode name/description, menu, explanations, wizard steps/errors, friendly error, egg categories/import, theme messages), `mode.advanced.*` (name/description, menu, option sections, error labels), `layout.profiles.*` (titles/descriptions/target users, used by localized `ProfileManager`)
- **Not yet added**: catalog strings for Egg Manager/Theme Studio/Performance/Rust UI screens that are not yet wired into `TerminalUI`; those prefixes remain future work.

### 10.2 Remaining Expansion (future UI wiring)
| Module | Key Prefixes | Status |
|--------|--------------|--------|
| Beginner Mode | `mode.beginner.*` | DONE (EN/ES) |
| Advanced Mode | `mode.advanced.*` | DONE (EN/ES) |
| Layout profiles | `layout.profiles.*` | DONE (EN/ES) |
| Egg Manager / Browser / Importer / Updater | `egg.*` | Pending UI wiring |
| Theme Studio / CSS / Login / Dashboard | `theme.*` | Pending UI wiring |
| Performance / Rust Engine | `performance.*`, `rust.*` | Pending UI wiring |

### 10.3 Technical Approach
- **Centralized**: All translations in `resources/languages/{en,es}.yaml`
- **Keys**: Dot-notation (`mode.beginner.menu.guided_setup`)
- **Validation**: `localization.validate_language_directory` detects missing/extra/empty keys across `en`/`es`; CI check can call it directly
- **Fallback**: English → requested language → key itself (verified in tests)
- **Not implemented**: pluralization/ICU MessageFormat via `babel` (dependency not added); plural forms currently use slash notation in strings

---

## 11. SECURITY EXTENSIONS

| Area | Generation 1 | Generation 2 Additions |
|------|--------------|------------------------|
| **Egg Scripts** | N/A | Static analysis (AST), dangerous pattern detection, sandboxed preview |
| **Theme CSS** | Basic validation | CSP-compatible validation, no `expression()`, no `javascript:` URLs |
| **External Repos** | Marketplace only | GitHub raw URL validation, signature verification (cosign/sigstore) |
| **Credentials** | SecretRegistry, STDIN | Hardware-backed keystore (macOS Keychain, Windows Credential Manager, libsecret) |
| **SSH** | Paramiko + known_hosts | Ed25519 only, key rotation reminders, hardware keys (YubiKey) |
| **Rollback** | BackupManager | Point-in-time snapshots, ZFS/btrfs integration where available |
| **Audit** | JSONL audit log | Structured events + correlation IDs, SIEM export |

---

## 12. ARCHITECTURAL INTEGRATION PLAN

### 12.1 New Module Layout
```
HostingDeployer/
├── engine/
│   └── rust-core/                 # Cargo workspace (Phase 2)
│       ├── Cargo.toml
│       ├── scanner/
│       ├── hardware/
│       ├── concurrent/
│       └── python-bindings/       # PyO3/maturin
├── performance/                   # Phase 3
│   ├── cache/
│   ├── concurrency/
│   ├── optimizer/
│   └── benchmarks/
├── eggs/                          # Phase 4-5 (COMPLETE)
│   ├── repository/
│   ├── browser/
│   ├── importer/
│   ├── compatibility/
│   ├── updater/
│   ├── optimizer/
│   └── models/
├── themes/                        # Phase 6 (COMPLETE)
│   ├── library/
│   ├── studio/
│   ├── palettes/
│   ├── css-editor/
│   ├── login-designer/
│   └── dashboard-designer/
├── layout/                        # Phase 7 (COMPLETE)
│   ├── sidebar/
│   ├── dashboard/
│   ├── navigation/
│   └── profiles/
├── interface/                     # Phase 8 (COMPLETE, library level)
│   ├── __init__.py
│   ├── beginner/                  # GuidedMode
│   ├── advanced/                  # AdvancedMode
│   └── mode_switcher/             # ModeManager, ConfigAdapter, PreferenceStore
├── localization/                  # Phase 9 (COMPLETE)
│   └── __init__.py                # flatten_keys, validate_language_directory, find_missing_keys
resources/languages/               # en.yaml + es.yaml (319 keys each, parity tested)
├── analyzers/                     # Phase 1 + 9
│   ├── pterodactyl-v2/
│   └── local-environment/
└── core/                          # Extended
    ├── mode_manager.py            # Beginner/Advanced mode
    └── (existing modules)
```

### 12.2 Dependency Graph
```
Generation 1 (complete)
    │
    ├─▶ engine/rust-core (independent, Python bindings)
    │
    ├─▶ performance/* (uses rust-core.concurrent)
    │
    ├─▶ eggs/* (uses performance.cache, core.api)
    │
    ├─▶ themes/* (uses core.ui, core.installer_engine)
    │
    ├─▶ layout/* (uses core.ui, themes.studio)
    │
    ├─▶ interface/* (uses all above)
    │
    └─▶ localization/* (pervasive)
```

---

## 13. TESTING & QA EXTENSIONS

### 13.1 New Test Categories
| Category | Tests |
|----------|-------|
| **Rust Integration** | Scanner parity, hardware detection accuracy, PyO3 bindings |
| **Cross-platform Builds** | Linux x64/ARM64, macOS Intel/ARM, Windows x64/ARM64 |
| **Performance Benchmarks** | Scanner speedup, installer concurrency, cache hit rates |
| **Egg Downloads** | Repository sync, metadata parsing, schema validation |
| **Egg Imports** | Panel API integration, duplicate detection, rollback |
| **v1/v2 Compatibility** | Schema diff, docker image migration, variable mapping |
| **Theme Installation** | CSS injection, variable substitution, preview accuracy |
| **CSS Validation** | Syntax check, CSP compliance, minification round-trip |
| **Layout Customization** | Grid area mapping, responsive breakpoints, density |
| **Language Switching** | Key parity, pluralization, fallback behavior |
| **Backup/Rollback** | Point-in-time restore, ZFS/btrfs snapshot |
| **Security** | Egg script AST analysis, CSS CSP, SSH key rotation |

### 13.2 CI/CD Requirements
- **GitHub Actions** (implemented: `.github/workflows/ci.yml`): Python pytest job (3.11/3.13); Rust matrix ubuntu/macos/windows with stable toolchain, `cargo fmt --check`, `cargo clippy --workspace --all-targets -- -D warnings`, `cargo test --workspace --all-targets`, native benchmark smoke (scanner + hardware), Python tests with native engine loaded; `rust-audit-and-wheel` job: `cargo audit` + maturin wheel build + smoke test.
- **Rust**: `cargo test --all-targets`, `cargo clippy`, `cargo audit` (CI only locally).
- **Python**: `pytest -q` + optional `mypy`/`ruff`/`bandit` (not installed locally).
- **Benchmarks**: `cargo run --release -p hosting_deployer_scanner --example scanner_benchmark` / `hardware_benchmark` + Python `python -m performance.benchmarks.scanner_benchmark --iterations N`; baselines stored as CI artifacts.
- **Cross-compile**: CI compiles natively per runner (no `cross`); design targets x86_64/aarch64 Linux, macOS, Windows.

---

## 14. IMPLEMENTATION ROADMAP

| Phase | Focus | Est. Effort | Dependencies | Risk |
|-------|-------|-------------|--------------|------|
| **1** | Research & Architecture (THIS DOC) | 1 week | Gen 1 complete | LOW |
| **2** | Rust Performance Engine — DONE (`engine/rust-core/` workspace: scanner, hardware, concurrent, python-bindings). 30 Rust tests green; 11 PyO3 classes registered; scanner cross-platform (macOS/Linux/Windows design); maturin `pyproject.toml` + root `rust` extra; CI `.github/workflows/ci.yml` (Linux/macOS/Windows); `scripts/build_rust_engine.py` + `scripts/qa_rust.py`; opt-in scanner backend `backend="python"|"rust"|"auto"` en `core/scanner.py`; benchmarks nativos (ejemplos `scanner_benchmark`/`hardware_benchmark`) + `performance/benchmarks/scanner_benchmark.py` CLI. Limitaciones: `maturin`/`cargo-audit` no instalados localmente (solo CI); Windows no probado en runtime; macOS sin GPU/sensores; `io_stats`/`memory.modules` no disponibles con sysinfo 0.30. | 3-4 weeks | PyO3, maturin, cross-compile | MEDIUM |
| **3** | Performance Optimizer — DONE (`performance/`: cache, concurrency, optimizer, benchmarks; 57 tests green, optional Rust backend with pure-Python fallback) | 2 weeks | Phase 2 | LOW |
| **4** | Egg Manager (Core) — DONE (`eggs/`; 66 tests in `tests/test_eggs_manager.py`) | 3 weeks | Phase 1, core.api | MEDIUM |
| **5** | Egg Optimizer — DONE (`eggs/optimizer`; included in the 66 tests) | 2 weeks | Phase 4 | LOW |
| **6** | Theme Studio — DONE (`themes/`; themes tests in `tests/test_themes_layout.py`, 58 tests total with layout) | 3 weeks | Phase 1, core.themes | MEDIUM |
| **7** | Layout Manager — DONE (`layout/sidebar`, `dashboard`, `navigation`, `profiles`; hardened + tested) | 2 weeks | Phase 6 | LOW |
| **8** | Beginner/Advanced Modes — DONE at library level (`interface/`; 44 tests in `tests/test_interface_modes.py`; interactive UI wiring pending) | 2 weeks | All prior phases | MEDIUM |
| **9** | Multilingual Integration — DONE for Gen2 mode/profile keys (319 keys/language; parity validator + 8 tests; ICU pluralization pending) | 1 week | All phases | LOW |
| **10** | Final QA & Integration — DONE for module QA: full Python suite **319 tests green**, compileall + import checks clean; remaining limitation: mode switcher not yet wired into interactive `TerminalUI` | 2 weeks | All phases | HIGH |
| **Total** | | **~21-23 weeks** | | |

---

## 15. KEY RISKS & MITIGATIONS

| Risk | Impact | Likelihood | Mitigation |
|------|--------|------------|------------|
| **Rust cross-compilation failures** (esp. macOS ARM64 from Linux) | Blocks Phase 2 | MEDIUM | Use GitHub Actions macOS runners; test early |
| **Egg repository structure changes** | Breaks importer | MEDIUM | Version-pinned repo URLs; schema validation; fallback to local files |
| **Pterodactyl v2 theme API changes** | Theme Studio breaks | MEDIUM | Abstract theme backend; v1/v2 adapters |
| **CSS validation false positives** | Blocks valid customizations | LOW | Allow-list approach; user override |
| **Beginner/Advanced mode config drift** | Data loss on switch | MEDIUM | Single source of truth; mode = view filter only |
| **Performance regression in Python** | Slower than Gen 1 | LOW | Benchmark CI gate; Rust for hot paths only |
| **Translation maintenance burden** | Incomplete i18n | MEDIUM | Automated missing-key detection; Crowdin/POEditor integration |

---

## 16. COMPATIBILITY REQUIREMENTS

| Target | Version | Notes |
|--------|---------|-------|
| **Pterodactyl Panel** | v1.12.x, v2.0.x+ | Separate installers maintained |
| **Wings** | v1.13.x+ | Single manager, v1/v2 compatible |
| **Paymenter** | v1.6.x+ | Native + Docker |
| **MariaDB/MySQL** | 10.11+/8.0+ | MariaDB 11.x now supported (from local ref) |
| **Redis** | 7.x+ | Redis 7.4 in reference |
| **Docker** | 24.x+ | Compose v2 |
| **OS (Target)** | Ubuntu 22.04/24.04, Debian 12/13 | Per official docs |
| **OS (Controller)** | Linux, macOS 13+, Windows 10/11 | Cross-platform |
| **Python** | 3.11+ | Current: 3.13 |
| **Rust** | 1.75+ (MSRV) | For rust-core |

---

## 17. APPROVAL REQUEST

This blueprint represents the complete Generation 2 implementation plan based on:
- ✅ Full audit of Generation 1 codebase (82 modules, 86 tests)
- ✅ Inspection of local Pterodactyl v2 reference (`/Users/antonio/Ptero`)
- ✅ Research of official sources (eggs.pterodactyl.io, GitHub repos, Pterodactyl docs)
- ✅ Identification of all integration points and dependencies

**Ready to proceed with Phase 2 → Rust Engine implementation upon approval.**

---

## 18. NEXT IMMEDIATE ACTIONS (Upon Approval)

1. **Initialize Rust workspace** at `engine/rust-core/` with Cargo.toml
2. **Create scanner crate** — port `core/scanner.py` probes to Rust (sysinfo + tokio)
3. **Create hardware crate** — port `platforms/*/detector.py` to Rust
4. **Create concurrent crate** — TaskPool, StepScheduler, Cache, ResourceMonitor
5. **Create PyO3 bindings** — maturin config, Python module `hosting_deployer_rust`
6. **Add maturin to pyproject.toml** optional dependencies
6. **Update CI** — add Rust toolchain, cross-compilation, maturin build
7. **Benchmark** — compare Python vs Rust scanner on same hardware

**Estimated Phase 2 start → first working Rust scanner: 1 week**