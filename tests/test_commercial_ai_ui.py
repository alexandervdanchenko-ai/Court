"""Offscreen confirmation and document selection, synthetic files only."""
from pathlib import Path
import pytest
from PySide6.QtWidgets import QApplication, QDialog, QCheckBox, QDialogButtonBox, QPlainTextEdit, QMessageBox
from PySide6.QtCore import Qt
from courtmon import ai, ai_policy as P, license as LIC, build_config
from courtmon.db import Database
from courtmon.ui_ai import AIDialog, _Runner


@pytest.fixture
def env(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(LIC, "_secure_account_token", lambda _: "synthetic-token")
    monkeypatch.setattr(LIC, "background_allowed", lambda _: True)
    cfg = {"provider":"custom", "base":"https://example.invalid/v1", "model":"test", "proxy":"", "key":"synthetic-key",
           "web":False, "context":100000}
    monkeypatch.setattr(ai, "settings", lambda _: dict(cfg))
    docs = tmp_path / "case"; docs.mkdir()
    (docs / "selected.txt").write_text("ONLY_SELECTED_TEXT", encoding="utf-8")
    (docs / "unselected.txt").write_text("PRIVATE_NOT_SELECTED", encoding="utf-8")
    (docs / "credentials.txt").write_text("SECRET_FILE", encoding="utf-8")
    db = Database(tmp_path / "synthetic.db")
    cid = db.save_case({"category":"Гражданское дело (ГПК РФ)","number":"SYNTHETIC_123", "client":"SYNTHETIC_CLIENT", "folder":str(docs), "monitored":1})
    db.set_setting("rep_name","REPHIDDEN")
    monkeypatch.setattr("courtmon.ui_ai.case_folder", lambda _: docs)
    # This fixture is about exact preview/gating. The real path policy is exercised separately in MCP tests.
    monkeypatch.setattr("courtmon.mcp_server._inside_case_folders", lambda db,p: p.name != "credentials.txt")
    yield app, db, cid, cfg
    db.conn.close()


def test_case_preview_default_deny_and_exact_payload(env, monkeypatch):
    app,db,cid,cfg = env
    dlg = AIDialog(db,cid)
    assert not dlg.include_metadata.isChecked()
    assert all(dlg.files.item(i).checkState()==Qt.Unchecked for i in range(dlg.files.count()))
    for i in range(dlg.files.count()):
        if Path(dlg.files.item(i).data(Qt.UserRole)).name == "selected.txt":
            dlg.files.item(i).setCheckState(Qt.Checked)
    captured = []
    previewed = []
    monkeypatch.setattr(_Runner,"run", lambda self,cfg,messages,grant: captured.append((messages,grant)))
    def consent_cancel(self):
        check = self.findChild(QCheckBox)
        assert not check.isChecked()
        assert not self.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).isEnabled()
        previewed.append(self.findChild(QPlainTextEdit).toPlainText())
        return QDialog.Rejected
    monkeypatch.setattr(QDialog,"exec",consent_cancel)
    dlg.run()
    assert not captured
    assert "ONLY_SELECTED_TEXT" in previewed[-1]
    assert all(s not in previewed[-1] for s in ("PRIVATE_NOT_SELECTED","SECRET_FILE","REPHIDDEN","SYNTHETIC_CLIENT","synthetic-key"))
    def consent_accept(self):
        self.findChild(QCheckBox).setChecked(True)
        assert self.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).isEnabled()
        previewed.append(self.findChild(QPlainTextEdit).toPlainText())
        return QDialog.Accepted
    monkeypatch.setattr(QDialog,"exec",consent_accept)
    dlg.run()
    assert len(captured)==1 and captured[0][1].scope=="case"
    assert previewed[-1]=="\n\n".join(m["role"]+":\n"+m["content"] for m in captured[0][0])
    dlg.close()


def test_case_secret_selection_denied_before_preview(env, monkeypatch):
    app,db,cid,cfg=env
    dlg=AIDialog(db,cid)
    for i in range(dlg.files.count()):
        if Path(dlg.files.item(i).data(Qt.UserRole)).name == "credentials.txt":
            dlg.files.item(i).setCheckState(Qt.Checked)
    warns=[]
    monkeypatch.setattr(QMessageBox,"warning",lambda *a: warns.append(a[-1]))
    monkeypatch.setattr(QDialog,"exec",lambda self: pytest.fail("no preview for forbidden file"))
    monkeypatch.setattr(_Runner,"run",lambda *a: pytest.fail("no sending"))
    dlg.run()
    assert warns
    dlg.close()
