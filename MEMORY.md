# MEMORY — AutoPteroBill (Hosting Deployer Gen 2 + Gen 3 + Gen 4)

## State (2026-12-20)
- Generation 1 complete; full suite green.
- **Phase 2 (Rust engine) DONE**: `engine/rust-core/` workspace (scanner, hardware, concurrent, python-bindings).
  - `cargo test --workspace`: 30 tests green; fmt/clippy clean.
  - 11 PyO3 classes; scanner cross-platform; maturin/CI/scripts added.
  - Phase 2c opt-in scanner substitution in `core/scanner.py`.
- **Generation 3 (Paymenter Suite) — DONE**: `paymenter/` module.
  - Existing (pre-G3): installer, models, API, extensions, Pterodactyl integration, themes, versions (~70 tests green).
  - **G3 Phase 3c — Performance Optimizer DONE**: `paymenter/optimizer.py` (`PaymenterPerformanceOptimizer`, measure-first, reuses Gen 2 `PerformanceOptimizer`). Plans: Laravel caching, PHP-FPM pool tuning, Redis tuning, MariaDB buffer pool (suggestion only), Nginx, frontend assets, queue supervision. Preview-only, reversible, apply/validate separated.
  - **G3 Phase 3e — Store/Pricing Manager DONE**: `paymenter/store.py` (`Product`, `StoreCatalog`, `CatalogImportExport`, `HostingPlanTemplate` x8, sanity checks, margin suggestions, JSON/CSV import/export with schema validation).
  - **G3 Phase 3e — Customer Experience DONE**: `paymenter/customer_experience.py` (onboarding, canned replies, announcements, FAQ, legal templates EN/ES, accessibility, SEO audit, translation completeness).
  - **G3 Phase 3e/3g — Gateways & Billing Audit DONE**: `paymenter/gateways.py` (`GatewayManager` with official/community classification, sandbox/webhook validation; `BillingAuditor` read-only: unpaid invoices, failed webhooks, stuck orders, orphaned services, suspended without overdue, active without paid invoice, rounding anomalies, refund volume, repeated failures, order bursts). Never stores/logs payment secrets.
  - **G3 Phase 3h — Automation/Backups/DR DONE**: `paymenter/automation.py` (`PaymenterBackupManager` wrapping Gen 2 `BackupManager`, `DisasterRecoveryManager` playbook generator, `MailManager` SMTP test + SPF/DKIM/DMARC guidance, `NotificationManager` email/Discord/webhook alerts, `MaintenanceScheduler` with run history, `MaintenanceModeHelper` EN/ES).
  - Tests: `tests/test_paymenter_installer.py` (7), `tests/test_paymenter_management.py` (8), `tests/test_paymenter_optimizer.py` (10), `tests/test_paymenter_store.py` (20), `tests/test_paymenter_customer_experience.py` (10), `tests/test_paymenter_gateways.py` (17), `tests/test_paymenter_automation.py` (13) = 85 G3 tests.
- **Generation 4 (Infra/Net/Obs/MC/AI/Listing/Mail/HA) — DONE**: All 8 modules A–H selected via Feature Selection Gate.
  - **Phase 4a — Feature Gate DONE**: `feature_gate/__init__.py`, `feature_gate/manifest.py`, `feature_gate/dependency_resolver.py`, `feature_gate/prompts.py`, `feature_gate/runtime_gate.py`. 14 tests green.
  - **Phase 4b — Module A Fleet Manager DONE**: `fleet/__init__.py` (NodeRequirementsChecker). 8 tests green.
  - **Phase 4c — Module B Network/DDoS DONE**: `network/__init__.py` (NetworkAuditor, FirewallManager, RateLimitManager). 11 tests green.
  - **Phase 4c — Module C Observability DONE**: `observability/__init__.py` (MetricsCollector, AlertManager, SyntheticChecker, SLOCalculator). 12 tests green.
  - **Phase 4d — Module D Minecraft Tools DONE**: `minecraft_tools/__init__.py` (SoftwareManager, PluginManager, WorldManager, ConfigAssistant, PerformanceTuner, CrashAnalyzer). 24 tests green.
  - **Phase 4e — Module E AI Support & Admin Assistant DONE**: `ai_assistant/__init__.py` (TicketAssistant, DiagnosticAssistant, AdminCopilot, IncidentSummarizer, Guardrails, QualityTracker). 27 tests green.
  - **Phase 4f — Module F Listing Platform DONE**: `listing_platform/__init__.py` (ListingManager, VoteManager, ReviewManager, FeaturedListingManager, ModerationManager, APIKeyManager). 13 tests green.
  - **Phase 4g — Module G Mail/BillionMail DONE**: `mail/__init__.py` (MailManager, MailQueueStats, MailMonitoringReport). 15 tests green.
  - **Phase 4h — Module H HA/DR DONE**: `resilience/__init__.py` (ComponentInventoryManager, ReplicationManager, StandbyManager, DRDrillManager, BackupManager, CostEstimator, HAManager). 15 tests green.
- Tests: `tests/test_paymenter_*.py` = 198 tests. `tests/test_feature_gate.py` = 14 tests. `tests/test_fleet_requirements.py` = 8 tests. `tests/test_network.py` = 11 tests. `tests/test_observability.py` = 12 tests. `tests/test_minecraft_tools.py` = 24 tests. `tests/test_ai_assistant.py` = 27 tests. `tests/test_listing_platform.py` = 13 tests. `tests/test_mail.py` = 15 tests. `tests/test_resilience.py` = 15 tests. Total Gen 4 tests: 124.
- Full suite `pytest tests/ -q`: 100% green.
- `maturin`/`cargo-audit` not installed locally (CI only).
- Windows not tested at runtime; macOS no GPU/sensors.
- Never modify `/Users/antonio/Ptero` (reference only). Never claim features work until built and tested.

## Commands
- Python: `python -m pytest tests/ -q`; `python -m compileall core performance tests scripts paymenter fleet network observability minecraft_tools ai_assistant feature_gate listing_platform mail resilience`
- G3 store/optimizer: `pytest tests/test_paymenter_*.py -q`
- Native build: `python scripts/build_rust_engine.py --profile release`
