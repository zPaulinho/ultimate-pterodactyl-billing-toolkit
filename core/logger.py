"""Structured logging and JSONL audit log with automatic secret redaction."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from core.security import GLOBAL_SECRET_REGISTRY, SecretRedactingFilter


class AuditLogger:
    """Appends redacted JSON-lines audit entries for infrastructure operations."""

    def __init__(self, audit_path: Path) -> None:
        self.audit_path = audit_path
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        *,
        action: str,
        target: str,
        outcome: str,
        dry_run: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Write a single redacted audit record."""
        clean_details = _redact_mapping(details or {})
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": GLOBAL_SECRET_REGISTRY.redact(action),
            "target": GLOBAL_SECRET_REGISTRY.redact(target),
            "outcome": outcome,
            "dry_run": dry_run,
            "details": clean_details,
        }
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _redact_mapping(data: dict[str, Any]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, str):
            sanitized[key] = GLOBAL_SECRET_REGISTRY.redact(value)
        elif isinstance(value, dict):
            sanitized[key] = _redact_mapping(value)
        elif isinstance(value, list):
            sanitized[key] = [
                GLOBAL_SECRET_REGISTRY.redact(item) if isinstance(item, str) else item
                for item in value
            ]
        else:
            sanitized[key] = value
    return sanitized


def configure_logging(
    log_dir: Path,
    level: str = "INFO",
    *,
    console_echo: bool = False,
) -> tuple[logging.Logger, AuditLogger]:
    """Configure application logger and structured audit logger."""
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("hosting_deployer")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False

    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    redactor = SecretRedactingFilter()
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_dir / "deployer.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)
    logger.addHandler(file_handler)

    if console_echo:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(redactor)
        logger.addHandler(stream_handler)

    audit = AuditLogger(log_dir / "audit.jsonl")
    return logger, audit
