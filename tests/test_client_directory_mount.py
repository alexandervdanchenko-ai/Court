"""Actual local mount/registration/backup integration on synthetic file DBs only."""
import sys
import sqlite3
from pathlib import Path
import pytest
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from courtmon import account_registration as ACC, license as LIC, build_config, backup
from courtmon.db import Database
from courtmon.client_directory_dpapi import WindowsClientProtector
from courtmon.client_directory import ClientDirectory, ClientError
from courtmon.ui_client_directory_integration import (
    ClientDirectoryRegistry, ClientDirectoryPage, close_clients_for_transition,
)
ROOT=Path(__file__).resolve().parents[1]
FIELDS={"last_name":"Учебный","first_name":"Клиент A","middle_name":"[пример]",
        "birth_date":"2000-01-02","birth_place":"[учебное место]",
        "passport_series":"[серия]","passport_number":"SYNTHETIC-CLIENT-ONLY",
        "passport_issuer":"[учебный орган]","passport_issue_date":"2020-01-02",
        "subdivision_code":"[код]","registered_address":"[учебный адрес]",
        "actual_address":"[другой учебный адрес]","telephone":"[контакт]",
        "email":"client@example.invalid"}

@pytest.fixture
def activated(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    # Test Flask transport only; no external HTTP and no real key file.
    monkeypatch.syspath_prepend(str(ROOT/"server"))
    monkeypatch.syspath_prepend(str(ROOT/"server"/"tests"))
    from admincenter import create_app, keys
    from admincenter import owner_complimentary as Owner
    import time
    key=Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys,"load_private",lambda:key)
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(LIC,"DEFAULT_SERVER","https://license.example.invalid")
    monkeypatch.setattr(LIC,"SERVER_PUBLIC_KEY_PEM",key.public_key().public_bytes(
        serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    delivered=[]
    app=create_app(tmp_path/"synthetic-account.db",account_mailer=lambda *a:delivered.append(a))
    client=app.test_client()
    def transport(db,endpoint,body,token=None):
        reply=client.post(endpoint,json=body,headers={"Authorization":"Bearer "+token} if token else {})
        return reply.status_code,reply.get_json()
    monkeypatch.setattr(LIC,"_account_post",transport)
    db=Database(tmp_path/"synthetic-profile.db")
    db.conn.execute("INSERT INTO cases(id,category,number,created_at,status) VALUES(1,'civil','TEST-1','2026-01-02','initial')")
    db.conn.execute("INSERT INTO cases(id,category,number,created_at) VALUES(2,'civil','TEST-2','2026-01-03')")
    db.conn.execute("INSERT INTO case_parties(id,case_id,role,kind,is_client,source,created_at,updated_at,passport) "
                    "VALUES(10,1,'Истец','person',1,'вручную','a','r1','OLD-PARTY-ONLY')")
    db.conn.execute("INSERT INTO case_parties(id,case_id,role,kind,is_client,source,created_at,updated_at) "
                    "VALUES(20,2,'Ответчик','person',1,'вручную','b','r1')")
    db.conn.commit()
    owner=QWidget()
    owner.db=db
    registry=owner.client_registry=ClientDirectoryRegistry(owner,db)
    monkeypatch.setattr(registry,"confirm_local_only",lambda widget:True)
    assert LIC.hard_locked(db)
    with pytest.raises(ClientError):
        registry.identity_stamp()
    assert db.conn.execute("SELECT count(*) FROM sqlite_master WHERE name='clients'").fetchone()[0]==0
    email="client-mount-fixture@example.invalid"
    password="synthetic mount password"
    account_service=app.config["ACCOUNTS"]
    fingerprint=lambda value:Owner.fingerprint(value,b"synthetic-only-owner-fingerprint")
    conn=account_service.db
    conn.execute("BEGIN IMMEDIATE")
    Owner.install_schema(conn)
    Owner.authorize_locked(conn,email_fingerprint=fingerprint(email),authorization_ref="synthetic-mount",now=int(time.time()))
    conn.commit()
    account_service.configure_owner_enrollment(fingerprint)
    assert ACC.request_challenge(email,"owner_register")[0]
    confirmation=ACC.parse_confirmation("https://license.example.invalid/account/verify#token="+delivered[-1][2],"owner_register")
    assert ACC.complete_challenge(confirmation,password,"owner_register")[0]
    assert LIC.desktop_login(db,email,password)[0]
    assert LIC.ui_allowed(db) and LIC.background_allowed(db)
    owner.resize(1024,768);owner.show()
    try:
        yield db,owner,registry
    finally:
        registry.invalidate_all()
        owner.close()
        QApplication.processEvents()
        db.conn.close()
        app.config["STORE"].close_current()


@pytest.fixture(scope="session",autouse=True)
def qt_app():
    app=QApplication.instance() or QApplication([])
    font=Path(r"C:\\Windows\\Fonts\\segoeui.ttf")
    if font.is_file():
        font_id=QFontDatabase.addApplicationFont(str(font))
        assert font_id>=0
        app.setFont(QFont(QFontDatabase.applicationFontFamilies(font_id)[0],10))
    yield app


def click(button):
    QTest.mouseClick(button,Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def select(widget,cid):
    for i in range(widget.list.count()):
        if widget.list.item(i).data(Qt.ItemDataRole.UserRole)==cid:
            widget.list.setCurrentRow(i)
            QApplication.processEvents()
            return
    pytest.fail("synthetic client not listed")


def test_actual_native_global_case_role_and_license_revocation(activated):
    db,owner,registry=activated
    page=ClientDirectoryPage(registry,owner)
    page.resize(1024,768);page.show();QApplication.processEvents()
    assert page.session is not None
    w=page.session.widget
    click(w.new_button)
    for k,v in FIELDS.items():
        w.fields[k].setText(v)
    click(w.save_button)
    cid=w._selected
    assert cid and w.fields["passport_number"].text()=="••••"
    assert db.conn.execute("SELECT count(*) FROM clients").fetchone()[0]==1
    assert b"SYNTHETIC-CLIENT-ONLY" not in db.conn.execute(
        "SELECT protected_payload FROM clients WHERE id=?",(cid,)).fetchone()[0]
    click(w.new_button)
    for k,v in FIELDS.items():
        w.fields[k].setText(v)
    click(w.save_button)
    other=w._selected
    assert other and other!=cid
    assert db.conn.execute("SELECT count(*) FROM clients").fetchone()[0]==2
    dialog=registry.open_case(owner,1)
    QApplication.processEvents()
    assert dialog.session is not None and dialog.session.widget.list.count()==0
    dialog.role.setCurrentIndex(dialog.role.findData(10));QApplication.processEvents()
    w1=dialog.session.widget
    w1.search_box.setText("Учебный");w1.search_box.returnPressed.emit();QApplication.processEvents()
    select(w1,cid)
    click(w1.link_button)
    assert dialog.session.host.model.linked(1)==(cid,)
    assert db.conn.execute("SELECT passport FROM case_parties WHERE id=10").fetchone()[0]=="OLD-PARTY-ONLY"
    click(w1.preview_button)
    preview=w1._preview
    assert preview is not None
    ck=preview.checks["first_name"]
    QTest.mouseClick(ck,Qt.MouseButton.LeftButton,pos=QPoint(8,ck.height()//2));QApplication.processEvents()
    assert "Клиент A" in preview.output.toPlainText()
    assert "SYNTHETIC-CLIENT-ONLY" not in preview.output.toPlainText()
    dialog2=registry.open_case(owner,2,party_id=20)
    QApplication.processEvents()
    assert dialog2.session is not None
    w2=dialog2.session.widget
    w2.search_box.setText("Учебный");w2.search_box.returnPressed.emit();QApplication.processEvents()
    select(w2,cid)
    click(w2.link_button)
    assert dialog2.session.host.model.linked(2)==(cid,)
    assert [tuple(r) for r in db.conn.execute("SELECT case_id,party_role FROM client_party_links ORDER BY case_id")]==[(1,"Истец"),(2,"Ответчик")]
    QApplication.processEvents()
    assert not isValid(preview) or (preview.output.toPlainText()=="" and not preview.isVisible())
    # Existing Qt view invalidated on genuine synthetic signed-license logout.
    assert LIC.desktop_logout(db)[0]
    registry.recheck_all();QApplication.processEvents()
    assert LIC.hard_locked(db)
    assert not isValid(w2) or (not w2.isEnabled() and w2.list.count()==0 and
                              all(not field.text() for field in w2.fields.values()))
    assert db.conn.execute("SELECT count(*) FROM clients").fetchone()[0]==2


def test_persistent_migration_backup_restore_and_reopen(activated,tmp_path,monkeypatch):
    db,owner,registry=activated
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(backup,"app_dir",lambda:tmp_path)
    monkeypatch.setattr(backup,"db_path",lambda:db.path)
    monkeypatch.setattr(backup,"_require_quiet",lambda:None)  # synthetic profile only
    old=backup.make_backup(tmp_path/"snapshots",db.path)
    session=registry.create(owner,1,10,lambda c,p:True)
    cid=session.service.save(None,None,FIELDS)
    session.service.link(1,cid)
    registry.invalidate_all()
    current=backup.make_backup(tmp_path/"snapshots",db.path)
    db.conn.execute("UPDATE cases SET status='changed' WHERE id=1");db.conn.commit()
    db.conn.close()
    backup.request_restore(old)
    assert "не выполнено" in backup.apply_pending_restore()
    raw=sqlite3.connect(db.path)
    try:
        assert raw.execute("SELECT count(*) FROM clients").fetchone()[0]==1
        assert raw.execute("SELECT status FROM cases WHERE id=1").fetchone()[0]=="changed"
    finally:
        raw.close()
    backup.request_restore(current)
    result=backup.apply_pending_restore()
    assert "База восстановлена" in result,result
    reopened=Database(db.path)
    try:
        model=ClientDirectory(reopened.conn,WindowsClientProtector())
        assert model.inspect(cid)[2]["passport_number"]=="SYNTHETIC-CLIENT-ONLY"
        assert model.linked(1)==(cid,)
        assert reopened.conn.execute("SELECT status FROM cases WHERE id=1").fetchone()[0]=="initial"
        assert LIC.ui_allowed(reopened)
        assert reopened.conn.execute("SELECT passport FROM case_parties WHERE id=10").fetchone()[0]=="OLD-PARTY-ONLY"
    finally:
        reopened.conn.close()


def test_compact_actual_case_window_and_unsaved_transition(activated,monkeypatch):
    db,owner,registry=activated
    db.conn.execute("UPDATE case_parties SET role=?,updated_at=? WHERE id=10",("Учебная роль "*250,"long-label"))
    db.conn.commit()
    dialog=registry.open_case(owner,1,party_id=10)
    QApplication.processEvents()
    w=dialog.session.widget
    for width,height in ((683,475),(800,600),(1024,768)):
        dialog.resize(width,height);QApplication.processEvents()
        assert dialog.width()<=max(width,690)
        assert w.scroll.viewport().height()>100
        assert dialog.role.isVisible() and dialog.confirm_role.isVisible()
        for button in (dialog.confirm_role,w.new_button):
            q=button.mapTo(dialog,QPoint(button.width()-1,button.height()-1))
            assert dialog.rect().contains(q)
    click(w.new_button)
    assert registry.has_editing()
    # User receives a compact notice instead of discarding draft on logout/update.
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox,"information",lambda *_:QMessageBox.Ok)
    assert not close_clients_for_transition(dialog,db)
    assert w.save_button.isVisible()
    click(w.cancel_button)
    assert close_clients_for_transition(dialog,db)
    assert not isValid(w) or not w.isEnabled()


def test_missing_profile_and_provider_fail_closed(activated, tmp_path, monkeypatch):
    from courtmon.client_directory_dpapi import ClientProtectionError
    from courtmon.ui_client_directory_integration import _ERROR
    db, owner, registry = activated
    original = db.path
    missing = tmp_path / "synthetic-missing-profile.db"
    try:
        db.path = missing
        page = ClientDirectoryPage(registry, owner)
        page.open_directory()
        assert page.session is None and page.status.text() == _ERROR
        assert not missing.exists()
        assert db.conn.execute("SELECT count(*) FROM sqlite_master WHERE name='clients'").fetchone()[0] == 0
    finally:
        db.path = original
        page.close()
    # Provider can fail after preflight; report the fixed error without leaking
    # details or starting a schema transaction.
    monkeypatch.setattr(registry, "local_ready", lambda: True)
    def unavailable():
        raise ClientProtectionError("PRIVATE-SYNTHETIC")
    monkeypatch.setattr(registry, "protector", unavailable)
    page2 = ClientDirectoryPage(registry, owner)
    page2.open_directory()
    assert page2.session is None and page2.status.text() == _ERROR
    assert "PRIVATE-SYNTHETIC" not in page2.status.text()
    assert db.conn.execute("SELECT count(*) FROM sqlite_master WHERE name='clients'").fetchone()[0] == 0
    page2.close()
