"""Tests for Generation 4 Feature Selection Gate (Phase 4a).

Covers manifest creation, enable/disable, dependency resolution,
localized prompts, and the runtime gate that prevents disabled modules
from loading.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from feature_gate import FeatureManifest, ModuleState
from feature_gate.manifest import load_manifest, save_manifest, set_module_enabled
from feature_gate.dependency_resolver import check_dependencies, apply_dependencies
from feature_gate.prompts import get_prompt, validate_answer
from feature_gate.runtime_gate import RuntimeGate, ModuleNotEnabledError
from core.exceptions import ValidationError


def test_default_manifest_all_disabled() -> None:
    m = FeatureManifest()
    assert m.enabled_modules() == []
    assert len(m.disabled_modules()) == 8


def test_enable_and_disable_module() -> None:
    m = FeatureManifest()
    m = set_module_enabled(m, "fleet", True)
    assert m.is_enabled("fleet") is True
    assert m.is_enabled("network") is False
    m = set_module_enabled(m, "fleet", False)
    assert m.is_enabled("fleet") is False


def test_unknown_module_rejected() -> None:
    m = FeatureManifest()
    with pytest.raises(ValidationError):
        set_module_enabled(m, "nonexistent_module", True)


def test_dependency_check_satisfied_and_missing() -> None:
    m = FeatureManifest()
    # observability needs fleet; fleet not enabled -> missing
    dep = check_dependencies(m, "observability")
    assert dep.satisfied is False
    assert "fleet" in dep.missing

    # Enable fleet -> satisfied
    m = set_module_enabled(m, "fleet", True)
    dep = check_dependencies(m, "observability")
    assert dep.satisfied is True


def test_apply_dependencies_auto_enables() -> None:
    m = FeatureManifest()
    updated, auto = apply_dependencies(m, "observability", auto_enable_missing=True)
    assert updated.is_enabled("fleet") is True
    assert updated.is_enabled("observability") is True
    assert "fleet" in auto


def test_apply_dependencies_without_auto_returns_unchanged() -> None:
    m = FeatureManifest()
    updated, auto = apply_dependencies(m, "observability", auto_enable_missing=False)
    assert updated is m
    assert auto == []


def test_prompt_english_and_spanish() -> None:
    p_en = get_prompt("fleet", "en")
    assert p_en.question.startswith("Enable")
    p_es = get_prompt("fleet", "es")
    assert p_es.question.startswith("¿")
    assert p_en.recommended == p_es.recommended


def test_validate_answer() -> None:
    assert validate_answer("yes") == "yes"
    assert validate_answer("YES") == "yes"
    assert validate_answer("No") == "no"
    assert validate_answer("later") == "later"
    assert validate_answer("subset") == "subset"
    with pytest.raises(ValidationError):
        validate_answer("maybe")


def test_runtime_gate_disabled_module_cannot_load() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        gate = RuntimeGate(manifest_path=Path(tmp) / "gate.json")
        assert gate.is_enabled("fleet") is False
        with pytest.raises(ModuleNotEnabledError):
            gate.import_module("fleet", "fleet.installer")


def test_runtime_gate_enable_with_dependencies() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        gate = RuntimeGate(manifest_path=Path(tmp) / "gate.json")
        auto = gate.enable_module("observability", auto_enable_dependencies=True)
        assert "fleet" in auto
        assert gate.is_enabled("fleet") is True
        assert gate.is_enabled("observability") is True


def test_runtime_gate_disable_cascades_to_dependents() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        gate = RuntimeGate(manifest_path=Path(tmp) / "gate.json")
        gate.enable_module("observability", auto_enable_dependencies=True)
        assert gate.is_enabled("fleet") is True
        assert gate.is_enabled("observability") is True
        gate.disable_module("fleet")
        assert gate.is_enabled("fleet") is False
        assert gate.is_enabled("observability") is False


def test_manifest_persist_and_load(tmp_path: Path) -> None:
    manifest_path = tmp_path / "feature-gate.json"
    m = FeatureManifest()
    m = set_module_enabled(m, "fleet", True)
    m = set_module_enabled(m, "network", True)
    save_manifest(m, manifest_path)
    loaded = load_manifest(manifest_path)
    assert loaded.is_enabled("fleet") is True
    assert loaded.is_enabled("network") is True
    assert loaded.is_enabled("observability") is False


def test_available_modules_list() -> None:
    m = FeatureManifest()
    m = set_module_enabled(m, "fleet", True)
    available = m.available_modules()
    assert len(available) == 8
    fleet = next(a for a in available if a["module_id"] == "fleet")
    assert fleet["enabled"] is True
    assert fleet["description"]
    assert fleet["benefits"]
    assert fleet["costs"]


def test_manifest_roundtrip_json() -> None:
    import json

    m = FeatureManifest()
    m = set_module_enabled(m, "fleet", True)
    m.ha_level = "warm_standby"
    d = m.to_dict()
    assert d["version"] == 1
    assert d["ha_level"] == "warm_standby"
    assert d["modules"]["fleet"]["enabled"] is True
    json.dumps(d)  # must be serializable

    restored = FeatureManifest.from_dict(d)
    assert restored.is_enabled("fleet") is True
    assert restored.ha_level == "warm_standby"
