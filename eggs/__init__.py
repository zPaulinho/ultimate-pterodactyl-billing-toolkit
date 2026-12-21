"""Generation 2 Egg Manager public API."""

from __future__ import annotations

from eggs.models import (
    CompatibilityReport,
    CompatibilityStatus,
    EggCategory,
    EggConfig,
    EggFeature,
    EggMetadata,
    EggOptimizationReport,
    EggRepositoryEntry,
    EggScripts,
    EggVariable,
    InstallationScript,
    OptimizationSuggestion,
    StartupConfig,
    VariableRule,
    VariableType,
)
from eggs.repository import (
    ALLOWED_DOWNLOAD_HOSTS,
    EggRepositoryClient,
    EggRepositoryError,
    SyncEggRepositoryClient,
    validate_download_url,
)
from eggs.compatibility import (
    EggCompatibilityAnalyzer,
    EggDiff,
    EggMigrationHelper,
)
from eggs.optimizer import (
    DockerImageOptimizer,
    EggOptimizer,
    ResourceEstimate,
    StartupOptimizer,
)
from eggs.browser import EggBrowser, EggFilter, EggSummary
from eggs.importer import EggImporter, EggValidator, ImportResult, ScriptAnalysis
from eggs.updater import EggSyncScheduler, EggUpdater, SyncResult, UpdateInfo

__all__ = [
    "ALLOWED_DOWNLOAD_HOSTS",
    "CompatibilityReport",
    "CompatibilityStatus",
    "DockerImageOptimizer",
    "EggBrowser",
    "EggCategory",
    "EggCompatibilityAnalyzer",
    "EggConfig",
    "EggDiff",
    "EggFeature",
    "EggFilter",
    "EggImporter",
    "EggMetadata",
    "EggMigrationHelper",
    "EggOptimizationReport",
    "EggOptimizer",
    "EggRepositoryClient",
    "EggRepositoryEntry",
    "EggRepositoryError",
    "EggScripts",
    "EggSummary",
    "EggUpdater",
    "EggValidator",
    "EggVariable",
    "EggSyncScheduler",
    "ImportResult",
    "InstallationScript",
    "OptimizationSuggestion",
    "ResourceEstimate",
    "ScriptAnalysis",
    "StartupConfig",
    "StartupOptimizer",
    "SyncEggRepositoryClient",
    "SyncResult",
    "UpdateInfo",
    "VariableRule",
    "VariableType",
    "validate_download_url",
]
