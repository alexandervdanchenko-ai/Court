"""Non-KAD modeless remote case admission plus prefill and local-edit regression."""
import base64
import hashlib
import json
import os
from datetime import datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox
from courtmon import gas, license as LIC, maintenance, secretstore, sudrf
from courtmon import ui_case_dialog as UI
from courtmon.db import Database

URL = "https://fixture-invalid.sudrf.ru/modules.php?name=sud_delo&srv_num=1&name_op=case&case_id=9999999999"
NUMBER = "2-999999/2099"
COURT = "Учебный районный суд"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def scenario(tmp_path, monkeypatch, app):
    db = Database(tmp_path / "synthetic.db")
    key = Ed25519PrivateKey.generate()
    now = [datetime(2026, 12, 26, 6)]
    monkeypatch.setattr(LIC, "_utcnow", lambda: now[0])
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(LIC, "DEFAULT_SERVER", "https://license.example.invalid")
    monkeypatch.setattr(LIC, "SERVER_PUBLIC_KEY_PEM", key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(secretstore, "available", lambda: True)
    monkeypatch.setattr(secretstore, "_call", lambda operation, data:
                        b"fixture:" + data if operation == "CryptProtectData" else data[len(b"fixture:"):])
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    db.set_setting(LIC.SETTING_ACCOUNT_TOKEN, "A" * 43)
    db.set_setting(LIC.SETTING_ACCOUNT_EMAIL, "synthetic@example.invalid")
    calls = []
    monkeypatch.setattr(UI._Fetcher, "run", lambda worker, *args: calls.append((worker, args)))

    def renew():
        fmt = "%Y-%m-%d %H:%M:%S"
        payload = dict(format="courtmon-license/1", firm="fixture", install_id=LIC.install_id(db),
                       tariff={"blocks": [], "seats": 1}, paid_until=(now[0] + timedelta(days=30)).strftime(fmt),
                       status="active", issued_at=now[0].strftime(fmt), nonce="0011223344556677",
                       lock_mode="hard", account_kind="personal",
                       session_tag=hashlib.sha256(LIC._secure_account_token(db).encode()).hexdigest(),
                       lease_until=(now[0] + timedelta(minutes=1)).strftime(fmt))
        raw = json.dumps({"payload": payload, "sig": base64.b64encode(key.sign(LIC.canonical(payload))).decode()})
        assert LIC.apply_license(db, raw)[0] and LIC.background_allowed(db)

    def expire():
        now[0] += timedelta(minutes=2)
        assert not LIC.background_allowed(db)

    def count_courts():
        return db.conn.execute("SELECT count(*) FROM courts WHERE name=? AND platform='sudrf'", (COURT,)).fetchone()[0]

    def count_cases():
        return db.conn.execute("SELECT count(*) FROM cases").fetchone()[0]

    def active_count():
        return db.conn.execute("SELECT count(*) FROM personal_active_ops").fetchone()[0]

    dialogs = []
    def make_dialog(**kwargs):
        dialog = UI.CaseDialog(db, **kwargs)
        dialogs.append(dialog)
        return dialog

    renew()
    dialog = make_dialog()
    dialog.show()
    app.processEvents()
    dialog.url.setText(URL)
    dialog.number.setText(NUMBER)
    card = sudrf.CaseCard(url=URL, number=NUMBER, court_name=COURT, info={"Судья": "Тестовый судья"})
    assert not count_courts() and not count_cases()
    from types import SimpleNamespace
    state = SimpleNamespace(db=db, dialog=dialog, card=card, expire=expire, renew=renew, calls=calls,
                            make_dialog=make_dialog, count_courts=count_courts,
                            count_cases=count_cases, active=active_count)
    try:
        yield state
    finally:
        for dlg in dialogs:
            dlg.close()
        app.processEvents()
        assert active_count() == 0
        db.conn.close()


def start(s):
    n = len(s.calls)
    s.dialog.fetch()
    assert len(s.calls) == n + 1 and not s.dialog.fetch_btn.isEnabled()


def test_expired_worker_result_never_writes_or_mutates(scenario):
    s = scenario
    start(s)
    before = s.dialog._kad_form()
    s.expire()
    s.dialog._fetched(s.card, "")
    assert not s.count_courts() and s.dialog._kad_form() == before
    assert not getattr(s.dialog, "_remote_autofilled", False)
    assert s.dialog.fetch_btn.isEnabled()


def test_expiry_during_read_only_court_lookup(scenario, monkeypatch):
    s = scenario
    start(s)
    original = s.db.court_by_host
    def expire_after_lookup(host):
        known = original(host)
        s.expire()
        return known
    monkeypatch.setattr(s.db, "court_by_host", expire_after_lookup)
    before = s.dialog._kad_form()
    s.dialog._fetched(s.card, "")
    assert not s.count_courts() and s.dialog._kad_form() == before


def test_maintenance_after_lookup_denies_admission(scenario, monkeypatch):
    s = scenario
    start(s)
    original = s.db.court_by_host
    pending = [False]
    monkeypatch.setattr(maintenance, "pending", lambda db: pending[0])
    def switch_after_lookup(host):
        known = original(host)
        pending[0] = True
        return known
    monkeypatch.setattr(s.db, "court_by_host", switch_after_lookup)
    before = s.dialog._kad_form()
    s.dialog._fetched(s.card, "")
    assert not s.count_courts() and s.dialog._kad_form() == before


def test_form_changes_and_hidden_results_are_stale(scenario, monkeypatch):
    s = scenario
    start(s)
    original = s.db.court_by_host
    def change_after_lookup(host):
        known = original(host)
        s.dialog.uid.setText("изменено")
        return known
    with monkeypatch.context() as m:
        m.setattr(s.db, "court_by_host", change_after_lookup)
        s.dialog._fetched(s.card, "")
    assert not s.count_courts() and s.dialog.uid.text() == "изменено"
    s.dialog.uid.clear()
    start(s)
    s.dialog.hide()
    s.dialog._fetched(s.card, "")
    assert not s.count_courts()


def test_remote_result_and_save_retry_after_renewal(scenario, monkeypatch):
    s = scenario
    start(s)
    s.expire()
    s.dialog._fetched(s.card, "")
    assert not s.count_courts()
    s.renew()
    start(s)
    original = s.db.ensure_court
    during_catalogue = []
    def ensure(*args):
        during_catalogue.append(s.active())
        return original(*args)
    monkeypatch.setattr(s.db, "ensure_court", ensure)
    s.dialog._fetched(s.card, "")
    assert s.count_courts() == 1 and during_catalogue == [1] and s.active() == 0
    accepted = []
    s.dialog.accepted.connect(lambda: accepted.append((s.active(), s.db.save_case(s.dialog.result_data))))
    s.expire()
    s.dialog._accept()
    assert not accepted and not s.count_cases() and s.dialog.isVisible()
    s.renew()
    s.dialog._accept()
    assert len(accepted) == 1 and accepted[0][0] == 1 and s.count_cases() == 1 and s.active() == 0


def test_expiry_during_save_read_before_actual_commit(scenario, monkeypatch):
    s = scenario
    start(s)
    s.dialog._fetched(s.card, "")
    original = s.db.court
    def expire_after_read(court_id):
        row = original(court_id)
        s.expire()
        return row
    monkeypatch.setattr(s.db, "court", expire_after_read)
    s.dialog.accepted.connect(lambda: s.db.save_case(s.dialog.result_data))
    s.dialog._accept()
    assert not s.count_cases() and s.dialog.isVisible()


def test_expiry_before_non_kad_dispatch(scenario, monkeypatch):
    s = scenario
    def port_of(db):
        s.expire()
        return 9222
    monkeypatch.setattr(gas, "port_of", port_of)
    s.dialog.fetch()
    assert not s.calls and s.dialog.fetch_btn.isEnabled()
    assert s.dialog._remote_fetch_state is None


def test_manual_local_save_still_allowed(scenario):
    s = scenario
    court = s.db.ensure_court(URL, s.card)
    s.dialog.court.addItem(court["name"], court["id"])
    s.dialog.court.setCurrentIndex(s.dialog.court.findData(court["id"]))
    s.dialog.url.clear()
    s.dialog.number.setText("Учебное локальное дело")
    admissions = []
    s.dialog.accepted.connect(lambda: admissions.append((s.active(), s.db.save_case(s.dialog.result_data))))
    s.expire()
    s.dialog._accept()
    assert s.count_cases() == 1 and admissions[0][0] == 0


def test_normal_search_prefill_fetches_once_when_visible_and_saves(scenario, app):
    s = scenario
    modeless = s.make_dialog(prefill={"url": URL, "number": NUMBER})
    assert not s.calls
    modeless.show()
    app.processEvents()
    assert len(s.calls) == 1 and s.calls[0][0] is modeless.fetcher
    modeless._fetched(s.card, "")
    assert s.count_courts() == 1
    modeless.accepted.connect(lambda: s.db.save_case(modeless.result_data))
    modeless._accept()
    assert s.count_cases() == 1


def test_expired_search_prefill_no_dispatch_or_save(scenario, app):
    s = scenario
    court = s.db.ensure_court(URL, s.card)
    s.expire()
    modeless = s.make_dialog(prefill={"url": URL, "number": NUMBER, "court_id": court["id"]})
    modeless.show()
    app.processEvents()
    assert not s.calls
    modeless.accepted.connect(lambda: s.db.save_case(modeless.result_data))
    modeless._accept()
    assert not s.count_cases() and modeless.isVisible()


@pytest.mark.parametrize("expired", [False, True])
def test_verified_highcourt_prefill_keeps_existing_no_fetch_contract(scenario, app, expired):
    s = scenario
    court = s.db.conn.execute("SELECT id FROM courts WHERE platform='vsrf' LIMIT 1").fetchone()
    number = "999-КГ99-99999"
    url = "https://vsrf.ru/lk/practice/claims/synthetic-only"
    card = sudrf.CaseCard(url=url, number=number, info={"Судья": "Учебный судья"})
    if expired:
        s.expire()
    modeless = s.make_dialog(prefill={"url": url, "number": number, "court_id": court[0],
                                     "verified_highcourt_card": card})
    assert not s.calls
    modeless.show()
    app.processEvents()
    assert not s.calls
    assert modeless.judge.text() == ("" if expired else "Учебный судья")
    modeless.accepted.connect(lambda: s.db.save_case(modeless.result_data))
    modeless._accept()
    assert s.count_cases() == (0 if expired else 1)


def test_personal_edition_remote_result_and_save_unchanged(scenario, monkeypatch):
    s = scenario
    s.expire()
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", False)
    start(s)
    s.dialog._fetched(s.card, "")
    assert s.count_courts() == 1
    admissions = []
    s.dialog.accepted.connect(lambda: admissions.append((s.active(), s.db.save_case(s.dialog.result_data))))
    s.dialog._accept()
    assert s.count_cases() == 1 and admissions[0][0] == 0

def test_escaped_composite_sudrf_dialog_fetch_canonicalizes_actual_dispatch(scenario):
    s = scenario
    canonical = URL + "&case_uid=aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee&delo_id=1540005"
    escaped = canonical.replace("&", "&amp;")
    assert sudrf.canonical_card_url(escaped) == canonical
    s.dialog.url.setText(escaped)
    start(s)  # worker replaced by fixture; never a network request
    dispatched = s.calls[-1][1][0]
    assert dispatched == canonical
    assert "case_id=9999999999" in dispatched and "case_uid=aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee" in dispatched
    s.dialog._fetched(None, "synthetic cancelled request")
    assert s.count_cases() == 0


def test_escaped_composite_sudrf_dialog_manual_save_canonicalizes_persisted_url(scenario):
    s = scenario
    canonical = URL + "&case_uid=aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee&delo_id=1540005"
    card = sudrf.CaseCard(url=canonical, number=NUMBER, court_name=COURT, info={})
    court = s.db.ensure_court(canonical, card)
    s.dialog.court.addItem(court["name"], court["id"])
    s.dialog.court.setCurrentIndex(s.dialog.court.findData(court["id"]))
    s.dialog.url.setText(canonical.replace("&", "&amp;"))
    s.dialog.number.setText(NUMBER)
    saved = []
    s.dialog.accepted.connect(lambda: saved.append(s.db.save_case(s.dialog.result_data)))
    s.dialog._accept()
    assert len(saved) == 1
    row = s.db.case(saved[0])
    assert row["url"] == canonical
    assert "case_id=9999999999" in row["url"] and "case_uid=aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee" in row["url"]
