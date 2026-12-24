"""Offline/local support before login: exact preview, explicit save, no auth bypass."""
import json
from dataclasses import replace
from unittest.mock import patch
import pytest

from courtmon import license as lic, personal_diagnostics as diag
from courtmon.ui_personal_diagnostics import SupportReportDialog
from courtmon.db import Database
from PySide6.QtWidgets import QApplication


EVENTS = [{"component": "login", "code": "network_unavailable", "count": 2}]


def local():
    return diag.prepare_local(EVENTS, version="0.69.3", build=211, os_family="windows", os_build="10.0.26100")


@pytest.fixture
def app_db(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    db = Database(tmp_path / "synthetic.sqlite")
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "_secure_account_token", lambda _: "")
    monkeypatch.setattr(lic, "_account_post", lambda *a: pytest.fail("No network or ticket issuance"))
    monkeypatch.setattr(lic, "install_id", lambda *a: pytest.fail("No install identifier for local report"))
    yield app, db
    db.conn.close()


def test_local_preview_never_reads_auth_or_network_and_rejects_submission(app_db, monkeypatch):
    app, db = app_db
    monkeypatch.setattr(lic, "_secure_account_token", lambda *a: pytest.fail("No account access"))
    preview = local()
    body = json.loads(preview.text)
    assert set(body) == {"format", "submitted", "app_version", "build", "os", "os_build", "events"}
    assert body["format"] == diag.LOCAL_FORMAT and body["submitted"] is False
    assert body["events"] == EVENTS
    assert diag.local_bytes(preview) == preview.text.encode("utf-8")
    with pytest.raises(ValueError):
        diag.submit(db, preview, True)
    with pytest.raises(ValueError):
        diag.email_envelope(db, preview, True)


def test_local_preview_rejects_raw_fields_wrong_types_and_forged_bytes(app_db):
    with pytest.raises(ValueError):
        diag.prepare_local([{"component": "login", "code": "network_unavailable",
                            "count": 1, "raw": "C:/users/fixture/cases"}])
    preview = local()
    for mutation in ({"submitted": True}, {"token": "synthetic-not-allowed"},
                     {"os_build": "private-machine-name"}, {"events": [{"component": "real-case", "code": "unknown", "count": 1}]}):
        body = json.loads(preview.text)
        body.update(mutation)
        with pytest.raises(ValueError):
            diag.local_bytes(replace(preview, text=json.dumps(body)))
    with pytest.raises(ValueError):
        diag.local_bytes(replace(preview, text=preview.text.replace('"submitted": false', '"submitted": false, "submitted": false')))
    with pytest.raises(ValueError):
        diag.local_bytes(diag.Preview(preview.text, "synthetic", "synthetic"))


def test_no_account_ui_explicit_save_preview_exact_and_no_server(app_db, tmp_path, monkeypatch):
    app, db = app_db
    dlg = SupportReportDialog(db)
    dlg.prepare_report()
    assert isinstance(dlg.preview, diag.LocalPreview)
    assert dlg.save_local_button.isEnabled() and not dlg.send_button.isEnabled()
    assert not dlg.mail_button.isEnabled() and not dlg.consent.isEnabled()
    assert dlg.send_button.isHidden() and dlg.mail_button.isHidden() and dlg.consent.isHidden()
    dlg.consent.setChecked(True)  # direct manipulation cannot bypass type guard
    dlg._start(False)
    dlg._start(True)
    assert dlg.worker is None
    target = tmp_path / "chosen-local.json"
    assert not target.exists()
    monkeypatch.setattr("courtmon.ui_personal_diagnostics.QFileDialog.getSaveFileName", lambda *a: (str(target), "JSON"))
    dlg.save_local_button.click()
    assert target.read_bytes() == dlg.payload.toPlainText().encode("utf-8")
    body = json.loads(target.read_text())
    assert body["submitted"] is False and "ticket" not in body
    assert "не отправлялся" in dlg.status.text()
    dlg.close()


def test_local_explicit_save_cancel_and_change_invalidates(app_db, tmp_path, monkeypatch):
    app, db = app_db
    dlg = SupportReportDialog(db)
    dlg.local_prepare_button.click()
    assert isinstance(dlg.preview, diag.LocalPreview)
    monkeypatch.setattr("courtmon.ui_personal_diagnostics.QFileDialog.getSaveFileName", lambda *a: ("", ""))
    dlg.save_local_button.click()
    assert "не сохранён" in dlg.status.text()
    assert not any(tmp_path.glob("*.json"))
    dlg.count.setValue(3)
    assert dlg.preview is None and not dlg.save_local_button.isEnabled()
    dlg.close()


def test_signed_in_user_can_choose_local_without_ticket_or_session_changes(app_db, monkeypatch):
    app, db = app_db
    monkeypatch.setattr(lic, "_secure_account_token", lambda _: "a"*43)
    monkeypatch.setattr(lic, "install_id", lambda _: "synthetic1234")
    dlg = SupportReportDialog(db)
    dlg.prepare_report()
    assert isinstance(dlg.preview, diag.Preview)
    dlg.consent.setChecked(True)
    assert dlg.send_button.isEnabled()
    dlg.local_prepare_button.click()
    assert isinstance(dlg.preview, diag.LocalPreview)
    assert not dlg.consent.isChecked() and not dlg.send_button.isEnabled()
    assert not dlg.mail_button.isEnabled() and dlg.save_local_button.isEnabled()
    assert "a"*43 not in dlg.preview.text and "synthetic1234" not in dlg.preview.text
    dlg.close()


def test_native_dialog_actions_reachable_in_narrow_layout(app_db):
    app, db = app_db
    dlg = SupportReportDialog(db)
    dlg.show()
    dlg.resize(480, 500)
    app.processEvents()
    dlg.local_prepare_button.click()
    app.processEvents()
    for widget in (dlg.save_local_button, dlg.close_button):
        assert widget.isVisible()
        bounds = widget.mapTo(dlg, widget.rect().bottomRight())
        assert bounds.x() <= dlg.width() and bounds.y() <= dlg.height()
    dlg.close()
