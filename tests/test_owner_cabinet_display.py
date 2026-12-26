"""Native UI accepts authenticated owner projection without extending permits."""
import base64
from datetime import datetime, timedelta
import hashlib
import json
import os
import time
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from courtmon import license as lic, secretstore
from courtmon import desktop_entitlement_display as display
from courtmon.db import Database
from courtmon.personal_cabinet import cabinet_snapshot
from courtmon.ui_cabinet_layout import CabinetOverview


def test_owner_display_and_stale_timer_preserve_signed_access(tmp_path, monkeypatch):
    app=QApplication.instance() or QApplication([])
    now=datetime(2027,1,1,12)
    key=Ed25519PrivateKey.generate()
    monkeypatch.setattr(lic, "_utcnow", lambda: now)
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "SERVER_PUBLIC_KEY_PEM", key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(secretstore, "available", lambda: True)
    monkeypatch.setattr(secretstore, "_call", lambda action,data:
                        b"fixture:"+data if action=="CryptProtectData" else data[len(b"fixture:"):])
    monkeypatch.setattr(display, "_record", None)
    db=Database(tmp_path/"owner-display.db")
    view=CabinetOverview()
    try:
        db.set_setting(lic.SETTING_ACCOUNT_TOKEN, "A"*43)
        db.set_setting(lic.SETTING_ACCOUNT_EMAIL, "synthetic@example.invalid")
        token=lic._secure_account_token(db)
        fmt="%Y-%m-%d %H:%M:%S"
        end=(now+timedelta(hours=72)).strftime(fmt)
        p=dict(format="courtmon-license/1", firm="fixture", install_id=lic.install_id(db),
               tariff={"blocks":[],"seats":1,"period_days":30}, paid_until=end, status="active",
               issued_at=now.strftime(fmt), nonce="0011223344556677", lock_mode="hard",
               account_kind="personal", session_tag=hashlib.sha256(token.encode()).hexdigest(),
               lease_until=end)
        blob=json.dumps({"payload":p,"sig":base64.b64encode(key.sign(lic.canonical(p))).decode()})
        projection={"phase":"complimentary","trial_until":"2027-01-08T12:00:00Z",
                    "effective_until":None,"observed_at":"2027-01-01T12:00:00Z"}
        response={"state":"active","license":blob,"display_entitlement":projection}
        assert lic._apply_desktop_state(db,response,token)[0]
        before=lic._evaluate(db)
        assert not before[0] and before[2]==p
        snap=cabinet_snapshot(db)
        assert snap.complimentary and snap.paid==snap.lease and snap.phase_ttl_ms>0
        view.set_snapshot(snap)
        view.show()
        app.processEvents()
        assert view.facts["trial"].text()==display.COMPLIMENTARY_LABEL
        assert all(view.facts[k].isHidden() for k in ("paid","term","price"))
        assert not view.facts["lease"].isHidden() and view.facts["lease"].text()==snap.lease
        assert display.COMPLIMENTARY_LABEL in view.text()
        assert "Срок доступа по подписанному разрешению" not in view.text()
        assert "Базовый тариф" not in view.text()
        assert "Офлайн-разрешение до" in view.text()
        view.set_snapshot(replace(snap,phase_ttl_ms=25))
        stop=time.monotonic()+2
        while view.facts["trial"].text()!=display._UNKNOWN and time.monotonic()<stop:
            app.processEvents()
            time.sleep(.01)
        assert view.facts["trial"].text()==display._UNKNOWN
        assert all(not view.facts[k].isHidden() for k in ("paid","term","price"))
        assert view.facts["paid"].text()==snap.paid
        assert display.COMPLIMENTARY_LABEL not in view.text()
        assert lic._evaluate(db)==before
        display.discard(token,lic.install_id(db))
        assert not cabinet_snapshot(db).complimentary
        assert lic._evaluate(db)==before
    finally:
        view.close()
        app.processEvents()
        db.conn.close()
