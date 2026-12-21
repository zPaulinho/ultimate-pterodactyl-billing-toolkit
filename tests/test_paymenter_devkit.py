"""Tests for Paymenter Extension & Automation Dev Kit (Generation 3, Phase 3i, §15).

Covers scaffolding (extensions/themes), manifest validation, dev env helpers,
lint/package helpers and the headless CLI/JSON interface.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

from paymenter.devkit import (
    DevEnvProfile,
    DevKit,
    ExtensionManifest,
    ScaffoldResult,
    ScaffoldType,
)
from core.exceptions import ValidationError


def test_scaffold_extension_creates_files() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        result = dk.scaffold(ScaffoldType.extension, "MyExt", author="Test Author", output_dir=Path(tmp))
        assert isinstance(result, ScaffoldResult)
        assert result.kind == ScaffoldType.extension
        assert result.name == "MyExt"
        assert len(result.files_created) >= 2
        assert (result.path / "MyExt.php").exists()
        assert (result.path / "extension.json").exists()
        assert (result.path / "composer.json").exists()
        assert len(result.next_steps) >= 1


def test_scaffold_extension_rejects_bad_name() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(ValidationError):
            dk.scaffold(ScaffoldType.extension, "Bad Name!", output_dir=Path(tmp))
        with pytest.raises(ValidationError):
            dk.scaffold(ScaffoldType.extension, "123start", output_dir=Path(tmp))


def test_scaffold_theme_creates_files() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        result = dk.scaffold(ScaffoldType.theme, "My Theme", author="Test Author", output_dir=Path(tmp))
        assert result.kind == ScaffoldType.theme
        assert result.name == "my-theme"
        assert (result.path / "theme.php").exists()
        assert (result.path / "vite.config.js").exists()
        assert (result.path / "views").is_dir()
        assert len(result.next_steps) >= 1


def test_scaffold_theme_rejects_bad_name() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(ValidationError):
            dk.scaffold(ScaffoldType.theme, "Bad/Theme!", output_dir=Path(tmp))


def test_extension_manifest_validation() -> None:
    dk = DevKit()
    valid = {
        "name": "MyExt",
        "description": "An extension",
        "version": "1.0.0",
        "author": "Author",
    }
    assert dk.validate_manifest(valid) == []

    invalid = {
        "name": "MyExt",
        # missing description, version, author
    }
    issues = dk.validate_manifest(invalid)
    assert len(issues) >= 1

    bad_version = dict(valid, version="not-a-version")
    issues = dk.validate_manifest(bad_version)
    assert any("version" in i.lower() for i in issues)

    bad_type = dict(valid, type="invalid")
    issues = dk.validate_manifest(bad_type)
    assert any("type" in i.lower() for i in issues)


def test_load_manifest_roundtrip() -> None:
    dk = DevKit()
    manifest = {
        "name": "MyExt",
        "description": "An extension",
        "version": "2.1.0",
        "author": "Author",
        "type": "gateway",
    }
    with tempfile.TemporaryDirectory() as tmp:
        manifest_path = Path(tmp) / "extension.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        loaded = dk.load_manifest(manifest_path)
        assert loaded["name"] == "MyExt"
        assert loaded["version"] == "2.1.0"
        assert loaded["type"] == "gateway"

    # Invalid JSON
    with tempfile.TemporaryDirectory() as tmp:
        bad_path = Path(tmp) / "bad.json"
        bad_path.write_text("{not json", encoding="utf-8")
        with pytest.raises(json.JSONDecodeError):
            dk.load_manifest(bad_path)

    # Missing file
    with pytest.raises(ValidationError):
        dk.load_manifest(Path("/tmp/does-not-exist-manifest.json"))

    # Not an object
    with tempfile.TemporaryDirectory() as tmp:
        arr_path = Path(tmp) / "arr.json"
        arr_path.write_text("[1,2,3]", encoding="utf-8")
        with pytest.raises(ValidationError):
            dk.load_manifest(arr_path)


def test_dev_env_status() -> None:
    dk = DevKit()
    status = dk.dev_env_status()
    assert "profile" in status
    assert status["profile"] in (DevEnvProfile.docker, DevEnvProfile.native)
    assert "docker_available" in status
    assert "node_available" in status
    assert "composer_available" in status


def test_dev_env_up_requires_compose_file() -> None:
    dk = DevKit()
    with pytest.raises(ValidationError):
        dk.dev_env_up()


def test_lint_extension() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        ext_dir = Path(tmp) / "ext"
        ext_dir.mkdir()
        (ext_dir / "extension.json").write_text(
            json.dumps(
                {
                    "name": "Ext",
                    "description": "d",
                    "version": "1.0.0",
                    "author": "a",
                }
            ),
            encoding="utf-8",
        )
        (ext_dir / "good.php").write_text("<?php echo 'hi'; ?>\n", encoding="utf-8")
        result = dk.lint_extension(ext_dir)
        assert result["passed"] is True
        assert result["issues"] == []

    # Extension with PHP syntax error
    with tempfile.TemporaryDirectory() as tmp:
        ext_dir = Path(tmp) / "ext2"
        ext_dir.mkdir()
        (ext_dir / "extension.json").write_text(
            json.dumps(
                {
                    "name": "Ext",
                    "description": "d",
                    "version": "1.0.0",
                    "author": "a",
                }
            ),
            encoding="utf-8",
        )
        (ext_dir / "bad.php").write_text("<?php echo 'hi'\n", encoding="utf-8")
        result = dk.lint_extension(ext_dir)
        assert result["passed"] is False
        assert len(result["issues"]) >= 1


def test_package_extension() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        ext_dir = Path(tmp) / "ext"
        ext_dir.mkdir()
        (ext_dir / "extension.json").write_text("{}", encoding="utf-8")
        (ext_dir / "file.php").write_text("<?php\n", encoding="utf-8")
        zip_path = dk.package_extension(ext_dir)
        assert zip_path.exists()
        assert zip_path.suffix == ".zip"


def test_cli_json_list_commands() -> None:
    dk = DevKit()
    out = dk.cli_json("list-commands")
    assert out["ok"] is True
    assert "commands" in out["data"]
    assert len(out["data"]["commands"]) >= 3


def test_cli_json_scaffold() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        out = dk.cli_json("scaffold", "extension", "CliExt", "Author", str(tmp))
        assert out["ok"] is True
        assert out["data"]["kind"] == "extension"
        assert out["data"]["name"] == "CliExt"
        assert Path(out["data"]["path"]).exists()


def test_cli_json_validate_manifest() -> None:
    dk = DevKit()
    with tempfile.TemporaryDirectory() as tmp:
        mpath = Path(tmp) / "m.json"
        mpath.write_text(
            json.dumps(
                {
                    "name": "Ext",
                    "description": "d",
                    "version": "1.0.0",
                    "author": "a",
                }
            ),
            encoding="utf-8",
        )
        out = dk.cli_json("validate-manifest", str(mpath))
        assert out["ok"] is True
        assert out["data"]["manifest"]["name"] == "Ext"


def test_cli_json_unknown_command() -> None:
    dk = DevKit()
    out = dk.cli_json("nonexistent-command")
    assert out["ok"] is False
    assert out["error"] is not None


def test_cli_json_string() -> None:
    dk = DevKit()
    s = dk.cli_json_string("list-commands")
    data = json.loads(s)
    assert data["ok"] is True


def test_extension_manifest_dataclass() -> None:
    m = ExtensionManifest(
        name="Test",
        description="desc",
        version="1.0.0",
        author="author",
        type="server",
        url="https://example.com",
        extension_id="ext-123",
    )
    d = m.to_dict()
    assert d["name"] == "Test"
    assert d["type"] == "server"
    assert d["extensionId"] == "ext-123"
    assert d["url"] == "https://example.com"


def test_dev_env_profiles() -> None:
    assert DevEnvProfile.docker == "docker"
    assert DevEnvProfile.native == "native"


def test_scaffold_types() -> None:
    assert ScaffoldType.extension == "extension"
    assert ScaffoldType.theme == "theme"


def test_scaffold_result_fields() -> None:
    r = ScaffoldResult(
        kind=ScaffoldType.extension,
        name="X",
        path=Path("/tmp/x"),
        files_created=["a.php"],
        next_steps=["do something"],
    )
    assert r.kind == ScaffoldType.extension
    assert r.name == "X"
    assert r.files_created == ["a.php"]
    assert r.next_steps == ["do something"]
