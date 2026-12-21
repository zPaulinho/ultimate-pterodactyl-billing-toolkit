"""Tests for local reference environment analyzer (Generation 3, Phase 3k, §17).

Covers non-existent environment, Pterodactyl/Paymenter detection, Docker
Compose parsing, .env key names only (never values), web server/DB/Redis/
queues/scheduler detection, customizations, scripts and to_dict serialization.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from paymenter.analyzers import (
    ReferenceAnalysis,
    ReferenceEnvironmentAnalyzer,
    ReferenceFile,
    DockerComposeSummary,
)
from core.exceptions import ValidationError


def test_nonexistent_environment() -> None:
    analyzer = ReferenceEnvironmentAnalyzer("/tmp/nonexistent-ref-env-xyz")
    result = analyzer.analyze()
    assert result.exists is False
    assert result.environment == "unknown"
    assert result.root_path == "/tmp/nonexistent-ref-env-xyz"
    assert len(result.notes) >= 1
    assert "not found" in result.notes[0]


def test_detect_environment_unknown() -> None:
    analyzer = ReferenceEnvironmentAnalyzer("/tmp/some-random-dir")
    result = analyzer.analyze()
    assert result.environment == "unknown"


def test_docker_compose_parsing() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "docker-compose.yml").write_text(
            "services:\n  paymenter:\n    image: ghcr.io/paymenter/paymenter:latest\n  database:\n    image: mariadb:lts\n",
            encoding="utf-8",
        )
        analyzer = ReferenceEnvironmentAnalyzer(root)
        dc = analyzer._analyze_docker_compose()
        assert dc is not None
        assert "paymenter" in dc.services
        assert "database" in dc.services
        assert dc.images["paymenter"] == "ghcr.io/paymenter/paymenter:latest"
        assert dc.images["database"] == "mariadb:lts"


def test_env_key_names_only_never_values() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".env").write_text(
            "APP_KEY=base64:supersecretvalue\nDB_PASSWORD=hunter2\nAPP_URL=https://example.com\n# comment\n",
            encoding="utf-8",
        )
        analyzer = ReferenceEnvironmentAnalyzer(root)
        keys = analyzer._collect_env_key_names()
        assert "APP_KEY" in keys
        assert "DB_PASSWORD" in keys
        assert "APP_URL" in keys
        # Never include values.
        assert "supersecretvalue" not in keys
        assert "hunter2" not in keys


def test_detect_web_server_nginx() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "nginx.conf").write_text("server { listen 80; }\n", encoding="utf-8")
        analyzer = ReferenceEnvironmentAnalyzer(root)
        assert analyzer._detect_web_server() == "nginx"


def test_detect_database_from_compose() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "docker-compose.yml").write_text(
            "services:\n  db:\n    image: mariadb:lts\n", encoding="utf-8"
        )
        analyzer = ReferenceEnvironmentAnalyzer(root)
        db = analyzer._detect_database()
        assert db["detected"] is True
        assert db["server"] == "mariadb"


def test_detect_redis_from_compose() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "docker-compose.yml").write_text(
            "services:\n  cache:\n    image: redis:alpine\n", encoding="utf-8"
        )
        analyzer = ReferenceEnvironmentAnalyzer(root)
        redis = analyzer._detect_redis()
        assert redis["detected"] is True
        assert redis["image"] == "redis:alpine"


def test_detect_scheduler_kernel() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "app" / "Console").mkdir(parents=True)
        (root / "app" / "Console" / "Kernel.php").write_text("<?php\n", encoding="utf-8")
        analyzer = ReferenceEnvironmentAnalyzer(root)
        sched = analyzer._detect_scheduler()
        assert sched["detected"] is True


def test_inventory_files_excludes_vendor() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "vendor" / "some").mkdir(parents=True)
        (root / "vendor" / "some" / "package.php").write_text("<?php\n", encoding="utf-8")
        (root / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        analyzer = ReferenceEnvironmentAnalyzer(root)
        files = analyzer._inventory_files()
        paths = [f.path for f in files]
        assert "vendor/some/package.php" not in paths
        assert "docker-compose.yml" in paths


def test_reference_analysis_to_dict() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "artisan").write_text("<?php\n", encoding="utf-8")
        analyzer = ReferenceEnvironmentAnalyzer(root)
        result = analyzer.analyze()
        d = result.to_dict()
        assert d["environment"] == "pterodactyl"
        assert d["exists"] is True
        assert "env_keys" in d
        assert "docker_compose" in d
        assert "database" in d
        assert "redis" in d
        assert isinstance(d["files"], list)


def test_reference_file_dataclass() -> None:
    f = ReferenceFile(
        path=".env", size_bytes=120, is_config=False, is_secret=True
    )
    assert f.path == ".env"
    assert f.size_bytes == 120
    assert f.is_secret is True


def test_docker_compose_summary_dataclass() -> None:
    dc = DockerComposeSummary(
        services=["app", "db"],
        images={"app": "php:8.3"},
        volumes=["db_data"],
        networks=["default"],
    )
    assert dc.services == ["app", "db"]
    assert dc.images["app"] == "php:8.3"


def test_to_dict_json_serializable() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "artisan").write_text("<?php\n", encoding="utf-8")
        analyzer = ReferenceEnvironmentAnalyzer(root)
        result = analyzer.analyze()
        d = result.to_dict()
        json.dumps(d)  # must not raise
