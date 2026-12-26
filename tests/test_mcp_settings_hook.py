"""Synthetic tests: no client login, config mutation or real profile."""
from pathlib import Path
from unittest.mock import Mock
from courtmon import layout, product_scope
from courtmon import mcp_launcher_preview as LP

def test_launcher_only_existing_versioned_commercial_root(tmp_path, monkeypatch):
    root=tmp_path/"commercial fixture"
    root.mkdir()
    launcher=root/layout.LAUNCHER_NAME
    launcher.write_bytes(b"synthetic launcher placeholder")
    monkeypatch.setattr(product_scope,"commercial",lambda:True)
    monkeypatch.setattr(layout,"versioned",lambda:True)
    monkeypatch.setattr(layout,"version_root",lambda:root)
    monkeypatch.setattr(product_scope,"is_own_root",lambda p:p==root)
    monkeypatch.setattr(layout,"launcher_path",lambda:launcher)
    assert LP.installed_commercial_launcher()==launcher
    monkeypatch.setattr(layout,"versioned",lambda:False)
    assert LP.installed_commercial_launcher() is None
    monkeypatch.setattr(layout,"versioned",lambda:True)
    monkeypatch.setattr(product_scope,"is_own_root",lambda p:False)
    assert LP.installed_commercial_launcher() is None
    monkeypatch.setattr(product_scope,"is_own_root",lambda p:True)
    monkeypatch.setattr(layout,"launcher_path",lambda:tmp_path/"other.exe")
    assert LP.installed_commercial_launcher() is None
    monkeypatch.setattr(layout,"launcher_path",lambda:launcher)
    launcher.unlink()
    assert LP.installed_commercial_launcher() is None

def test_hook_preview_no_policy_setting_changes(monkeypatch):
    from courtmon import ui_settings, ui_ai_connections
    target=Mock()
    dialog=Mock()
    factory=Mock(return_value=dialog)
    monkeypatch.setattr(ui_ai_connections,"AIConnectionsDialog",factory)
    monkeypatch.setattr(product_scope,"commercial",lambda:True)
    monkeypatch.setattr(LP,"installed_commercial_launcher",lambda:None)
    ui_settings.SettingsTab._open_ai_connections(target)
    factory.assert_called_once_with(None,launcher_verified=False,parent=target)
    dialog.exec.assert_called_once()
    target.db.set_setting.assert_not_called()
    factory.reset_mock()
    fixture=Path("fixture.exe")
    monkeypatch.setattr(LP,"installed_commercial_launcher",lambda:fixture)
    ui_settings.SettingsTab._open_ai_connections(target)
    factory.assert_called_once_with(str(fixture),launcher_verified=True,parent=target)
    factory.reset_mock()
    monkeypatch.setattr(product_scope,"commercial",lambda:False)
    ui_settings.SettingsTab._open_ai_connections(target)
    factory.assert_not_called()

def test_settings_hook_wiring_and_legacy_policy_preserved():
    import inspect
    from courtmon import ui_settings
    source=inspect.getsource(ui_settings.SettingsTab.__init__)
    assert 'aiConnectionsButton' in source
    assert 'ai_connections.clicked.connect(self._open_ai_connections)' in source
    assert 'mcp_save.clicked.connect(self._apply_mcp_policy)' in source
    assert 'b_on.clicked.connect(self.claude_connect)' in source
    assert 'b_off.clicked.connect(self.claude_disconnect)' in source
    assert 'MP.set_policy(self.db,"off",False)' in inspect.getsource(ui_settings.SettingsTab.claude_disconnect)
