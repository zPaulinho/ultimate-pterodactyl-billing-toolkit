# Generation 4 — Infrastructure, Network, Observability, Minecraft Tools, AI Support & Resilience: Architecture Blueprint

**Project:** AutoPteroBill (Universal Hosting Deployer)  
**Generation:** 4 — Infrastructure, Network, Observability, Minecraft Tools, AI Support & Resilience  
**Parts:** 1–5 delivered (all 8 modules A–H selected via Feature Selection Gate)  
**Status:** Research & blueprint only — **no implementation code** (per master prompt rule: blueprint before code, approval before implementation)  
**Date:** 2026-12-20  
**Sources:** Official documentation & GitHub accessed 2026-12-20 (see Section 16); no unverified claims presented as fact.

---

## 1. Executive Summary

Generation 4 completes the hosting stack on top of Generations 1–3:

- **Gen 1:** Universal Hosting Deployer (Pterodactyl Panel, Wings, installer, Rust engine foundation).
- **Gen 2:** Rust performance engine, optimizer, Egg Manager, Theme Studio, Layout Manager, Beginner/Advanced modes, EN/ES i18n, security model, backups.
- **Gen 3:** Paymenter suite (installer, performance optimizer, themes, store, Pterodactyl integration, gateways, billing audit, fraud protection, automation/backups/DR, monitoring/analytics, security hardening, dev kit, migration, local analyzer, i18n/modes).
- **Gen 4 (this document):** Node & Wings fleet manager, network & DDoS protection, observability, Minecraft client tools, AI support assistant, Minecraft server listing platform, integrated mail (BillionMail), high availability & disaster recovery.

**Architecture rule (preserved):** Extend, never replace. Gen 1/2/3 fully intact. Rust core for hot paths; Python for business logic and UI; Rust TerminalUI unchanged. All Gen 4 modules are **opt-in via the Feature Selection Gate** (Section 12) — disabled modules load nothing and use no resources.

---

## 2. Feature Selection Gate Results

All 8 modules (A–H) were presented one at a time and all were accepted with **Yes**:

| Module | Focus | Decision |
|--------|-------|----------|
| **A** | Node & Wings Fleet Manager | Yes |
| **B** | Network & DDoS Protection | Yes |
| **C** | Observability | Yes |
| **D** | Minecraft Client Tools | Yes |
| **E** | AI Support & Admin Assistant | Yes |
| **F** | Minecraft Server Listing Platform | Yes |
| **G** | Integrated Mail (BillionMail) | Yes |
| **H** | High Availability & Disaster Recovery | Yes |

Per rule 2.1, each module was asked individually with benefits, cost, and risk. Per rule 2.2, the Deployer itself will ask the same before enabling on a real system. Per rule 2.3, choices are stored in a versioned manifest. Per rule 2.4, Beginner Mode asks per module with plain explanations; Advanced Mode asks per sub-feature.

---

## 3. Architecture Blueprint

### 3.1 Module Layout (adapted to existing structure)

