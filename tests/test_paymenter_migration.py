"""Tests for Paymenter migration & import tools (Generation 3, Phase 3j, §16).

Covers WHMCS import, Paymenter upgrade, CSV import preview/validation,
backup-before-mutation and forbidden-column rejection.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from contextlib import contextmanager  # noqa: E402
import tempfile  # noqa: E402


@contextmanager
def tempfile_dir():  # noqa: E402
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp)


from paymenter.migration import (
    ImportPreview,
    ImportResult,
    ImportStatus,
    MigrationSource,
    PaymenterMigrator,
)
from core.exceptions import ValidationError
from deployment.base import CommandExecutor, CommandResult


class _MigrationExecutor(CommandExecutor):
    """Mock executor for migration tests."""

    def __init__(self, *, artisan_returncode: int = 0, artisan_stdout: str = "") -> None:
        self.commands: list[list[str]] = []
        self.artisan_returncode = artisan_returncode
        self.artisan_stdout = artisan_stdout

    @property
    def is_local(self) -> bool:
        return True

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        return CommandResult(
            command=cmd,
            exit_code=self.artisan_returncode,
            stdout=self.artisan_stdout,
            stderr="",
        )

    def read_file(self, remote_path: str) -> str:
        return ""

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        pass

    def file_exists(self, remote_path: str) -> bool:
        return True

    def target_label(self) -> str:
        return "localhost"


def test_migrator_supported_sources() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    sources = m.supported_sources()
    assert MigrationSource.whmcs in sources
    assert MigrationSource.paymenter in sources
    assert MigrationSource.csv in sources


def test_migrator_summary() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    s = m.summary()
    assert s["install_dir"] == "/var/www/paymenter"
    assert "whmcs" in s["supported_sources"]
    assert "customers" in s["importable_entities"]


def test_whmcs_import_dry_run_creates_backup() -> None:
    exec_ = _MigrationExecutor()
    m = PaymenterMigrator(exec_, install_dir="/tmp/test-migration-install")
    result = m.import_from_whmcs("whmcs_temp", dry_run=True)
    assert result.source == MigrationSource.whmcs
    assert result.status == ImportStatus.completed
    assert result.backup_manifest is not None
    assert result.backup_manifest.label.startswith("pre-whmcs-import")
    # Dry run should not run any artisan command.
    assert exec_.commands == []


def test_whmcs_import_actual_runs_artisan() -> None:
    exec_ = _MigrationExecutor()
    m = PaymenterMigrator(exec_, install_dir="/tmp/test-migration-install")
    result = m.import_from_whmcs("whmcs_temp", dry_run=False)
    assert result.status == ImportStatus.completed
    assert any("app:import-from-whmcs" in " ".join(c) for c in exec_.commands)
    assert result.backup_manifest is not None


def test_whmcs_import_actual_failure() -> None:
    exec_ = _MigrationExecutor(artisan_returncode=1, artisan_stdout="import error")
    m = PaymenterMigrator(exec_, install_dir="/tmp/test-migration-install")
    result = m.import_from_whmcs("whmcs_temp", dry_run=False)
    assert result.status == ImportStatus.failed
    assert len(result.errors) >= 1


def test_whmcs_import_invalid_db_name() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    with pytest.raises(ValidationError):
        m.import_from_whmcs("bad db name!", dry_run=True)


def test_upgrade_paymenter_dry_run() -> None:
    exec_ = _MigrationExecutor()
    m = PaymenterMigrator(exec_, install_dir="/tmp/test-migration-install")
    result = m.upgrade_paymenter(dry_run=True)
    assert result.source == MigrationSource.paymenter
    assert result.status == ImportStatus.completed
    assert exec_.commands == []


def test_upgrade_paymenter_actual() -> None:
    exec_ = _MigrationExecutor()
    m = PaymenterMigrator(exec_, install_dir="/tmp/test-migration-install")
    result = m.upgrade_paymenter(dry_run=False)
    assert result.status == ImportStatus.completed
    assert any("app:upgrade" in " ".join(c) for c in exec_.commands)


def test_upgrade_paymenter_actual_failure() -> None:
    exec_ = _MigrationExecutor(artisan_returncode=1)
    m = PaymenterMigrator(exec_, install_dir="/tmp/test-migration-install")
    result = m.upgrade_paymenter(dry_run=False)
    assert result.status == ImportStatus.failed


def test_upgrade_paymenter_invalid_target_version() -> None:
    from paymenter.version_manager import normalize_paymenter_version

    m = PaymenterMigrator(_MigrationExecutor())
    with pytest.raises(ValidationError):
        m.upgrade_paymenter(dry_run=False, target_version="not-a-version")


def test_csv_preview_valid() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    with tempfile_dir() as tmp:
        csv_file = Path(tmp) / "customers.csv"
        csv_file.write_text(
            "name,email\nJohn,john@example.com\nJane,jane@example.com\n",
            encoding="utf-8",
        )
        preview = m.preview_csv_import(csv_file, "customers")
        assert preview.source == MigrationSource.csv
        assert preview.entity == "customers"
        assert preview.total_rows == 2
        assert preview.would_create == 2
        assert preview.would_skip == 0


def test_csv_preview_duplicate_detection() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    with tempfile_dir() as tmp:
        csv_file = Path(tmp) / "customers.csv"
        csv_file.write_text(
            "name,email\nJohn,john@example.com\nJohn,john@example.com\n",
            encoding="utf-8",
        )
        preview = m.preview_csv_import(csv_file, "customers")
        assert preview.total_rows == 2
        assert preview.would_create == 1
        assert preview.would_skip == 1


def test_csv_preview_missing_columns() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    with tempfile_dir() as tmp:
        csv_file = Path(tmp) / "bad.csv"
        csv_file.write_text("name,email\\nJohn,john@example.com\\n", encoding="utf-8")
        with pytest.raises(ValidationError):
            m.preview_csv_import(csv_file, "products")  # products need price + currency


def test_csv_import_forbidden_columns() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    with tempfile_dir() as tmp:
        csv_file = Path(tmp) / "bad.csv"
        csv_file.write_text("name,password\\nJohn,secret\\n", encoding="utf-8")
        with pytest.raises(ValidationError):
            m.import_csv(csv_file, "customers", dry_run=False)


def test_csv_import_dry_run() -> None:
    m = PaymenterMigrator(_MigrationExecutor())
    with tempfile_dir() as tmp:
        csv_file = Path(tmp) / "customers.csv"
        csv_file.write_text(
            "name,email\nJohn,john@example.com\n", encoding="utf-8"
        )
        result = m.import_csv(csv_file, "customers", dry_run=True)
        assert result.status == ImportStatus.completed
        assert result.created == 1
        # Dry run should not create a backup.
        assert result.backup_manifest is None or result.backup_manifest.archive_path == ""


def test_csv_import_actual_requires_custom_dev() -> None:
    exec_ = _MigrationExecutor()
    m = PaymenterMigrator(exec_, install_dir="/tmp/test-migration-install")
    with tempfile_dir() as tmp:
        csv_file = Path(tmp) / "customers.csv"
        csv_file.write_text(
            "name,email\nJohn,john@example.com\n", encoding="utf-8"
        )
        result = m.import_csv(csv_file, "customers", dry_run=False)
        assert result.status == ImportStatus.completed
        assert result.backup_manifest is not None
        # Should note that custom development is required.
        assert any("custom development" in e.lower() for e in result.errors)


def test_import_status_values() -> None:
    assert ImportStatus.pending == "pending"
    assert ImportStatus.completed == "completed"
    assert ImportStatus.failed == "failed"
    assert ImportStatus.skipped == "skipped"


def test_migration_source_values() -> None:
    assert MigrationSource.whmcs == "whmcs"
    assert MigrationSource.paymenter == "paymenter"
    assert MigrationSource.csv == "csv"
