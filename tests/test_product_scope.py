"""Edition-specific installation, data, autostart, MCP and local IPC namespaces."""
import importlib
import json
from pathlib import Path

import pytest

from courtmon import build_config, product_scope as scope, paths, layout, datamove, docsearch, updater


def test_isolated_default_and_environment(tmp_path, monkeypatch):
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
    assert paths.app_dir()==docs/"Мониторинг дел (CourtMonitor Commercial)"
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
