"""Tests for Generation 2 Phase 7/8 — Layout hardening, Profiles and Interface Modes."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from core.configuration_manager import LocalizationManager
from core.exceptions import HostingDeployerError
from eggs.importer import ImportResult
from interface import (
    AdvancedMode,
    ConfigAdapter,
    GuidedMode,
    ModeManager,
    PreferenceStore,
    UserMode,
)
from layout import (
    ALL_SIDEBAR_ITEMS_V2,
    GridArea,
    LayoutManager,
    NavigationManager,
    ProfileManager,
    ProfileName,
    SidebarItem,
    SidebarManager,
    build_grid_template_areas,
)
from themes.library import ThemeLibrary, initialize_builtin_themes
from themes.studio import ThemeStudio

ROOT_DIR = Path(__file__).resolve().parent.parent
LANG_DIR = ROOT_DIR / "resources" / "languages"


# ---------------------------------------------------------------------------
# Layout hardening
# ---------------------------------------------------------------------------


class TestSidebarHardening:
    def test_defaults_are_not_shared_between_instances(self):
        sm1 = SidebarManager()
        sm2 = SidebarManager()
        assert sm1.update_item("v2", "dashboard", {"label": "Dash 1"}) is True
        assert sm2._find_item(sm2.get_sidebar("v2"), "dashboard").label == "Dashboard"
        # Mutating a returned list must not alter the stored configuration.
        snapshot = sm1.get_sidebar("v2")
        snapshot.clear()
        assert len(sm1.get_sidebar("v2")) > 0

    def test_move_to_invalid_parent_preserves_item(self):
        sm = SidebarManager()
        assert sm.move_item("v2", "nodes", new_parent_id="does-not-exist") is False
        assert sm._find_item(sm.get_sidebar("v2"), "nodes") is not None

    def test_move_into_own_subtree_is_rejected(self):
        sm = SidebarManager()
        assert sm.move_item("v2", "nodes", new_parent_id="servers") is True
        # nodes is now a descendant of servers: moving servers into nodes would create a cycle.
        assert sm.move_item("v2", "servers", new_parent_id="nodes") is False
        assert sm._find_item(sm.get_sidebar("v2"), "servers") is not None
        assert sm._find_item(sm.get_sidebar("v2"), "nodes") is not None
        assert sm.move_item("v2", "servers", new_parent_id="servers") is False

    def test_update_rejects_id_and_children_changes(self):
        sm = SidebarManager()
        assert sm.update_item("v2", "servers", {"id": "hacked", "children": []}) is True
        item = sm._find_item(sm.get_sidebar("v2"), "servers")
        assert item is not None and len(item.children) == 3
        assert sm.update_item("v2", "servers", {"section": "not-a-section"}) is False

    def test_add_item_rejects_duplicates_and_bad_ids(self):
        sm = SidebarManager()
        assert sm.add_item("v2", SidebarItem(id="dashboard", label="Dup", icon="x")) is False
        assert sm.add_item("v2", SidebarItem(id="../evil", label="Bad", icon="x")) is False
        assert sm.add_item("v2", SidebarItem(id="ok-item", label="OK", icon="star")) is True

    def test_css_partial_color_scheme_and_sanitization(self):
        sm = SidebarManager()
        css = sm.generate_sidebar_css("v2", color_scheme={"primary": "#ff0000"})
        assert "#ff0000" in css
        assert "color-mix(" in css
        assert "/ 0.1" not in css
        injected = sm.generate_sidebar_css(
            "v2", color_scheme={"primary": "#fff; } body { background: red"}
        )
        assert "body {" not in injected

    def test_import_rejects_duplicate_ids_without_mutating(self, tmp_path: Path):
        sm = SidebarManager()
        original_ids = [i.id for i in sm.get_sidebar("v2")]
        bad = tmp_path / "bad.json"
        bad.write_text(
            json.dumps(
                {
                    "version": "v2",
                    "items": [
                        {"id": "one", "label": "One", "icon": "star"},
                        {"id": "one", "label": "Two", "icon": "star"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        assert sm.import_config(bad, "v2") is False
        assert [i.id for i in sm.get_sidebar("v2")] == original_ids


class TestDashboardHardening:
    def test_predefined_layouts_are_isolated(self):
        lm1 = LayoutManager()
        lm2 = LayoutManager()
        lm1.get_layout("standard").grid_areas.clear()
        assert len(lm2.get_layout("standard").grid_areas) == 4

    def test_grid_template_areas_matrix(self):
        lm = LayoutManager()
        css = lm.generate_layout_css(lm.get_layout("standard"))
        assert '"header header header header"' in css
        assert '"sidebar main main main"' in css
        assert '"footer footer footer footer"' in css

    def test_overlapping_areas_rejected(self):
        areas = [
            GridArea("header", 1, 1, 1, 4),
            GridArea("overlap", 1, 2, 1, 1),
        ]
        with pytest.raises(ValueError):
            build_grid_template_areas(areas)
        with pytest.raises(ValueError):
            LayoutManager().create_custom_layout("bad", areas=areas)

    def test_invalid_names_rejected(self):
        lm = LayoutManager()
        with pytest.raises(ValueError):
            lm.create_custom_layout("../evil")
        with pytest.raises(ValueError):
            lm.create_area("../evil", 1, 1)
        payload = {"name": "../evil", "grid_areas": []}
        import_path = Path("/tmp/hd-invalid-layout.json")
        import_path.write_text(json.dumps(payload), encoding="utf-8")
        try:
            assert lm.import_layout(import_path) is None
        finally:
            import_path.unlink(missing_ok=True)

    def test_apply_layout_passes_color_scheme(self, tmp_path: Path):
        lm = LayoutManager()
        panel = tmp_path / "panel"
        assert lm.apply_layout(
            panel,
            "standard",
            color_scheme={"background": "#101010", "primary": "#ff0000"},
        ) is True
        css = (panel / "public" / "assets" / "css" / "layout-standard.css").read_text(encoding="utf-8")
        assert "--layout-background: #101010" in css
        assert "--layout-primary: #ff0000" in css
        assert "layout-standard.css" in (
            panel / "public" / "assets" / "css" / "custom.css"
        ).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Navigation and profiles
# ---------------------------------------------------------------------------


class TestNavigationManager:
    def test_tree_and_flat_with_depth(self):
        nm = NavigationManager()
        tree = nm.get_navigation("v2")
        assert [node["id"] for node in tree[:2]] == ["dashboard", "servers"]
        flat = nm.get_flat_navigation("v2")
        general = next(item for item in flat if item["id"] == "general")
        assert general["parent_id"] == "settings" and general["depth"] == 1

    def test_active_route_and_breadcrumbs(self):
        nm = NavigationManager()
        assert nm.find_active_item("/admin") == "dashboard"
        assert nm.find_active_item("/admin/servers/create") == "create-server"
        assert nm.find_active_item("/admin/servers/42") == "servers"
        assert nm.find_active_item("not-a-path") is None
        crumbs = nm.get_breadcrumbs("general")
        assert [c["id"] for c in crumbs] == ["settings", "general"]

    def test_permissions_and_hidden_filtering(self):
        sm = SidebarManager()
        sm.add_item(
            "v2",
            SidebarItem(id="secret", label="Secret", icon="lock", route="/admin/secret", permissions=["admin"]),
        )
        sm.set_visibility("v2", "servers", False)
        nm = NavigationManager(sm)
        public_flat = nm.get_flat_navigation("v2", permissions=set())
        assert "secret" not in {i["id"] for i in public_flat}
        assert "servers" not in {i["id"] for i in public_flat}
        admin_flat = nm.get_flat_navigation("v2", permissions={"admin"})
        assert "secret" in {i["id"] for i in admin_flat}
        hidden_flat = nm.get_flat_navigation("v2", include_hidden=True)
        assert "servers" in {i["id"] for i in hidden_flat}


class TestProfileManager:
    def test_builtin_profiles(self):
        pm = ProfileManager()
        assert set(pm.list_profiles()) == {"beginner", "advanced", "minimal", "administrator", "custom"}
        beginner = pm.get_profile("beginner")
        assert beginner is not None
        assert len(beginner.sidebar_items) == 5
        assert beginner.dashboard_layout == "minimal"
        advanced = pm.get_profile(ProfileName.ADVANCED)
        assert advanced is not None
        assert advanced.sidebar_items == list(ALL_SIDEBAR_ITEMS_V2)
        assert advanced.dashboard_layout == "admin"
        minimal = pm.get_profile("minimal")
        assert minimal is not None and minimal.collapsed is True
        admin = pm.get_profile("administrator")
        assert admin is not None and admin.extra_admin_section is True
        custom = pm.get_profile("custom")
        assert custom is not None and custom.sidebar_items == []
        assert pm.get_profile("unknown") is None

    def test_get_profile_returns_copy(self):
        pm = ProfileManager()
        profile = pm.get_profile("beginner")
        profile.sidebar_items.append("mutated")
        fresh = pm.get_profile("beginner")
        assert "mutated" not in fresh.sidebar_items

    def test_apply_profile_controls_visibility(self):
        pm = ProfileManager()
        sm = SidebarManager()
        assert pm.apply_profile("beginner", sm) is True
        assert pm.active_profile is ProfileName.BEGINNER
        visible = {i.id: i.visible for i in sm.get_sidebar("v2")}
        assert visible["dashboard"] is True and visible["servers"] is True
        assert visible["locations"] is False and visible["settings"] is True
        # custom leaves sidebar untouched
        assert pm.apply_profile("custom", sm) is True
        assert all(i.visible is False for i in sm.get_sidebar("v2") if i.id not in
                   {"dashboard", "servers", "users", "nodes", "settings"})
        assert pm.apply_profile("unknown", sm) is False

    def test_profile_localization(self):
        i18n = LocalizationManager(LANG_DIR, "es")
        pm = ProfileManager(i18n=i18n)
        assert pm.get_profile("beginner").title == "Principiante"
        assert pm.get_profile("minimal").target_user == "Pantallas pequeñas"
        assert "Navegación" in pm.list_profiles()["advanced"]


# ---------------------------------------------------------------------------
# Beginner mode
# ---------------------------------------------------------------------------


class TestGuidedMode:
    def test_menu_and_explanations(self):
        gm = GuidedMode()
        menu = gm.get_menu()
        assert [m["id"] for m in menu] == ["guided_setup", "quick_install", "eggs", "themes", "diagnostics", "exit"]
        assert menu[0]["label"] == "Guided setup"
        assert "host" in gm.explain("host").lower()
        assert gm.explain("unknown-setting") == gm.i18n.t("mode.beginner.explain.unknown")
        explanations = gm.explain_all(["domain", "database"])
        assert set(explanations) == {"domain", "database"}

    def test_spanish_menu(self):
        gm = GuidedMode(i18n=LocalizationManager(LANG_DIR, "es"))
        assert gm.get_menu()[0]["label"] == "Configuración guiada"
        assert gm.i18n.t("mode.beginner.name") == "Modo Principiante"

    def test_wizard_steps_and_defaults(self):
        gm = GuidedMode()
        steps = gm.wizard_steps("pterodactyl_v2")
        assert [s.id for s in steps] == ["target_host", "domain", "admin_email", "database", "smtp"]
        defaults = gm.recommended_defaults("pterodactyl_v2")
        assert defaults["target_host"] == "local" and defaults["database"] == "pterodactyl"
        assert gm.wizard_steps("paymenter")[0].id == "domain"
        with pytest.raises(ValueError):
            gm.wizard_steps("unknown-product")

    def test_wizard_validation(self):
        gm = GuidedMode()
        missing = gm.validate_wizard_input("pterodactyl_v2", {})
        assert missing["valid"] is False
        fields = {e["field"] for e in missing["errors"]}
        assert {"domain", "admin_email"} <= fields

        bad = gm.validate_wizard_input(
            "pterodactyl_v2",
            {"target_host": "local", "domain": "not a domain", "admin_email": "nope"},
        )
        assert bad["valid"] is False
        fields = {e["field"] for e in bad["errors"]}
        assert {"domain", "admin_email"} <= fields

        good = gm.validate_wizard_input(
            "pterodactyl_v2",
            {
                "target_host": "panel.example.com",
                "domain": "panel.example.com",
                "admin_email": "admin@example.com",
                "database": "pterodactyl",
            },
        )
        assert good["valid"] is True and good["errors"] == []
        assert good["values"]["smtp"] == ""

    def test_friendly_error_hides_tracebacks(self):
        gm = GuidedMode()
        err = HostingDeployerError("Deployment failed", remediation="Check disk space.")
        text = gm.friendly_error(err)
        assert "What happened: Deployment failed" in text
        assert "How to fix it: Check disk space." in text
        assert "Traceback" not in text
        assert "default" not in gm.friendly_error(RuntimeError("boom")).lower() or "fix" in gm.friendly_error(ValueError("boom")).lower()
        assert "boom" in gm.friendly_error(ValueError("boom"))

    def test_curated_filters_and_browse(self):
        gm = GuidedMode()
        filters = gm.curated_filters()
        assert len(filters) == 10
        assert filters[0]["category"] == "Games" and filters[0]["subcategory"] is None
        minecraft = next(f for f in filters if f["id"] == "minecraft")
        assert minecraft["category"] == "Games" and minecraft["subcategory"] == "Minecraft"

        class DummyBrowser:
            last = None

            def search(self, egg_filter):
                self.last = egg_filter
                return []

        browser = DummyBrowser()
        assert gm.browse_curated(browser, "minecraft", query="paper", limit=5) == []
        assert browser.last.category == "Games"
        assert browser.last.subcategory == "Minecraft"
        assert browser.last.query == "paper" and browser.last.limit == 5
        with pytest.raises(ValueError):
            gm.browse_curated(browser, "nope")

    def test_egg_import_wrapper(self):
        gm = GuidedMode()

        class DummyImporter:
            def __init__(self):
                self.called = False

            def import_from_repository(self, name, category=None, nest_id=None, force=False):
                self.called = True
                return ImportResult(success=True, egg_id=7, egg_name=name, message="ok")

        importer = DummyImporter()
        empty = gm.import_egg(importer, "   ")
        assert empty.success is False and importer.called is False
        result = gm.import_egg(importer, "Paper")
        assert result.success is True and importer.called is True
        assert "Paper" in gm.describe_import_result(result)

        failed = ImportResult(success=False, egg_name="Paper", message="approval denied")
        assert "approval denied" in gm.describe_import_result(failed)

        class FailingImporter:
            def import_from_repository(self, *args, **kwargs):
                raise RuntimeError("network down")

        bad = gm.import_egg(FailingImporter(), "Paper")
        assert bad.success is False and "network down" in bad.message

    def test_guided_theme_install(self, tmp_path: Path):
        builtin = tmp_path / "builtin"
        user = tmp_path / "user"
        initialize_builtin_themes(builtin)
        studio = ThemeStudio(library=ThemeLibrary(builtin_dir=builtin, user_dir=user))
        gm = GuidedMode(theme_studio=studio)

        theme = gm.guided_theme_install("Guided Theme", "#abc")
        assert theme.id == "guided-theme"
        assert theme.metadata.colors.primary == "#aabbcc"
        assert theme.metadata.colors.accent == "#aabbcc"
        assert "--primary: #aabbcc" in theme.css_files["theme.css"]

        preview = gm.preview_theme_color("#3b82f6")
        assert preview["hex"] == "#3b82f6" and "aa_normal" in preview["accessibility"]

        with pytest.raises(ValueError):
            gm.guided_theme_install("Bad", "not-a-color")
        with pytest.raises(ValueError):
            gm.guided_theme_install("   ", "#112233")

        installed = gm.guided_theme_install("Saved Theme", "#123456", install=True)
        assert installed.id == "saved-theme"
        assert (user / "saved-theme" / "theme.json").exists()
        with pytest.raises(RuntimeError):
            gm.guided_theme_install("Saved Theme", "#123456", install=True)


# ---------------------------------------------------------------------------
# Advanced mode
# ---------------------------------------------------------------------------


class TestAdvancedMode:
    def test_menu_and_catalog(self):
        am = AdvancedMode()
        menu = am.get_menu()
        assert menu[0] == {"id": "full_config", "label": "Full configuration"}
        assert len(menu) == 9
        catalog = am.options_catalog()
        assert set(catalog) == {
            "general", "networking", "resources", "logging", "eggs",
            "deployment", "diagnostics", "performance",
        }
        assert "vlan_id" in catalog["networking"]["options"]
        spanish = AdvancedMode(i18n=LocalizationManager(LANG_DIR, "es"))
        assert spanish.get_menu()[0]["label"] == "Configuración completa"
        assert spanish.options_catalog()["networking"]["label"] == "Redes"

    def test_network_validation(self):
        am = AdvancedMode()
        cfg = am.configure_network(vlan_id=10, dns_servers=["1.1.1.1", "1.1.1.1"], proxy_url="http://proxy:8080")
        assert cfg.vlan_id == 10 and cfg.dns_servers == ["1.1.1.1"]
        assert cfg.proxy_url == "http://proxy:8080"
        assert am.configure_network(proxy_url="  ").proxy_url is None
        with pytest.raises(ValueError):
            am.configure_network(vlan_id=0)
        with pytest.raises(ValueError):
            am.configure_network(vlan_id=4095)
        with pytest.raises(ValueError):
            am.configure_network(dns_servers=["not-an-ip"])
        with pytest.raises(ValueError):
            am.configure_network(proxy_url="ftp://proxy")

    def test_resource_and_logging_validation(self):
        am = AdvancedMode()
        limits = am.set_resource_limits(cpu_cores=2.5, memory_mb=4096, disk_gb=50)
        assert limits.cpu_cores == 2.5 and limits.memory_mb == 4096
        with pytest.raises(ValueError):
            am.set_resource_limits(cpu_cores=0)
        with pytest.raises(ValueError):
            am.set_resource_limits(memory_mb=64)
        logging = am.configure_logging(raw_output=True, api_debug=True, performance_metrics=True)
        assert logging.raw_output is True and logging.log_level == "DEBUG"
        with pytest.raises(ValueError):
            am.configure_logging(log_level="TRACE")

    def test_egg_and_deployment_options(self):
        am = AdvancedMode()
        eggs = am.egg_management_options(allow_compatibility_override=True)
        assert eggs.require_approval is True
        deploy = am.deployment_options(
            custom_image="ghcr.io/pterodactyl/yolks:java_21",
            custom_compose_file="/opt/custom/docker-compose.yml",
        )
        assert deploy.custom_image == "ghcr.io/pterodactyl/yolks:java_21"
        assert am.deployment_options(custom_image="  ").custom_image is None
        with pytest.raises(ValueError):
            am.deployment_options(custom_image="bad image!")
        with pytest.raises(ValueError):
            am.deployment_options(custom_compose_file="/tmp/x;rm -rf /")

    def test_performance_controls(self):
        am = AdvancedMode()
        controls = am.performance_controls(concurrency_limit=8, cache_ttl_seconds=600, scheduler_max_retries=3)
        assert controls.concurrency_limit == 8 and controls.scheduler_max_retries == 3
        with pytest.raises(ValueError):
            am.performance_controls(concurrency_limit=0)
        with pytest.raises(ValueError):
            am.performance_controls(concurrency_limit=65)
        with pytest.raises(ValueError):
            am.performance_controls(cache_ttl_seconds=-1)
        with pytest.raises(ValueError):
            am.performance_controls(scheduler_max_retries=11)

    def test_diagnostics_view_is_jsonable(self):
        am = AdvancedMode()

        class Report:
            def __init__(self):
                self.value = 3

        view = am.build_diagnostics_view(
            bottlenecks={"count": 1},
            resource_history=[Report()],
            benchmark_results=("ok",),
        )
        assert view["bottlenecks"] == {"count": 1}
        assert view["resource_history"] == [{"value": 3}]
        assert view["benchmark_results"] == ["ok"]
        json.dumps(view)

    def test_format_error_with_cause_and_remediation(self):
        am = AdvancedMode()
        cause = ValueError("disk full")
        error = HostingDeployerError("Install failed", remediation="Free space.", cause=cause)
        text = am.format_error(error)
        assert "Error type: HostingDeployerError" in text
        assert "Message: Install failed" in text
        assert "How to fix it: Free space." in text
        assert "Caused by: ValueError: disk full" in text


# ---------------------------------------------------------------------------
# Mode switching, preferences and lossless config adaptation
# ---------------------------------------------------------------------------


class TestPreferenceStore:
    def test_roundtrip_and_preservation(self, tmp_path: Path):
        path = tmp_path / "config" / "preferences.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        store = PreferenceStore(path)
        assert store.get_mode() is UserMode.ADVANCED
        assert store.set_mode(UserMode.BEGINNER) is UserMode.BEGINNER
        assert store.get_mode() is UserMode.BEGINNER
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["mode"] == "beginner" and data["theme"] == "dark"
        assert not path.with_name(path.name + ".tmp").exists()
        assert store.reset() is True
        assert store.get_mode() is UserMode.ADVANCED
        assert store.reset() is False

    def test_corrupt_or_invalid_preferences_fall_back(self, tmp_path: Path):
        path = tmp_path / "prefs.json"
        path.write_text("{not valid json", encoding="utf-8")
        store = PreferenceStore(path, default_mode=UserMode.BEGINNER)
        assert store.get_mode() is UserMode.BEGINNER
        path.write_text(json.dumps({"mode": "turbo"}), encoding="utf-8")
        assert store.get_mode() is UserMode.BEGINNER

    def test_invalid_mode_raises(self, tmp_path: Path):
        store = PreferenceStore(tmp_path / "prefs.json")
        with pytest.raises(ValueError):
            store.set_mode("turbo")
        with pytest.raises(ValueError):
            UserMode.coerce("turbo")


class TestConfigAdapter:
    CFG = {
        "language": "en",
        "networking": {"vlan_id": 10, "enabled": True, "dns_servers": ["1.1.1.1"]},
        "resources": {"memory_limit_mb": 4096, "cpu_cores": 2},
        "custom_image": "ghcr.io/example/app:1",
        "raw_output": True,
        "items": [1, 2],
    }

    def test_beginner_view_hides_advanced_keys_without_mutating_source(self):
        adapter = ConfigAdapter()
        original = copy.deepcopy(self.CFG)
        view = adapter.to_beginner(self.CFG)
        assert self.CFG == original
        assert view["language"] == "en" and view["resources"]["cpu_cores"] == 2
        assert "custom_image" not in view and "raw_output" not in view
        assert "vlan_id" not in view["networking"] and "dns_servers" not in view["networking"]
        assert view["networking"]["enabled"] is True
        assert "memory_limit_mb" not in view["resources"]
        assert adapter.to_advanced(self.CFG) == self.CFG
        assert adapter.to_advanced(self.CFG) is not self.CFG
        with pytest.raises(TypeError):
            adapter.to_beginner("not a dict")

    def test_beginner_merge_preserves_hidden_data(self):
        adapter = ConfigAdapter()
        view = adapter.to_beginner(self.CFG)
        view["language"] = "es"
        view["networking"]["vlan_id"] = 99
        merged = adapter.merge_changes(UserMode.BEGINNER, self.CFG, view)
        assert merged["language"] == "es"
        assert merged["networking"]["vlan_id"] == 10
        assert merged["networking"]["dns_servers"] == ["1.1.1.1"]
        assert merged["resources"]["memory_limit_mb"] == 4096
        assert merged["custom_image"] == "ghcr.io/example/app:1"
        # Existing hidden values in the source are never mutated.
        assert self.CFG["language"] == "en"

    def test_beginner_cannot_wipe_hidden_section(self):
        adapter = ConfigAdapter()
        merged = adapter.merge_changes(
            "beginner",
            self.CFG,
            {"networking": None, "resources": "override", "language": "es"},
        )
        assert merged["networking"]["vlan_id"] == 10
        assert merged["resources"]["memory_limit_mb"] == 4096
        assert merged["language"] == "es"
        # New nested visible keys are allowed but still filtered.
        added = adapter.merge_changes("beginner", self.CFG, {"extra": {"visible": 1, "vlan_id": 2}})
        assert added["extra"] == {"visible": 1}

    def test_advanced_merge_updates_everything(self):
        adapter = ConfigAdapter()
        merged = adapter.merge_changes(
            UserMode.ADVANCED,
            self.CFG,
            {"networking": {"vlan_id": 42}, "new_section": {"flag": True}},
        )
        assert merged["networking"]["vlan_id"] == 42
        assert merged["networking"]["enabled"] is True
        assert merged["new_section"] == {"flag": True}
        assert self.CFG["networking"]["vlan_id"] == 10


class TestModeManager:
    def test_switch_persist_and_reload(self, tmp_path: Path):
        path = tmp_path / "prefs.json"
        manager = ModeManager(store=PreferenceStore(path))
        assert manager.mode is UserMode.ADVANCED
        assert manager.is_advanced and not manager.is_beginner
        assert isinstance(manager.get_handler(), AdvancedMode)

        assert manager.switch_mode("beginner") is UserMode.BEGINNER
        assert manager.is_beginner
        assert isinstance(manager.get_handler(), GuidedMode)
        assert PreferenceStore(path).get_mode() is UserMode.BEGINNER

        second = ModeManager(store=PreferenceStore(path))
        assert second.mode is UserMode.BEGINNER
        assert second.toggle() is UserMode.ADVANCED
        assert second.mode is UserMode.ADVANCED

        path.write_text(json.dumps({"mode": "beginner"}), encoding="utf-8")
        assert manager.reload() is UserMode.BEGINNER
        with pytest.raises(ValueError):
            manager.switch_mode("nope")
        assert manager.mode is UserMode.BEGINNER

    def test_descriptions_are_localized(self):
        manager = ModeManager(
            store=PreferenceStore(Path("/tmp/hd-nonexistent-prefs.json")),
            i18n=LocalizationManager(LANG_DIR, "es"),
        )
        desc = manager.describe_mode(UserMode.BEGINNER)
        assert desc == {
            "mode": "beginner",
            "name": "Modo Principiante",
            "description": "Configuración guiada con explicaciones sencillas y valores recomendados.",
        }
        assert manager.available_modes() == (UserMode.BEGINNER, UserMode.ADVANCED)

    def test_view_and_apply_respect_active_mode(self, tmp_path: Path):
        manager = ModeManager(store=PreferenceStore(tmp_path / "prefs.json"))
        manager.switch_mode(UserMode.BEGINNER)
        cfg = {"language": "en", "custom_image": "img", "networking": {"vlan_id": 5, "enabled": True}}
        view = manager.view_config(cfg)
        assert "custom_image" not in view and "vlan_id" not in view["networking"]
        merged = manager.apply_config_changes(cfg, {"language": "es", "networking": {"enabled": False}})
        assert merged["language"] == "es"
        assert merged["networking"] == {"vlan_id": 5, "enabled": False}
        assert merged["custom_image"] == "img"