```
HostingDeployer/
├── fleet/                          # NEW — Module A: Node & Wings
│   ├── requirements.py             # Node requirements checker
│   ├── installer.py                # Guided Wings install over SSH
│   ├── updater.py                  # Wings updates + rollback
│   ├── dashboard.py                # Fleet status dashboard
│   ├── health.py                   # Node health checks & diagnostics
│   ├── capacity.py                 # Capacity planning & forecasts
│   ├── placement.py                # Load balancing & placement suggestions
│   ├── migration.py                # Server migration helper between nodes
│   ├── maintenance.py              # Node maintenance mode (drain)
│   ├── security.py                 # Node security baseline (SSH, firewall, Docker)
│   ├── tags.py                     # Node tags/groups
│   └── recovery.py                 # Automatic recovery suggestions
├── network/                        # NEW — Module B: Network & DDoS
│   ├── audit.py                    # Network baseline audit
│   ├── firewall.py                 # Firewall manager (nftables/iptables/ufw)
│   ├── ratelimit.py                # Rate limiting & connection limits
│   ├── fail2ban.py                 # Fail2ban/CrowdSec integration
│   ├── proxy.py                    # Minecraft proxy layer (Velocity/TCPShield)
│   ├── cloudflare.py               # Cloudflare integration (HTTP/DNS/WAF)
│   ├── detection.py                # Attack detection from real metrics
│   ├── playbooks.py                # Incident playbooks
│   └── provider.py                 # Provider-specific notes
├── observability/                  # NEW — Module C: Observability
│   ├── metrics.py                  # Metrics collection (Prometheus-compatible)
│   ├── logs.py                     # Centralized logs with redaction
│   ├── dashboards.py               # Dashboards (EN/ES where tool allows)
│   ├── alerting.py                 # Alerting rules, grouping, cooldowns
│   ├── status_page.py              # Public status page (real data only)
│   ├── synthetic.py                # Synthetic HTTP/TCP checks
│   ├── slo.py                      # SLO & uptime reports
│   └── cost.py                     # Cost of observability & lightweight profile
├── minecraft_tools/                # NEW — Module D: Minecraft Client Tools
│   ├── software.py                 # Software & version manager
│   ├── plugins.py                  # Plugin & mod installer
│   ├── modpacks.py                 # Modpack support
│   ├── worlds.py                   # World manager
│   ├── config.py                   # Config assistant
│   ├── tuning.py                   # Performance tuning
│   ├── crash.py                    # Crash & log analyzer
│   ├── scheduled.py                # Scheduled tasks
│   ├── players.py                  # Whitelist/ops/ban helpers
│   ├── beginner_panel.py           # Simplified Beginner panel
│   ├── domain.py                   # Domain & subdomain helper (SRV)
│   └── abuse.py                    # Anti-abuse reports for staff
├── ai_assistant/                   # NEW — Module E: AI Support
│   ├── providers.py                # Provider choice (Ollama/cloud/mix)
│   ├── tickets.py                  # Support ticket assistant (drafts, human approves)
│   ├── diagnostics.py              # Diagnostic assistant (suggests, never executes)
│   ├── copilot.py                  # Admin copilot in TUI
│   ├── incidents.py                # Incident summaries & post-mortems
│   ├── kb.py                       # Knowledge base builder
│   ├── triage.py                   # Triage & prioritization
│   ├── privacy.py                  # Privacy & safety (redaction, consent)
│   ├── guardrails.py               # Guardrails (prompt injection, rate limits)
│   └── quality.py                  # Quality measurement (acceptance rate, edit distance)
├── listing_platform/               # NEW — Module F: Minecraft Server Listing
│   ├── servers.py                  # Server pages, categories, tags
│   ├── votes.py                    # Votes system (Votifier/NuVotifier)
│   ├── paymenter_bridge.py         # Paymenter integration (featured placements)
│   ├── hosting_synergy.py          # One-click "list my server", verified badge
│   ├── owner_dashboard.py          # Owner dashboard
│   ├── api.py                      # Public API with rate limits
│   ├── moderation.py               # Moderation & anti-abuse
│   ├── seo.py                      # SEO & performance
│   ├── legal.py                    & Legal & policies
│   └── i18n.py                     # Multilingual (EN/ES from day one)
├── mail/                           # NEW — Module G: Integrated Mail (BillionMail)
│   ├── billionmail_bridge.py       # Connect Paymenter to BillionMail
│   ├── deliverability.py           # SPF/DKIM/DMARC, PTR, MTA-STS
│   ├── templates.py                # Branded localized templates
│   ├── newsletters.py              # Newsletter & announcements
│   ├── monitoring.py               # Mail monitoring
│   ├── security.py                 # Mail security & compliance
│   └── operations.py               # Mail server ops, backups, DR
├── resilience/                     # NEW — Module H: HA & DR
│   ├── inventory.py                # Critical components inventory, RPO/RTO
│   ├── replication.py              # DB replication & failover
│   ├── standby.py                  # Panel & Paymenter standby
│   ├── wings_recovery.py           # Wings node recovery
│   ├── backups.py                  # Backup architecture (3-2-1)
│   ├── drills.py                   # DR drills (staging only)
│   ├── runbooks.py                 # Auto-generated bilingual runbooks
│   ├── detection.py                # Failure detection & decision support
│   ├── provider_independence.py    # Provider & DNS independence
│   └── cost_estimator.py           # Cost estimator per HA level
├── feature_gate/                   # NEW — Feature Selection Gate
│   ├── manifest.py                 # Versioned human-readable manifest
│   ├── dependency_resolver.py      # Dependency checks
│   ├── prompts.py                  # Beginner/Advanced prompts (EN/ES)
│   └── runtime_gate.py             # Runtime gate (disabled modules load nothing)
├── engine/rust-core/               # Gen 2 — untouched (scanner, hardware, concurrent, bindings)
├── performance/                    # Gen 2 — untouched (optimizer, cache, concurrency, benchmarks)
├── paymenter/                      # Gen 3 — untouched (installer, store, gateways, etc.)
├── eggs/                           # Gen 1/2 — untouched (Egg Manager)
├── themes/                         # Gen 1/2 — untouched (Theme Studio)
├── layout/                         # Gen 1/2 — untouched (Layout Manager)
├── interface/                      # Gen 1/2 — untouched (Beginner/Advanced modes, TUI)
├── localization/                   # Gen 1/2 — untouched (EN/ES, extended for Gen 4)
├── security/                       # Gen 1/2 — untouched (secret registry, vault, SSH keys)
├── backups/                        # Gen 1/2 — untouched (backup manager)
├── core/                           # Gen 1/2 — untouched (scanner, installer engine, etc.)
├── tests/                          # Gen 1/2/3 + Gen 4 tests
├── GENERATION2_BLUEPRINT.md        # Gen 2 (updated)
├── GENERATION3_PAYMENTER_BLUEPRINT.md # Gen 3 (updated)
├── GENERATION4_BLUEPRINT.md        # NEW — this document
└── MEMORY.md                       # updated with Gen 4 status
```

