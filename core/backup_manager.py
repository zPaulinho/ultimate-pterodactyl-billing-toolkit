"""Backup creation, SHA256 verification, rotation, and rollback restoration."""

from __future__ import annotations

import hashlib
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from core.exceptions import BackupError


class BackupManifest(BaseModel):
    """Metadata describing a verified backup archive."""

    backup_id: str
    created_at: str
    label: str
    archive_path: str
    sha256: str
    included_paths: list[str] = Field(default_factory=list)


def compute_sha256(file_path: Path) -> str:
    """Compute SHA256 hex digest for a file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class BackupManager:
    """Manages local snapshot archives with integrity checks and rotation."""

    def __init__(self, backup_root: Path) -> None:
        self.backup_root = backup_root
        self.backup_root.mkdir(parents=True, exist_ok=True)

    def create_backup(self, label: str, paths: list[Path]) -> BackupManifest:
        """Archive existing files/directories into a verified tar.gz snapshot."""
        existing = [p for p in paths if p.exists()]
        if not existing:
            raise BackupError(
                f"Cannot create backup '{label}': none of the specified paths exist.",
                remediation="Verify source paths before invoking backup.",
            )

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_label = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label)
        backup_id = f"{timestamp}_{safe_label}"
        archive_path = self.backup_root / f"{backup_id}.tar.gz"
        manifest_path = self.backup_root / f"{backup_id}.manifest.json"

        with tarfile.open(archive_path, "w:gz") as tar:
            for item in existing:
                tar.add(item, arcname=item.name)

        sha256 = compute_sha256(archive_path)
        manifest = BackupManifest(
            backup_id=backup_id,
            created_at=datetime.now(timezone.utc).isoformat(),
            label=label,
            archive_path=str(archive_path),
            sha256=sha256,
            included_paths=[str(p) for p in existing],
        )
        manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        return manifest

    def verify_backup(self, manifest: BackupManifest) -> bool:
        """Validate archive existence, SHA256 digest, and tar readability."""
        archive_path = Path(manifest.archive_path)
        if not archive_path.exists():
            raise BackupError(f"Backup archive missing: {archive_path}")
        if compute_sha256(archive_path) != manifest.sha256:
            raise BackupError(f"Backup checksum mismatch for {archive_path}")
        try:
            with tarfile.open(archive_path, "r:gz") as tar:
                tar.getmembers()
        except tarfile.TarError as exc:
            raise BackupError(f"Corrupted tar archive {archive_path}: {exc}") from exc
        return True

    def restore_backup(self, manifest: BackupManifest, destination: Path) -> None:
        """Verify and safely extract a backup archive (preventing path traversal)."""
        self.verify_backup(manifest)
        destination.mkdir(parents=True, exist_ok=True)
        resolved_dest = destination.resolve()
        with tarfile.open(manifest.archive_path, "r:gz") as tar:
            for member in tar.getmembers():
                target_member = (resolved_dest / member.name).resolve()
                if not str(target_member).startswith(str(resolved_dest)):
                    raise BackupError(f"Unsafe path in backup archive: {member.name}")
            tar.extractall(path=resolved_dest, filter="data")

    def list_backups(self) -> list[BackupManifest]:
        """List stored backups newest first."""
        manifests: list[BackupManifest] = []
        for path in sorted(self.backup_root.glob("*.manifest.json"), reverse=True):
            data = json.loads(path.read_text(encoding="utf-8"))
            manifests.append(BackupManifest.model_validate(data))
        return manifests

    def rotate_backups(self, *, keep_last: int) -> int:
        """Delete oldest backups beyond `keep_last` and return number removed."""
        if keep_last < 0:
            raise BackupError("keep_last must be non-negative.")
        manifests = self.list_backups()
        removed = 0
        for obsolete in manifests[keep_last:]:
            Path(obsolete.archive_path).unlink(missing_ok=True)
            manifest_file = self.backup_root / f"{obsolete.backup_id}.manifest.json"
            manifest_file.unlink(missing_ok=True)
            removed += 1
        return removed
