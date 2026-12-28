"""Edition-specific installation, data, autostart, MCP and local IPC namespaces."""
import importlib
import json
from pathlib import Path

import pytest

from courtmon import build_config, product_scope as scope, paths, layout, datamove, docsearch, updater


@pytest.fixture
def fresh_selection(monkeypatch):
    from courtmon import commercial_profile_selection as selection

    monkeypatch.delenv("COURTMON_COMMERCIAL_HOME", raising=False)
    monkeypatch.setattr(selection, "_pending_fresh", None)
    monkeypatch.setattr(selection, "_opening", None)
    return selection


def test_isolated_default_and_environment(tmp_path, monkeypatch, fresh_selection):
    docs=tmp_path/"docs"
    monkeypatch.setattr(paths,"documents_dir",lambda: docs)
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"personal-home"))
    monkeypatch.setenv("COURTMON_INDEX_DATA",str(tmp_path/"personal-index"))
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",False)
    personal=paths.app_dir()
    (personal/"sentinel").write_text("leave intact")
    assert personal==tmp_path/"personal-home"
    assert layout.default_root()==tmp_path/"local"/"CourtMonitor"
    assert datamove.config_dir()==layout.default_root()
    assert docsearch.data_dir()==tmp_path/"personal-index"
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    own=tmp_path/"local"/"CourtMonitor-commercial"
    assert layout.default_root()==own and datamove.config_dir()==own
    home = docs / "Мониторинг дел (CourtMonitor Commercial)"
    with pytest.raises(fresh_selection.ProfileSelectionError):
        paths.app_dir()
    assert not home.exists()
    assert not fresh_selection.marker_directory().exists()
    assert not fresh_selection.legacy_pointer().exists()
    assert fresh_selection.resolve_home(gui_start=True) == home
    assert paths.app_dir() == home
    assert (personal/"sentinel").read_text()=="leave intact"
    assert docsearch.install_dir().parent==own
    assert docsearch.data_dir()!=tmp_path/"personal-index"
    assert scope.run_value()=="CourtMonitorCommercial"
    assert scope.app_user_model_id()=="Danchenko.CourtMonitor.Commercial"
    assert scope.mcp_names()==("court-monitor-commercial","consultant-commercial","consultant-flash-commercial")
    assert not scope.is_own_root(tmp_path/"local"/"CourtMonitor")
    assert scope.is_own_root(own)
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME",str(tmp_path/"isolated-test"))
    assert paths.app_dir()==tmp_path/"isolated-test"


def test_reject_junction_or_symlink_into_personal(tmp_path,monkeypatch):
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    personal=tmp_path/"CourtMonitor"
    personal.mkdir()
    own=tmp_path/"CourtMonitor-commercial"
    try:
        own.symlink_to(personal,target_is_directory=True)
    except OSError:
        pytest.skip("symlink not available")
    assert not scope.is_own_root(own)


def test_commercial_mcp_and_pipe_do_not_replace_personal(tmp_path,monkeypatch):
    from courtmon import appctl,claude_desktop as cd
    old=build_config.COMMERCIAL_BUILD
    config=tmp_path/"config.json"
    initial={"mcpServers":{"court-monitor":{"command":"personal.exe","args":["--mcp"]},
                          "consultant":{"command":"personal.exe"},
                          "consultant-flash":{"command":"personal.exe"}}}
    config.write_text(json.dumps(initial))
    try:
        monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
        importlib.reload(appctl)
        importlib.reload(cd)
        assert appctl.PIPE_NAME.startswith("CourtMonitor-commercial-")
        cd.install([config],{"command":"commercial.exe","args":["--mcp"]})
        data=json.loads(config.read_text())["mcpServers"]
        assert all(data[k]==v for k,v in initial["mcpServers"].items())
        assert data["court-monitor-commercial"]["command"]=="commercial.exe"
        cd.remove_pointing_to("commercial.exe",[config])
        assert json.loads(config.read_text())==initial
    finally:
        build_config.COMMERCIAL_BUILD=old
        importlib.reload(appctl)
        importlib.reload(cd)


def test_commercial_package_marker_and_legacy_startup_disabled(tmp_path,monkeypatch):
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    vid="0.70.0-b100"
    root=tmp_path/vid
    root.mkdir()
    exe=layout.exe_name(vid)
    (root/exe).write_bytes(b"MZ test")
    assert layout.make_manifest(root,"0.70.0",100,exe)["channel"]=="commercial-windows-x64"
    monkeypatch.setattr(layout,"versioned",lambda: True)
    def unexpected(*a,**kw):
        raise AssertionError("legacy repair/prune called")
    monkeypatch.setattr(layout,"repair_launcher",unexpected)
    monkeypatch.setattr(layout,"prune",unexpected)
    assert layout.startup_guard() is None
    assert updater.cleanup_old() is None


def test_installer_and_native_launcher_scope():
    root=Path(__file__).resolve().parents[1]
    installer=(root/"installer"/"CourtMonitor.iss").read_text()
    assert '#define MyAppRoot "CourtMonitor-commercial"' in installer
    assert '#define MyRunValue "CourtMonitorCommercial"' in installer
    assert 'function PrepareToInstall' in installer
    launcher=(root/"launcher"/"launcher.c").read_text()
    assert '#ifdef CM_COMMERCIAL' in launcher
    assert 'if (!allow_legacy_fallback())' in launcher
    assert 'allow_legacy_fallback() && vid[0]' in launcher