### 3.2 Design Principles (all master prompt rules applied)

- **Rule 2.1:** Every feature classified (officially supported / community-supported / experimental / requires custom development); shown in UI and docs.
- **Rule 2.2:** No invented endpoints, config keys, CLI commands, or compatibility claims. All facts sourced from official docs.
- **Rule 2.3:** No fake functionality. Nothing claimed until built and tested.
- **Rule 2.4:** Back up before modification; preview changes; explicit approval; rollback where possible.
- **Rule 2.5:** External code (mods, plugins, proxies, AI outputs) = untrusted input; inspect before use; never auto-execute.
- **Rule 2.6:** No secrets/tokens/customer/payment data in logs, reports, prompts to AI, or TUI.
- **Rule 2.7:** All user-facing text through centralized i18n (EN/ES).
- **Rule 2.8:** Every feature in Beginner (guided, safe defaults) and Advanced (full control, detailed logs).
- **Rule 2.9:** Measure, don't assume. Performance/protection claims need benchmarks.
- **Rule 2.10:** Gen 1, 2, 3 fully intact.
- **Rule 3.1–3.10:** Feature classification, no invention, backups/preview/approval/rollback, untrusted input, no secrets, i18n, measure, TOS/license respect, Gen 1–3 intact.

---

## 4. Module A — Node & Wings Fleet Manager

### 4.1 Requirements Checker
Validates: CPU, RAM, disk type/space, kernel features, virtualization type (Docker compatibility), cgroups, swap, network, open ports, time sync, DNS, SSL. Output: pass/warning/fail with explanations. Read-only.

**Classification:** Requires custom development (orchestrates existing Gen 2 scanner + new checks).

### 4.2 Guided Wings Installation
SSH with verified host keys (Paramiko, known_hosts). Installs Docker, Wings binary, systemd service, certificates. Links node to Panel. Handles Panel v1 vs v2 differences (API routes, nest routes removed in v2). Beginner wizard + Advanced manual mode.

**Classification:** Requires custom development (Wings install is documented by Pterodactyl; the Deployer orchestration is custom).

**Version rule:** Wings v1.13.6 (latest as of research) is the baseline. Version checks via GitHub Releases API.

### 4.3 Wings Updates & Rollback
Version detection from GitHub Releases, changelog review, config backup, staged rollout (one node first), health check, rollback proposal on failure.

### 4.4 Fleet Dashboard
All nodes: status, version, load, disk, memory, server count, allocations used, last heartbeat. Read-only view.

### 4.5 Node Health Checks & Diagnostics
Docker health, disk/inode usage, Wings logs, Panel connectivity, time drift, certificate expiry, common Wings errors in plain language.

### 4.6 Capacity Planning
Real usage trends, forecasts of node fullness, recommendations to add nodes. Feeds Paymenter capacity guard (Gen 3 §7.6) so products stop selling on full nodes.

### 4.7 Load Balancing & Placement Suggestions
Where to place new servers based on measured load, location, resources, tags. Suggestions only; user approves.

### 4.8 Server Migration Helper
Investigates Pterodactyl native support; documents limitations; implements only verified procedures with backups and dry runs.

### 4.9 Node Maintenance Mode
Drain node, notify customers, schedule maintenance, bring back.

### 4.10 Node Security Baseline
SSH hardening, firewall, unattended security updates, Docker daemon settings, least privilege.

