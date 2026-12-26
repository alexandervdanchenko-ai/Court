"""Actual signed synthetic permit across KAD UI worker request boundaries.

No network, court, browser, real profile, credential or database is used.
"""
import base64
import hashlib
import json
import os
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from courtmon import db as DB, kad, kad_navigation as KN, license as lic, paths, secretstore, ui_check as UI, ui_jobs

NUMBER = "А40-123/2025"
URL = "https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget(); parent.show()
    database = DB.Database(tmp_path / "synthetic.db")
    monkeypatch.setattr(paths, "db_path", lambda: database.path)
    key = Ed25519PrivateKey.generate()
    now = [datetime(2026, 12, 26, 6)]
    monkeypatch.setattr(lic, "_utcnow", lambda: now[0])
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "DEFAULT_SERVER", "https://license.example.invalid")
    monkeypatch.setattr(lic, "SERVER_PUBLIC_KEY_PEM", key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(secretstore, "available", lambda: True)
    monkeypatch.setattr(secretstore, "_call", lambda operation, data:
                        b"fixture:" + data if operation == "CryptProtectData" else data[len(b"fixture:"):])
    database.set_setting(lic.SETTING_ACCOUNT_TOKEN, "A" * 43)
    database.set_setting(lic.SETTING_ACCOUNT_EMAIL, "synthetic@example.invalid")
    def renew():
        fmt = "%Y-%m-%d %H:%M:%S"
        payload = dict(format="courtmon-license/1", firm="fixture", install_id=lic.install_id(database),
                       tariff={"blocks": [], "seats": 1}, paid_until=(now[0]+timedelta(days=30)).strftime(fmt),
                       status="active", issued_at=now[0].strftime(fmt), nonce="0011223344556677",
                       lock_mode="hard", account_kind="personal",
                       session_tag=hashlib.sha256(lic._secure_account_token(database).encode()).hexdigest(),
                       lease_until=(now[0]+timedelta(minutes=1)).strftime(fmt))
        raw = json.dumps({"payload": payload, "sig": base64.b64encode(key.sign(lic.canonical(payload))).decode()})
        assert lic.apply_license(database, raw)[0]
        assert lic.background_allowed(database)
    def expire():
        now[0] += timedelta(minutes=2)
        assert not lic.background_allowed(database)
    renew()
    court=database.ensure_arb_court("Арбитражный суд города Москвы")
    cid=database.save_case(dict(number=NUMBER,category=KN.CATEGORY,court_id=court["id"],url="",monitored=0))
    state=SimpleNamespace(app=app,parent=parent,db=database,cid=cid,expire=expire,renew=renew,
                          search_started=threading.Event(),search_release=threading.Event(),
                          fetch_started=threading.Event(),fetch_release=threading.Event(),
                          calls=[],threads=[],prompts=[],messages=[],worker_done=threading.Event(),partial=False)
    def search(ticket):
        state.calls.append("search");state.search_started.set()
        assert state.search_release.wait(4)
        return KN.KS.CaseSearchResult("needs_confirmation" if state.partial else "match",
                                     (KN.KS.CaseSearchMatch(NUMBER, URL),), 1)
    def fetch(session,url,port,**kwargs):
        assert url==URL
        assert kwargs==dict(strict_identity=True,expected_number=NUMBER)
        state.calls.append("fetch");state.fetch_started.set()
        assert state.fetch_release.wait(4)
        state.calls.append("completed-fetch")
        return kad.ArbCard(url=url,card_id=url.split("/")[-1],number=NUMBER,numbers=[NUMBER],
                           instances=[dict(id="abc",source_id="abc",source_court=court["name"],instance="Первая инстанция")])
    monkeypatch.setattr(KN,"run_owned_search",search)
    monkeypatch.setattr(kad,"fetch_card",fetch)
    monkeypatch.setattr(QMessageBox,"question",lambda *a:state.prompts.append(a) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox,"warning",lambda *a:state.messages.append(a[-1]))
    monkeypatch.setattr(QMessageBox,"information",lambda *a:state.messages.append(a[-1]))
    original_start=ui_jobs.start
    def track(*args,**kwargs):
        thread=original_start(*args,**kwargs);state.threads.append(thread);return thread
    monkeypatch.setattr(ui_jobs,"start",track)
    def drain():
        for t in state.threads:
            t.join(5);assert not t.is_alive()
        deadline=time.monotonic()+3
        while ui_jobs.busy() and time.monotonic()<deadline:
            app.processEvents();time.sleep(.002)
        assert not ui_jobs.busy()
        app.processEvents()
    state.drain=drain
    def start():
        assert not UI.find_card_interactive(parent,database,cid)
        assert state.search_started.wait(3)
    state.start=start
    try:
        yield state
    finally:
        state.search_release.set();state.fetch_release.set()
        drain()
        assert not database.conn.execute("SELECT 1 FROM personal_active_ops").fetchone()
        parent.close();app.processEvents();database.conn.close()


def test_expiry_between_search_and_card(lab):
    lab.start();lab.expire();lab.fetch_release.set();lab.search_release.set()
    lab.drain()
    assert lab.calls==["search"]
    assert not lab.prompts and lab.db.case(lab.cid)["url"]==""


def test_cancel_between_search_and_card(lab):
    lab.start();lab.parent.findChild(UI._KadRead).reject()
    lab.fetch_release.set();lab.search_release.set();lab.drain()
    assert lab.calls==["search"]
    assert not lab.prompts and lab.db.case(lab.cid)["url"]==""


def test_inflight_fetch_finishes_but_expired_result_cannot_bind_after_renewal(lab):
    lab.start();lab.search_release.set()
    assert lab.fetch_started.wait(3)
    lab.expire();lab.fetch_release.set()
    for t in lab.threads:
        t.join(5);assert not t.is_alive()
    # Renewal before queued GUI result delivery must not revive the stale result.
    lab.renew();lab.drain()
    assert lab.calls==["search","fetch","completed-fetch"]
    assert not lab.prompts and lab.db.case(lab.cid)["url"]==""


@pytest.mark.parametrize("partial",[False,True])
def test_valid_full_and_short_number(lab,partial):
    lab.partial=partial
    if partial:lab.db.update_case_fields(lab.cid,number="А40-123/25")
    lab.start();lab.search_release.set();lab.fetch_release.set();lab.drain()
    assert lab.calls==["search","fetch","completed-fetch"]
    assert lab.prompts and lab.db.case(lab.cid)["url"]==URL
    assert lab.db.case(lab.cid)["number"]==NUMBER


def test_personal_edition_not_blocked_by_commercial_expiry(lab,monkeypatch):
    monkeypatch.setattr(lic,"COMMERCIAL_BUILD",False)
    lab.start();lab.search_release.set();lab.fetch_release.set();lab.drain()
    assert lab.calls==["search","fetch","completed-fetch"]
    assert lab.db.case(lab.cid)["url"]==URL

def test_replaced_lease_during_search_cannot_admit_card(lab):
    lab.start();lab.expire();lab.renew()
    lab.fetch_release.set();lab.search_release.set();lab.drain()
    assert lab.calls==["search"]
    assert not lab.prompts and lab.db.case(lab.cid)["url"]==""


def test_replaced_lease_after_completed_worker_cannot_deliver(lab):
    lab.start();lab.search_release.set();lab.fetch_release.set()
    for t in lab.threads:
        t.join(5);assert not t.is_alive()
    lab.expire();lab.renew();lab.drain()
    assert lab.calls==["search","fetch","completed-fetch"]
    assert not lab.prompts and lab.db.case(lab.cid)["url"]==""


def test_replaced_lease_during_confirm_cannot_write(lab,monkeypatch):
    def confirm(*args):
        lab.prompts.append(args)
        lab.expire();lab.renew()
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox,"question",confirm)
    lab.start();lab.search_release.set();lab.fetch_release.set();lab.drain()
    assert lab.calls==["search","fetch","completed-fetch"]
    assert len(lab.prompts)==1 and lab.db.case(lab.cid)["url"]==""

def test_expired_operation_can_retry_only_as_new_read(lab):
    lab.start();lab.expire();lab.fetch_release.set();lab.search_release.set();lab.drain()
    assert lab.calls==["search"] and not lab.prompts
    lab.renew()
    lab.search_started.clear();lab.fetch_started.clear()
    lab.start();lab.drain()
    assert lab.calls==["search","search","fetch","completed-fetch"]
    assert len(lab.prompts)==1 and lab.db.case(lab.cid)["url"]==URL