@pytest.fixture
def isolated_roots(tmp_path, monkeypatch):
    docs = tmp_path / "Documents"
    local = tmp_path / "Local"
    docs.mkdir()
    local.mkdir()
    monkeypatch.setattr(paths, "documents_dir", lambda: docs)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("COURTMON_HOME", raising=False)
    monkeypatch.delenv("COURTMON_COMMERCIAL_HOME", raising=False)
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    personal = docs / "Мониторинг дел"
    personal.mkdir()
    sentinel = personal / "court_monitor.db"
    sentinel.write_bytes(b"synthetic stable DB: never open or modify")
    return docs, local, personal, sentinel


def test_commercial_home_rejects_stable_overlap_before_creation(isolated_roots, monkeypatch):
    docs, local, personal, sentinel = isolated_roots
    for target in (personal, personal / "nested", docs, local / "CourtMonitor", local / "CourtMonitor-commercial"):
        monkeypatch.setenv("COURTMON_COMMERCIAL_HOME", str(target))
        with pytest.raises(paths.ProfilePathError):
            paths.app_dir()
        assert sentinel.read_bytes() == b"synthetic stable DB: never open or modify"
    assert not (personal / "nested").exists()
    assert not (local / "CourtMonitor").exists()
    assert not (local / "CourtMonitor-commercial").exists()


def test_commercial_home_rejects_legacy_custom_pointer_and_override(isolated_roots, monkeypatch, tmp_path):
    docs, local, personal, sentinel = isolated_roots
    legacy = local / "CourtMonitor"
    legacy.mkdir()
    custom = tmp_path / "legacy-custom"
    custom.mkdir()
    (legacy / "home.txt").write_text(str(custom), encoding="utf-8")
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME", str(custom))
    with pytest.raises(paths.ProfilePathError):
        paths.app_dir()
    legacy_override = tmp_path / "legacy-env"
    monkeypatch.setenv("COURTMON_HOME", str(legacy_override))
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME", str(legacy_override / "nested"))
    with pytest.raises(paths.ProfilePathError):
        paths.app_dir()
    assert not legacy_override.exists()


def test_commercial_home_rejects_directory_alias(isolated_roots):
    docs, local, personal, sentinel = isolated_roots
    alias = docs / "Мониторинг дел (CourtMonitor Commercial)"
    try:
        alias.symlink_to(personal, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlink unavailable")
    with pytest.raises(paths.ProfilePathError):
        paths.app_dir()
    alias.unlink()
    assert sentinel.read_bytes() == b"synthetic stable DB: never open or modify"


def test_commercial_home_rejects_shared_db_file(isolated_roots, fresh_selection):
    import os
    docs, local, personal, sentinel = isolated_roots
    alias = docs / "Мониторинг дел (CourtMonitor Commercial)"
    alias.mkdir()
    try:
        os.link(sentinel, alias / "court_monitor.db")
    except OSError:
        pytest.skip("hardlink unavailable")
    with pytest.raises(paths.ProfilePathError):
        paths.app_dir()
    with pytest.raises(paths.ProfilePathError):
        fresh_selection.resolve_home(gui_start=True)
    assert not fresh_selection.marker_directory().exists()
    (alias / "court_monitor.db").unlink()
    with pytest.raises(fresh_selection.ProfileSelectionError):
        paths.app_dir()
    assert not list(alias.iterdir())
    assert not fresh_selection.marker_directory().exists()
    assert not fresh_selection.legacy_pointer().exists()
    assert fresh_selection.resolve_home(gui_start=True) == alias
    assert paths.app_dir() == alias
    assert sentinel.read_bytes() == b"synthetic stable DB: never open or modify"


def test_invalid_commercial_home_pointer_never_falls_back_to_new_profile(isolated_roots, tmp_path):
    docs, local, personal, sentinel = isolated_roots
    own = local / "CourtMonitor-commercial"
    own.mkdir()
    marker = own / "home.txt"
    marker.write_text(str(tmp_path / "missing-workspace"), encoding="utf-8")
    with pytest.raises(paths.ProfilePathError):
        paths.app_dir()
    assert not (docs / "Мониторинг дел (CourtMonitor Commercial)").exists()
    marker.write_text(str(personal), encoding="utf-8")
    with pytest.raises(paths.ProfilePathError):
        paths.app_dir()


def test_commercial_pending_move_never_copies_deletes_or_replaces(isolated_roots, tmp_path, monkeypatch):
    docs, local, personal, sentinel = isolated_roots
    own = local / "CourtMonitor-commercial"
    own.mkdir()
    dst = tmp_path / "would-overwrite"
    marker = datamove.plan_file()
    marker.write_text(json.dumps({"from": str(personal), "to": str(dst)}), encoding="utf-8")
    before = marker.read_bytes()
    with pytest.raises(OSError):
        datamove.schedule(personal, dst)
    assert "не выполнен" in datamove.apply_pending()
    assert marker.read_bytes() == before and not dst.exists()
    assert sentinel.read_bytes() == b"synthetic stable DB: never open or modify"