### 4.11 Node Tags/Groups
By game, region, tier; mapped to products and Eggs.

### 4.12 Automatic Recovery Suggestions
Reboot steps, restart Wings, alert. Never destructive without approval.

**Honest limitations:** Wings native server migration between nodes is limited; Pterodactyl does not provide a one-click live migration. The Deployer documents this and offers backup/restore procedures only.

---

## 5. Module B — Network & DDoS Protection

### 5.1 Network Baseline Audit
Interfaces, public IPs, allocations, open ports, listening services, exposed databases, unnecessary services. Report with risks.

**Classification:** Requires custom development (reuses Gen 2 scanner network data).

### 5.2 Firewall Manager
nftables/iptables/ufw (detects what each node uses). Per-node rules, per-game port ranges, allow/deny lists, Wings required ports (8080 API, 2022 SFTP, game allocations). **Preview and rollback with safety timer** to avoid SSH lockout.

**Classification:** Requires custom development (firewall management is OS-native; Deployer orchestration is custom).

**Safety rule:** Anti-lockout timer — if the operator does not confirm within N seconds, rules are rolled back automatically.

### 5.3 Rate Limiting & Connection Limits
SYN/connection rate limits, per-IP limits, sysctl hardening with measured effects and approval per change.

### 5.4 Fail2ban/CrowdSec Integration
Investigated options, licenses, privacy. Configures only the selected one.

**Classification:** Community-supported (Fail2ban/CrowdSec are third-party; Deployer integrates them).

### 5.5 Minecraft Proxy Layer
Researched Velocity, BungeeCord/Waterfall forks, TCPShield. Guide safe setup: real IP forwarding (PROXY protocol), backend firewalling (only proxy reaches servers), verification tests.

**Classification:** Community-supported (TCPShield/Velocity are third-party; Deployer guides setup, does not host them).

**Honest limitation:** Standard Cloudflare proxying does NOT cover Minecraft game traffic (UDP) unless Cloudflare Spectrum is used. The Deployer states this clearly.

### 5.6 Cloudflare Integration
DNS, HTTP for Panel/Paymenter, WAF rules, Turnstile. States clearly that standard proxy does not cover Minecraft game traffic unless Spectrum.

**Classification:** Officially supported (Cloudflare API is public); integration is custom development.

### 5.7 Attack Detection
Traffic anomaly detection from real metrics (packets/s, bandwidth, connections). Alerts to Discord/email. pcap samples with size limits and retention rules.

**Classification:** Requires custom development (pcap capture and analysis is custom).

### 5.8 Incident Playbooks
Step-by-step for attacks: notify, rate-limit, null-route request to upstream provider, customer communication template. Each action needs approval.

### 5.9 Provider-Specific Notes
What to ask the hosting/VPS provider about DDoS mitigation; no assumed capabilities.

**Classification:** Informational (not legal/technical advice about provider capabilities).

### 5.10 Reverse DNS, IP Reputation, Allocation Management, IPv6
Helpers and guidance.

### 5.11 Tests
Validate rules in lab/staging node first. Safe test proving firewall did not break Wings/Panel/game connectivity.

**Classification:** Requires custom development (lab testing infrastructure is custom).

---

## 6. Module C — Observability

### 6.1 Options Evaluation
Compared Prometheus + Grafana + Loki vs. lightweight Rust-based collector. Recommended: **Prometheus + Grafana + Loki** (industry standard, rich ecosystem, Grafana dashboards, Alertmanager). Rust-based collector considered but rejected as primary (higher maintenance, smaller ecosystem); Rust used only for high-volume status pinging (Module F §10.11) where measured benefit exists.

**Classification:** Requires custom development (Prometheus/Grafana/Loki are third-party; Deployer integration is custom).

### 6.2 Metrics
Per node (CPU, RAM, disk, I/O, network, load), per Wings, per game server (where Wings/Panel expose data — do not assume endpoints), Paymenter (queue, failed jobs, response times), databases, Redis, web servers.

### 6.3 Centralized Logs
Collect, search, retain logs from nodes, Panel, Paymenter, Wings, Deployer. Secret/PII redaction, retention limits, disk-usage control.

**Classification:** Requires custom development (Loki integration is custom; redaction rules are custom).

### 6.4 Dashboards
Ready-made dashboards for fleet, node detail, Minecraft servers, billing/queue health, network. EN/ES where the tool allows (Grafana supports locale).

### 6.5 Alerting
Configurable rules, severity levels, grouping, cooldowns, maintenance silencing, channels (Discord, email, webhook). Small recommended set to avoid alert fatigue.

