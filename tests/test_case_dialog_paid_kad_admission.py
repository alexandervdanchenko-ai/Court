"""Modeless KAD result and save admission: real SQLite, signed fictional lease, no network."""
import base64
import hashlib
import json
import os
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox
from courtmon import gas, kad, kad_autofill as KA, license as LIC, maintenance, secretstore
from courtmon import ui_case_dialog as UI
from courtmon.db import Database

URL = "https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"
NUMBER = "А50-999999/2099"
COURT = "Арбитражный суд Учебной области"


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

    def renew():
        fmt = "%Y-%m-%d %H:%M:%S"
        payload = dict(format="courtmon-license/1", firm="fixture", install_id=LIC.install_id(db),
                       tariff={"blocks": [], "seats": 1},
                       paid_until=(now[0] + timedelta(days=30)).strftime(fmt),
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
        return db.conn.execute("SELECT count(*) FROM courts WHERE name=? AND platform='kad'", (COURT,)).fetchone()[0]

    def count_cases():
        return db.conn.execute("SELECT count(*) FROM cases").fetchone()[0]

    def active_count():
        return db.conn.execute("SELECT count(*) FROM personal_active_ops").fetchone()[0]

    renew()
    dialog = UI.CaseDialog(db)
    monkeypatch.setattr(dialog.fetcher, "run", Mock())
    dialog.show()
    app.processEvents()
    dialog.url.setText(URL)
    dialog.number.setText(NUMBER)
    dialog._kad_fetch_state = dialog._kad_form()
    card = kad.ArbCard(url=URL, card_id=URL.rsplit("/", 1)[1], number=NUMBER,
                       numbers=[NUMBER], court=COURT, stage="Первая инстанция",
                       instances=[dict(id="abc", source_id="abc", source_court=COURT,
                                       instance="Первая инстанция")])
    assert not count_courts() and not count_cases()
    from types import SimpleNamespace
    state = SimpleNamespace(db=db, dialog=dialog, card=card, expire=expire, renew=renew,
                            count_courts=count_courts, count_cases=count_cases, active=active_count)
    try:
        yield state
    finally:
        dialog.close()
        app.processEvents()
        assert active_count() == 0
        db.conn.close()


def test_expiry_between_verified_parse_and_gui_write(scenario, monkeypatch):
    s = scenario
    before = s.dialog._kad_form()
    original = KA.form_fields

    def expire_after_parse(*args, **kwargs):
        fields = original(*args, **kwargs)
        assert fields.court == COURT
        s.expire()
        return fields

    monkeypatch.setattr(KA, "form_fields", expire_after_parse)
    s.dialog._fetched(s.card, "")
    assert not s.count_courts()
    assert s.dialog._kad_form() == before
    assert not getattr(s.dialog, "_kad_autofill_url", "")
    assert not LIC.background_allowed(s.db)


def test_form_changes_while_result_is_validated(scenario, monkeypatch):
    s = scenario
    original = KA.form_fields

    def change_after_parse(*args, **kwargs):
        fields = original(*args, **kwargs)
        s.dialog.uid.setText("изменено")
        return fields

    monkeypatch.setattr(KA, "form_fields", change_after_parse)
    s.dialog._fetched(s.card, "")
    assert not s.count_courts()
    assert s.dialog.uid.text() == "изменено"
    assert not getattr(s.dialog, "_kad_autofill_url", "")


def test_maintenance_between_verified_parse_and_gui_write(scenario, monkeypatch):
    s = scenario
    original = KA.form_fields
    pending = [False]
    monkeypatch.setattr(maintenance, "pending", lambda db: pending[0])

    def switch_after_parse(*args, **kwargs):
        fields = original(*args, **kwargs)
        pending[0] = True
        return fields

    monkeypatch.setattr(KA, "form_fields", switch_after_parse)
    before = s.dialog._kad_form()
    s.dialog._fetched(s.card, "")
    assert not s.count_courts() and s.dialog._kad_form() == before


def test_remote_save_expiry_then_explicit_renewed_save(scenario, monkeypatch):
    s = scenario
    original = s.db.ensure_arb_court
    during_catalogue = []
    def ensure(name):
        during_catalogue.append(s.active())
        return original(name)
    monkeypatch.setattr(s.db, "ensure_arb_court", ensure)
    s.dialog._fetched(s.card, "")
    assert s.count_courts() == 1 and during_catalogue == [1] and s.active() == 0
    accepted = []
    s.dialog.accepted.connect(lambda: accepted.append((s.active(), s.db.save_case(s.dialog.result_data))))
    s.expire()
    s.dialog._accept()
    assert not accepted and not s.count_cases() and s.dialog.isVisible()
    assert not hasattr(s.dialog, "result_data")
    s.renew()
    s.dialog._accept()
    assert len(accepted) == 1 and accepted[0][0] == 1 and s.count_cases() == 1 and s.active() == 0


def test_expiry_during_save_validation_before_modeless_commit(scenario, monkeypatch):
    s = scenario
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


def test_expiry_before_kad_fetch_dispatch(scenario, monkeypatch):
    s = scenario
    def port_of(db):
        s.expire()
        return 9222
    monkeypatch.setattr(gas, "port_of", port_of)
    s.dialog.fetch()
    assert not s.dialog.fetcher.run.called
    assert s.dialog.fetch_btn.isEnabled() and s.dialog._kad_fetch_state is None


def test_local_manual_save_is_not_a_paid_kad_operation(scenario):
    s = scenario
    # Fictional local user explicitly selects a known court, without a remote result.
    court = s.db.ensure_arb_court(COURT)
    s.dialog.court.addItem(court["name"], court["id"])
    s.dialog.court.setCurrentIndex(s.dialog.court.findData(court["id"]))
    s.dialog.url.clear()
    s.dialog.number.setText("Учебное локальное дело")
    s.dialog._kad_fetch_state = None
    admissions = []
    s.dialog.accepted.connect(lambda: admissions.append((s.active(), s.db.save_case(s.dialog.result_data))))
    s.expire()
    s.dialog._accept()
    assert s.count_cases() == 1 and admissions[0][0] == 0


def test_remote_number_link_only_has_paid_save_lineage(scenario):
    s = scenario
    court = s.db.ensure_arb_court(COURT)
    s.dialog.court.addItem(court["name"], court["id"])
    s.dialog.court.setCurrentIndex(s.dialog.court.findData(court["id"]))
    s.dialog._kad_expected_number = (URL, NUMBER)
    s.dialog.accepted.connect(lambda: s.db.save_case(s.dialog.result_data))
    s.expire()
    s.dialog._accept()
    assert not s.count_cases() and s.dialog.isVisible()


def test_personal_edition_remote_result_and_save_unchanged(scenario, monkeypatch):
    s = scenario
    s.expire()
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", False)
    s.dialog._fetched(s.card, "")
    assert s.count_courts() == 1
    admissions = []
    s.dialog.accepted.connect(lambda: admissions.append((s.active(), s.db.save_case(s.dialog.result_data))))
    s.dialog._accept()
    assert s.count_cases() == 1 and admissions[0][0] == 0



def test_search_prefilled_kad_save_denied_before_card_fetch(scenario, monkeypatch, app):
    s = scenario
    court = s.db.ensure_arb_court(COURT)
    prefill = {"url": URL, "number": NUMBER, "court_id": court["id"]}
    modeless = UI.CaseDialog(s.db, prefill=prefill)
    monkeypatch.setattr(modeless.fetcher, "run", Mock())
    modeless.accepted.connect(lambda: s.db.save_case(modeless.result_data))
    try:
        s.expire()
        modeless.show()
        app.processEvents()
        assert not modeless.fetcher.run.called
        modeless._accept()
        assert not s.count_cases() and modeless.isVisible()
    finally:
        modeless.close()
        app.processEvents()
