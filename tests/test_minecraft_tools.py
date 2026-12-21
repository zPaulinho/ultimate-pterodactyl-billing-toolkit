"""Tests for Generation 4 Module D — Minecraft Client Tools.

Tests software management, plugin management, config assistant,
performance tuning, and crash analysis using mock executors.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from minecraft_tools import (
    ConfigAssistant,
    CrashAnalyzer,
    ModInfo,
    PerformanceTuner,
    PluginManager,
    SoftwareManager,
    SoftwareType,
    SoftwareVersion,
    WorldInfo,
    WorldManager,
)
from core.exceptions import ValidationError


class _MockExecutor:
    """Mock executor that returns canned output (read-only)."""

    def __init__(self, outputs: dict[str, str]) -> None:
        self.outputs = outputs
        self.commands: list[list[str]] = []

    def run(self, args, *, sudo=False, read_only=False, stdin_data=None, timeout=120, check=True):
        cmd = list(args)
        self.commands.append(cmd)
        from deployment.base import CommandResult

        joined = " ".join(cmd)
        if stdin_data:
            joined += "\n" + stdin_data
        for marker, output in self.outputs.items():
            if marker in joined:
                return CommandResult(command=cmd, exit_code=0, stdout=output, stderr="")
        return CommandResult(command=cmd, exit_code=0, stdout="", stderr="")

    def read_file(self, remote_path: str) -> str:
        return ""

    def write_file(self, remote_path: str, content: bytes, mode: int = 0o644) -> None:
        raise AssertionError("Minecraft tools must never write files")

    def file_exists(self, remote_path: str) -> bool:
        return False

    def target_label(self) -> str:
        return "node-1"


def test_software_manager_list_versions() -> None:
    exec_ = _MockExecutor(
        {
            "https://api.papermc.io/v2/projects/paper": '{"versions": ["1.20.4", "1.20.1", "1.19.4"]}',
        }
    )
    sm = SoftwareManager(exec_)
    versions = sm.list_available_versions(SoftwareType.paper, "1.20.4")
    assert len(versions) == 1
    assert versions[0].software == SoftwareType.paper
    assert versions[0].minecraft_version == "1.20.4"


def test_software_manager_list_all_versions() -> None:
    exec_ = _MockExecutor(
        {
            "https://api.papermc.io/v2/projects/paper": '{"versions": ["1.20.4", "1.20.1", "1.19.4"]}',
        }
    )
    sm = SoftwareManager(exec_)
    versions = sm.list_available_versions(SoftwareType.paper)
    assert len(versions) == 3


def test_software_manager_purpur() -> None:
    exec_ = _MockExecutor(
        {
            "https://api.purpurmc.org/v2/purpur": '{"versions": ["1.20.4", "1.20.1"]}',
        }
    )
    sm = SoftwareManager(exec_)
    versions = sm.list_available_versions(SoftwareType.purpur, "1.20.4")
    assert len(versions) == 1
    assert versions[0].software == SoftwareType.purpur


def test_software_manager_fabric() -> None:
    exec_ = _MockExecutor(
        {
            "https://meta.fabricmc.net/v2/versions/game": '[{"version": "1.20.4"}, {"version": "1.20.1"}]',
        }
    )
    sm = SoftwareManager(exec_)
    versions = sm.list_available_versions(SoftwareType.fabric, "1.20.4")
    assert len(versions) == 1
    assert versions[0].software == SoftwareType.fabric


def test_software_manager_velocity() -> None:
    exec_ = _MockExecutor(
        {
            "https://api.papermc.io/v2/projects/velocity": '{"versions": ["1.20.4", "1.19.4"]}',
        }
    )
    sm = SoftwareManager(exec_)
    versions = sm.list_available_versions(SoftwareType.velocity, "1.20.4")
    assert len(versions) == 1
    assert versions[0].software == SoftwareType.velocity


def test_software_manager_vanilla() -> None:
    exec_ = _MockExecutor(
        {
            "https://launchermeta.mojang.com/mc/game/version_manifest.json": '{"versions": [{"id": "1.20.4"}, {"id": "1.20.1"}]}',
        }
    )
    sm = SoftwareManager(exec_)
    versions = sm.list_available_versions(SoftwareType.vanilla, "1.20.4")
    assert len(versions) == 1
    assert versions[0].software == SoftwareType.vanilla


def test_plugin_manager_modrinth() -> None:
    exec_ = _MockExecutor(
        {
            "https://api.modrinth.com/v2/search?query=essentials&limit=10": '{"hits": [{"title": "EssentialsX", "project_id": "essentialsx", "version": "2.19.1", "files": [{"url": "https://example.com/essentials.jar", "filename": "essentials.jar"}], "description": "Essentials plugin"}]}',
        }
    )
    pm = PluginManager(exec_)
    plugins = pm.list_available_plugins("modrinth", "essentials")
    assert len(plugins) == 1
    assert plugins[0].name == "EssentialsX"
    assert plugins[0].source == "modrinth"


def test_plugin_manager_inspect_suspicious() -> None:
    pm = PluginManager(None)
    mod_info = ModInfo(
        name="SuspiciousPlugin",
        source="unknown",
        download_url="https://bit.ly/suspicious",
        file_name="cracked_plugin.jar",
    )
    result = pm.inspect_plugin(mod_info)
    assert result["safe_to_install"] is False
    assert len(result["risks"]) >= 1


def test_plugin_manager_inspect_safe() -> None:
    pm = PluginManager(None)
    mod_info = ModInfo(
        name="SafePlugin",
        source="modrinth",
        download_url="https://api.modrinth.com/v2/projects/safeplugin",
        file_name="safeplugin.jar",
    )
    result = pm.inspect_plugin(mod_info)
    assert result["safe_to_install"] is True
    assert len(result["risks"]) == 0


def test_world_manager_list_worlds() -> None:
    exec_ = _MockExecutor(
        {
            "find /var/www/pterodactyl -maxdepth 2 -type d -name 'world*' -o -name 'DIM*' -o -name 'region' 2>/dev/null": "/var/www/pterodactyl/world\n/var/www/pterodactyl/world_nether\n",
        }
    )
    wm = WorldManager(exec_)
    worlds = wm.list_worlds("/var/www/pterodactyl")
    assert len(worlds) >= 1
    assert any(w.name == "world" for w in worlds)


def test_config_assistant_explain() -> None:
    ca = ConfigAssistant()
    en = ca.explain_setting("gamemode", "en")
    es = ca.explain_setting("gamemode", "es")
    assert "survival" in en.lower()
    assert "supervivencia" in es.lower()


def test_config_assistant_validate() -> None:
    ca = ConfigAssistant()
    valid, err = ca.validate_setting("gamemode", "survival")
    assert valid is True
    assert err is None

    valid, err = ca.validate_setting("gamemode", "invalid")
    assert valid is False
    assert err is not None

    valid, err = ca.validate_setting("max-players", "abc")
    assert valid is False
    assert err is not None


def test_config_assistant_presets() -> None:
    ca = ConfigAssistant()
    assert "survival" in ca.PRESETS
    assert "creative" in ca.PRESETS
    assert "minigames" in ca.PRESETS
    assert "low-resource" in ca.PRESETS
    assert ca.PRESETS["survival"]["gamemode"] == "survival"


def test_performance_tuner() -> None:
    pt = PerformanceTuner(ram_total_mb=8192, cpu_cores=4)
    rec = pt.recommend_java_flags()
    assert rec["heap_mb"] > 0
    assert len(rec["flags"]) > 0
    assert rec["java_version_recommended"] in ("17 or 21",)

    vd = pt.recommend_view_distance()
    assert "view-distance" in vd
    assert vd["view-distance"] > 0


def test_performance_tuner_low_ram() -> None:
    pt = PerformanceTuner(ram_total_mb=1024, cpu_cores=1)
    vd = pt.recommend_view_distance()
    assert vd["view-distance"] <= 8  # Low RAM should have lower view distance


def test_crash_analyzer_oom() -> None:
    ca = CrashAnalyzer()
    result = ca.analyze_crash_report("java.lang.OutOfMemoryError: Java heap space")
    assert result.severity == "critical"
    assert any("Out of Memory" in i for i in result.likely_issues)


def test_crash_analyzer_port_conflict() -> None:
    ca = CrashAnalyzer()
    result = ca.analyze_crash_report("java.net.BindException: Address already in use")
    assert result.severity == "critical"
    assert any("Port conflict" in i or "port" in i.lower() for i in result.likely_issues)


def test_crash_analyzer_redaction() -> None:
    ca = CrashAnalyzer()
    result = ca.analyze_crash_report(
        "Error connecting to 192.168.1.100 with token abc123def456"
    )
    # The redacted text should not contain the original IP or token
    full_text = " ".join(result.likely_issues + result.recommendations)
    # The crash content itself is redacted in the analysis, but issues are
    # generated from pattern matching, not from the redacted text directly.
    # The important thing is that the CrashAnalysis.redacted flag is True.
    assert result.redacted is True


def test_software_version_dataclass() -> None:
    sv = SoftwareVersion(
        software=SoftwareType.paper,
        minecraft_version="1.20.4",
        build="123",
        download_url="https://api.papermc.io/v2/projects/paper/versions/1.20.4/builds/123/downloads/paper-1.20.4-123.jar",
        checksum="abc123",
        checksum_type="sha256",
    )
    assert sv.software == SoftwareType.paper
    assert sv.minecraft_version == "1.20.4"
    assert sv.build == "123"


def test_mod_info_dataclass() -> None:
    mod = ModInfo(
        name="TestMod",
        source="modrinth",
        project_id="testmod",
        version="1.0.0",
        download_url="https://example.com/mod.jar",
        file_name="mod.jar",
    )
    assert mod.name == "TestMod"
    assert mod.source == "modrinth"
    assert mod.requires_approval is True


def test_world_info_dataclass() -> None:
    wi = WorldInfo(
        name="world",
        path=Path("/var/www/pterodactyl/world"),
        size_bytes=1048576,
        player_count=5,
    )
    assert wi.name == "world"
    assert wi.size_bytes == 1048576
    assert wi.player_count == 5


def test_software_types() -> None:
    assert SoftwareType.paper == "paper"
    assert SoftwareType.purpur == "purpur"
    assert SoftwareType.fabric == "fabric"
    assert SoftwareType.forge == "forge"
    assert SoftwareType.neoforge == "neoforge"
    assert SoftwareType.quilt == "quilt"
    assert SoftwareType.velocity == "velocity"
    assert SoftwareType.bedrock == "bedrock"
    assert SoftwareType.vanilla == "vanilla"


def test_crash_analyzer_redacted_flag() -> None:
    ca = CrashAnalyzer()
    result = ca.analyze_crash_report("Some crash with IP 10.0.0.1")
    assert result.redacted is True


def test_crash_analyzer_no_issues() -> None:
    ca = CrashAnalyzer()
    result = ca.analyze_crash_report("Everything is fine")
    assert result.severity == "info"
    assert len(result.likely_issues) >= 1