### 6.6 Public Status Page
Real data only, per service/node, incidents, scheduled maintenance, history, uptime percentages from actual checks. Never fake or hide incidents.

### 6.7 Synthetic Checks
External HTTP/TCP checks for Panel, Paymenter, store, mail, game ports. Ideally from more than one location.

### 6.8 SLO & Uptime Reports
Monthly uptime reports and incident summaries for owner and optionally customers.

### 6.9 Cost of Observability
Show CPU/RAM/disk the monitoring stack uses; lightweight profile for small servers.

### 6.10 Retention & Backup
Metrics config retention; dashboards as code (versioned), exportable.

### 6.11 Security
Authenticate dashboards, restrict exporters to private networks or TLS with auth. Never expose metrics publicly by default.

---

## 7. Module D — Minecraft Client Tools

### 7.1 Software & Version Manager
Paper, Purpur, Folia, Spigot, Fabric, Forge, NeoForge, Quilt, Velocity, BungeeCord forks, Bedrock. Install/switch with backup first, Java version matching, compatibility warnings. Official download APIs; verify checksums when available.

**Classification:** Requires custom development (official download APIs exist; Deployer orchestration is custom).

**Honest limitation:** Not all software publishes checksums; where unavailable, the Deployer states this honestly.

### 7.2 Plugin & Mod Installer
Researched Modrinth, Hangar, SpigotMC, CurseForge APIs and terms. Search, install, update, remove with dependency resolution, version/loader compatibility checks, license respect. Never auto-install from untrusted sources; scan and show changes.

**Classification:** Community-supported (marketplace APIs are third-party; Deployer integration is custom).

**Security rule:** Rule 2.5 — inspect before installing; never auto-execute.

### 7.3 Modpack Support
Import modpacks where terms allow; server-side packs; memory recommendations; warnings for client-only mods.

### 7.4 World Manager
Backups/restores of worlds, download/upload, reset, seed display, size warnings, pre-generation guidance, scheduling.

### 7.5 Config Assistant
Guided editing of server.properties, bukkit/spigot/paper configs with EN/ES explanations, validation, safe presets (survival, creative, minigames, low-resource). Show what each change does; user approves.

### 7.6 Performance Tuning
Java flags and memory suggestions based on Gen 2 Egg Performance Optimizer. Distinguish official guidance, community recommendations, estimates. spark/timings profiling guidance. view-distance and entity limit suggestions. Do not apply blindly.

### 7.7 Crash & Log Analyzer
Parse crash reports and logs. Explain common causes (OOM, plugin conflicts, wrong Java, port in use, corrupted world) in plain language. Propose fixes customer approves. Redact IPs and tokens.

### 7.8 Scheduled Tasks
Restarts with in-game warnings, backups, command schedules, templates.

### 7.9 Whitelist, Ops, Ban Helpers
Player management where safely possible (Panel API permitting).

### 7.10 Simplified Beginner Panel
One screen: Start/Stop, status, connect address, players online, backups, "install a plugin" flow. Advanced view for full control.

### 7.11 Domain & Subdomain Helper
Custom domain or free subdomain with SRV records (NexusNodes DNS) for Minecraft, with verification.

### 7.12 Anti-Abuse for Customers' Servers
Detect crypto-mining patterns and known malicious plugin signatures as **reports for staff review**; never auto-delete customer data.

### 7.13 Presentation Options
Panel extension, Paymenter client area links, or separate lightweight web app. Present options; ask user which to build.

---

## 8. Module E — AI Support & Admin Assistant

### 8.1 Provider Choice
Ask user: local model (Ollama), cloud API, or mix. Provider-agnostic design. Show cost, privacy, quality tradeoffs. Never choose for user.

**Classification:** Experimental (LLM integration quality varies; provider choice is user's).

### 8.2 Support Ticket Assistant
Draft replies EN/ES for Paymenter tickets using KB, service status, verified data. Humans approve every message by default. Optional auto-reply mode explicitly enabled per category, low-risk topics only, labeled AI-assisted, easy to disable.

### 8.3 Diagnostic Assistant
Combine logs, crash analyzer, node health, Egg info. Propose diagnosis and fix steps. **Never runs commands on its own.** Suggests; staff/customer approves.

### 8.4 Admin Copilot in TUI
Natural-language questions about fleet, billing audit, performance, incidents. Answers only from real collected data; says "I don't know" otherwise.

### 8.5 Incident Summaries & Post-Mortems
Drafted from real alerts, logs, timelines. Reviewed by owner before publishing.

### 8.6 Knowledge Base Builder
Generate FAQ articles from resolved tickets. Human review required.

### 8.7 Triage
Categorize/prioritize tickets. Detect urgent (service down, payment, abuse). Route to right department.

### 8.8 Privacy & Safety
Redact secrets, IPs, personal data before sending to cloud model. Per-field allow-lists. Clear consent and data-processing notes EN/ES. No customer data used for training by Deployer. Logs of what was sent.

### 8.9 Guardrails
Prompt-injection defenses (ticket content and logs are untrusted input). No tool access beyond read-only by default. Rate and cost limits. Kill switch. Audit log of every AI suggestion and whether accepted.

### 8.10 Quality Measurement
Track acceptance rate, edit distance, errors. Allow turning off poorly performing categories. Never claim unmeasured accuracy.

### 8.11 Language Handling
Detect customer language; reply in it. EN/ES first-class.

---

## 9. Module F — Minecraft Server Listing Platform

### 9.1 Core Features
Server pages, categories/tags, search/filters, rankings, votes, reviews, banners/icons, status pings (Java/Bedrock), player counts, uptime history, version support, country/language.

### 9.2 Votes System
Secure vote API (Votifier/NuVotifier protocols — verified specs). Anti-cheat (IP/account limits, captcha, cooldowns). Vote rewards delivery. Vote history.

**Classification:** Community-supported (Votifier/NuVotifier are third-party protocols; Deployer integration is custom).

### 9.3 Paymenter Integration
Paid featured placements, sponsored slots, premium listings, boosts. Automatic activation/expiry after payment. Invoices/renewals. Refunds handling. Reuses Paymenter products and webhooks (Gen 3).

### 9.4 Hosting Synergy
One-click "list my server" for NexusNodes customers. Verified-hosted badge. Automatic status/player data from Panel/Wings where possible.

### 9.5 Owner Dashboard
Edit listing, view statistics (views, clicks, votes, conversions), manage banners, API keys, webhooks.

### 9.6 Public API
Rate limits, documentation, keys. Widgets and embeddable banners.

### 9.7 Moderation & Anti-Abuse
Report system, fake-player detection heuristics, spam/review fraud detection, staff queue, appeal flow. Clear rules EN/ES.

### 9.8 SEO & Performance
SSR or caching strategy, sitemap, structured data, image optimization, CDN guidance, performance benchmarks.

### 9.9 Legal & Policies
Terms, content rules, privacy notice templates (informational only, not legal advice).

### 9.10 Multilingual
EN/ES from day one; room for more.

### 9.11 Tech Stack
Ask user what stack existing platform uses; keep it unless measured reason to change. Rust engine only where measured benefit (high-volume status pinging).

**Honest limitation:** The existing listing platform codebase must be inspected before integration; the Deployer does not assume its structure.

---

## 10. Module G — Integrated Mail with BillionMail

### 10.1 Connect Paymenter to Mail Server
SMTP configuration, test sending, queue-safe delivery, separate sender addresses for billing/support/notifications.

### 10.2 Deliverability Automation
SPF, DKIM, DMARC, PTR/rDNS, MTA-STS, TLS-RPT guidance with DNS record generation and verification. Blacklist checks. Warm-up plan for new IPs. **Honest guidance** about self-hosted mail limits and when a relay is wiser. Ask user which route.

**Classification:** Requires custom development (BillionMail API is documented; Deployer integration is custom).

### 10.3 Template System
Branded, localized (EN/ES) transactional emails: invoices, reminders, provisioning, tickets, status incidents. Preview and test sends.

### 10.4 Newsletter & Announcements
Lists, consent tracking, unsubscribe handling, bounce/complaint processing. Separation transactional vs marketing.

### 10.5 Monitoring
Delivery rate, bounces, queue size, spam-folder tests, reputation. Alerts through observability module if enabled.

### 10.6 Security & Compliance
Secure credentials, TLS, rate limits, abuse prevention. GDPR-style consent/retention guidance (informational only).

### 10.7 Mail Server Operations
Backups, updates, disk/queue health. DR integration with Module H.

**Honest limitation:** Self-hosted mail deliverability is not guaranteed; the Deployer documents when a relay service is wiser.

---

## 11. Module H — High Availability & Disaster Recovery

### 11.1 Critical Components Inventory
Panel, Paymenter, databases, Redis, Wings nodes, mail, DNS, listing platform, monitoring. Define RPO/RTO with user.

### 11.2 Database Replication & Failover
MariaDB/MySQL replication where supported. Replica health checks, lag monitoring, tested promotion. **Warn about split-brain risks** (Galera requires 3+ nodes; even-numbered clusters can split-brain).

### 11.3 Panel & Paymenter Standby
Second server with synced code/config. Shared or replicated storage. Health checks. DNS failover or floating IP where provider supports (verify). Tested switchover and failback.

### 11.4 Wings Node Recovery
Backups of node config. Rapid re-provisioning of replacement node. Restore server data from Pterodactyl backups or remote storage. Document what cannot be recovered automatically.

### 11.5 Backup Architecture
3-2-1 strategy. Encrypted off-site copies (S3-compatible or remote server). Immutability options. Integrity checks. Retention policy. Automated restore tests with reports.

### 11.6 DR Drills
Scheduled/on-demand simulations on staging. Measure real recovery time; produce report. **Never run drills on production without explicit approval.**

### 11.7 Runbooks
Auto-generated, bilingual, step-by-step recovery procedures per failure scenario (server loss, DB corruption, ransomware, provider outage, accidental deletion).

### 11.8 Failure Detection & Decision Support
System detects failures and proposes recovery action. Promotion/failover **always requires human approval** unless user explicitly enables automatic failover for a specific component.

### 11.9 Provider & DNS Independence
Multi-provider guidance. Low-TTL DNS planning. Domain/registrar account protection.

### 11.10 Cost Estimator
Per HA level based on user's real servers.

---

## 12. Feature Gate & Manifest

### 12.1 Gate Design
- **Development-time gate:** Before designing/implementing each module, asked user "Do you want this?" (Yes/No/Later/Yes-recommended-subset). Recorded. One module at a time.
- **Runtime gate:** Deployer asks same before enabling on real system. Disabled modules: not installed, not loaded, no resources. Appear in "Available modules" list with explanation.
- **Feature manifest:** Versioned, human-readable. Choices can change anytime (enable/disable/postpone). Dependency checks (e.g., "Module C needs Module A; enable it too?").

### 12.2 Beginner vs Advanced
- **Beginner:** Per-module with plain explanations, benefits, costs, risks, recommended default.
- **Advanced:** Per sub-feature with technical details.

### 12.3 Per-Action Confirmation
Enabling a module does NOT authorize destructive actions. Each destructive action needs its own preview and approval (Rule 2.4/2.5).

### 12.4 Localization
Every question and explanation localized EN/ES.

### 12.3 Manifest Structure (example)
```yaml
version: 1
modules:
  fleet: enabled
  network: enabled
  observability: enabled
  minecraft_tools: enabled
  ai_assistant: enabled
  listing_platform: enabled
  mail: enabled
  resilience: enabled
dependencies:
  observability: [fleet]  # needs fleet metrics
resilience:
  ha_level: standby  # none | warm_standby | active_failover
```

---

## 13. Security (Section 13)

- **13.1 Least privilege:** Scoped API keys, dedicated service users, no shared root.
- **13.2 Encrypted vault:** Rotation reminders, nothing plain text, nothing in logs.
- **13.3 Verified SSH host keys:** Secure channels only, short-lived credentials.
- **13.4 Audit log:** Every Deployer action and AI suggestion; tamper-evident where feasible.
- **13.5 Supply chain:** Verify checksums/signatures of downloaded binaries (Wings, exporters, proxies, plugins). Pin versions. Scan third-party code.
- **13.6 Network exposure review:** After enabling each module, show exactly which ports/services opened/changed.
- **13.7 Destructive operations:** Preview + backup + explicit confirmation + rollback plan.

---

## 14. Multilingual System & Modes (Section 14)

- **14.1:** All menus, questions, wizards, warnings, errors, reports, notifications, dashboard labels (where tool allows), AI prompt templates, help text: EN/ES via centralized i18n. Stable keys, fallback, missing-key detection, pluralization, consistent terminology.
- **14.2:** Technical identifiers, commands, paths, original error output unchanged; explanations localized.
- **14.3:** Beginner: guided, explained, safe defaults. Advanced: full control, detailed logs, manual tuning, diagnostics.
- **14.4:** Switching language/mode never loses configuration. Feature manifest persists across both.

---

## 15. Feasibility & Limitations Report

| Module | Classification | Basis | Honest Limitations |
|--------|---------------|-------|-------------------|
| A Fleet | Custom development | Wings install documented by Pterodactyl | Wings native live migration limited; Pterodactyl v2 route changes (nests removed) handled |
| B Network | Custom development | nftables/iptables/ufw are OS-native | DDoS cannot be stopped by Deployer alone; depends on upstream provider |
| C Observability | Custom development | Prometheus/Grafana/Loki public | Monitoring stack consumes resources; lightweight profile for small servers |
| D Minecraft Tools | Custom development | Modrinth/Hangar/Spigot APIs public | Not all software publishes checksums; plugins/mods untrusted (inspect first) |
| E AI Assistant | Experimental | Ollama API public; cloud APIs vary | Provider choice is user's; privacy/reduction required; accuracy unmeasured until tested |
| F Listing Platform | Custom development | Votifier/NuVotifier specs public | Existing listing platform codebase must be inspected; no assumptions about its stack |
| G Mail | Custom development | BillionMail API documented | Self-hosted mail deliverability not guaranteed; relay may be wiser |
| H HA/DR | Custom development | MariaDB Galera documented | Split-brain risk in even-numbered Galera clusters; HA adds cost/complexity |

**Cross-cutting limitations:**
- All Gen 4 modules are opt-in; disabled modules use zero resources.
- Windows/macOS controllers: local dev only; production targets Linux via SSH.
- Docker Desktop on Win/macOS: dev/dry-run only, not production equivalent.
- No functionality claimed until built and tested.

---

## 16. Sources Consulted (official, accessed 2026-12-20)

- Pterodactyl Wings docs: https://docs.pterodactyl.io/v2/wings/installing, v1 docs
- Wings releases: https://github.com/pterodactyl/wings/releases (v1.13.6 latest)
- Docker networking/firewall: https://docs.docker.com/engine/network/firewall-nftables
- Cloudflare Spectrum (UDP DDoS): https://blog.cloudflare.com/spectrum-for-udp-ddos-protection
- TCPShield docs: https://docs.tcpshield.com
- Prometheus/Grafana/Loki: https://grafana.com/docs/, https://prometheus.io/
- PaperMC/Purpur/Folia APIs: https://papermc.io/downloads, https://api.purpurmc.org
- Modrinth API: https://api.modrinth.com/v2
- Ollama API: https://docs.ollama.com/api
- Votifier/NuVotifier: https://github.com/NuVotifier/NuVotifier/wiki
- BillionMail: https://billionmail.com/start/api_usage_guide.html, https://github.com/Billionmail/BillionMail
- MariaDB Galera: https://mariadb.com/docs/galera-cluster

---

## 17. Roadmap with Dependencies & Estimated Complexity

| Phase | Focus | Depends On | Est. Complexity | Risk |
|-------|-------|------------|-----------------|------|
| 4a | Feature gate & manifest | Gen 1–3 intact | LOW | LOW |
| 4b | Module A: Fleet manager | Gen 2 scanner + Rust bridge | MEDIUM | MEDIUM (remote SSH installs) |
| 4c | Module B: Network/DDoS | Module A (node data) | HIGH | HIGH (firewall lockout risk) |
| 4d | Module C: Observability | Module A (node metrics) | MEDIUM | MEDIUM (resource cost) |
| 4e | Module D: Minecraft tools | Module A (node/Wings data) | HIGH | HIGH (third-party mods/plugins) |
| 4f | Module E: AI assistant | Gen 3 security + i18n | HIGH | HIGH (privacy, accuracy) |
| 4g | Module F: Listing platform | Module G (mail) + Gen 3 Paymenter | HIGH | MEDIUM (votes abuse) |
| 4h | Module G: Mail | Gen 3 Paymenter | MEDIUM | MEDIUM (deliverability) |
| 4i | Module H: HA/DR | All prior + Gen 3 backups | HIGH | HIGH (split-brain, failback) |
| 4j | Beginner/Advanced + i18n | Gen 2 interface/localization | LOW | LOW |
| 4k | Final QA, security review, cross-platform, docs | All prior | HIGH | HIGH (regression risk) |

**Estimated total:** ~14–18 weeks (parallelizable where independent). Skip any phase whose module was declined (none — all accepted).

---

## 18. Next Step (upon approval)

This blueprint is ready for review. Once approved, implementation begins with **Phase 4a** (Feature gate & manifest), then **Phase 4b** (Module A: Fleet manager), reusing Gen 1–3 modules without modification. **No code has been written or modified for Generation 4 yet.**

---

**Document status:** Blueprint only — ready for approval before any implementation.