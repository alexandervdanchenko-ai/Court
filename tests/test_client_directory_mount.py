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


def test_monitored_trustor_picker_exact_roles_and_atomic_new_card(activated, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    db,owner,registry=activated
    db.conn.execute("UPDATE case_parties SET last_name='SYNTHETIC-SAME-NAME' WHERE id IN (10,20)")
    db.conn.execute("INSERT INTO cases(id,category,number,monitored) VALUES(3,'civil','NOT-MONITORED',0)")
    db.conn.execute("INSERT INTO case_parties(id,case_id,role,kind,is_client,source) "
                    "SELECT 30,3,role,kind,is_client,source FROM case_parties WHERE id=10")
    db.conn.execute("INSERT INTO case_parties(id,case_id,role,kind,is_client,source) "
                    "VALUES(40,1,'ROLE','person',1,'unconfirmed')")
    db.conn.commit()
    page=ClientDirectoryPage(registry,owner)
    page.resize(1024,768);page.show();QApplication.processEvents()
    candidates=registry.monitored_trustors()
    assert [row[2][6] for row in candidates]==[10,20]
    assert len({row[0] for row in candidates})==2
    assert all("SYNTHETIC-SAME-NAME" in row[0] for row in candidates)
    # Choose the second of equal names, by exact case/party ID from the picker.
    captured=[]
    original=registry.open_monitored_trustor
    def capture(parent,selected):
        d=original(parent,selected)
        captured.append(d)
        return d
    monkeypatch.setattr(registry,"open_monitored_trustor",capture)
    monkeypatch.setattr(QInputDialog,"getItem",lambda *args:(args[3][1],True))
    click(page.from_monitoring)
    assert len(captured)==1
    dialog=captured[0]
    assert dialog.case_id==2 and dialog._role==20
    w=dialog.session.widget
    click(w.new_button)
    assert all(not field.text() for field in w.fields.values())
    w.fields["last_name"].setText("CANONICAL-SYNTHETIC")
    w.fields["first_name"].setText("USER-ENTERED")
    click(w.save_button)
    cid=w._selected
    assert cid and db.conn.execute("SELECT count(*) FROM clients").fetchone()[0]==1
    assert not w.new_button.isEnabled()
    w.new_client()
    assert not w._editing
    assert tuple(db.conn.execute("SELECT party_id,case_id,client_id FROM client_party_links").fetchone())==(20,2,cid)
    assert db.conn.execute("SELECT last_name FROM case_parties WHERE id=20").fetchone()[0]=="SYNTHETIC-SAME-NAME"
    # Same confirmed trustor role cannot acquire a second card; no orphan on failure.
    with pytest.raises(ClientError):
        dialog.session.service.inner.create_and_link(FIELDS)
    assert db.conn.execute("SELECT count(*) FROM clients").fetchone()[0]==1
    # Deliberate user link of same UUID to another role, never name match.
    d1=registry.open_monitored_trustor(owner,candidates[0])
    QApplication.processEvents()
    w1=d1.session.widget
    w1.search_box.setText("CANONICAL-SYNTHETIC");w1.search_box.returnPressed.emit()
    QApplication.processEvents();select(w1,cid);click(w1.link_button)
    assert [tuple(r) for r in db.conn.execute(
        "SELECT case_id,client_id FROM client_party_links ORDER BY case_id")]==[(1,cid),(2,cid)]
    assert db.conn.execute("SELECT count(*) FROM clients").fetchone()[0]==1
    # A bound trustor opens the canonical card directly, rather than a second draft.
    dialog.close();QApplication.processEvents()
    reopened=registry.open_monitored_trustor(owner,candidates[1])
    QApplication.processEvents()
    assert reopened.session.widget._selected==cid
    assert not reopened.session.widget.new_button.isEnabled()
    assert reopened.session.widget.fields["last_name"].text()=="CANONICAL-SYNTHETIC"
    # A changed target cannot be reopened using a stale picker item.
    db.conn.execute("UPDATE case_parties SET updated_at='changed' WHERE id=20");db.conn.commit()
    with pytest.raises(ClientError):
        registry.open_monitored_trustor(owner,candidates[1])
    registry.invalidate_all()


def test_picker_roles_pinned_and_same_minute_identity_replacement(activated):
    db,owner,registry=activated
    db.conn.execute("UPDATE case_parties SET last_name='PICKER-A',updated_at='2026-01-02 12:00' WHERE id=10")
    db.conn.execute("INSERT INTO case_parties(id,case_id,role,kind,is_client,source,last_name,updated_at) "
                    "SELECT 11,case_id,role,kind,is_client,source,'PICKER-B',updated_at FROM case_parties WHERE id=10")
    db.conn.commit()
    entries=registry.monitored_trustors()
    by_id={row[2][6]:row for row in entries}
    a=registry.open_monitored_trustor(owner,by_id[10])
    QApplication.processEvents()
    assert a._role==10 and a.session.host.party_id==10 and not a.role.isEnabled()
    a.role.setCurrentIndex(a.role.findData(11))
    QApplication.processEvents()
    assert a._role==10 and a.role.currentData()==10
    b=registry.open_monitored_trustor(owner,by_id[11])
    QApplication.processEvents()
    assert b is not a and b._role==11 and b.session.host.party_id==11
    again=registry.open_monitored_trustor(owner,by_id[10])
    QApplication.processEvents()
    assert again is not a and again._role==10
    # Name/kind can change while the legacy minute timestamp is unchanged.
    db.conn.execute("UPDATE case_parties SET last_name='RENAMED' WHERE id=10");db.conn.commit()
    registry.recheck_all();QApplication.processEvents()
    with pytest.raises(ClientError):
        registry.open_monitored_trustor(owner,by_id[10])
    fresh={row[2][6]:row for row in registry.monitored_trustors()}[10]
    live=registry.open_monitored_trustor(owner,fresh)
    assert live.session.host.party_id==10
    # Delete/reinsert an exact row: same ID, same timestamp, identical names/type.
    row=db.conn.execute("SELECT * FROM case_parties WHERE id=10").fetchone()
    cols=tuple(row.keys())
    db.conn.execute("DELETE FROM case_parties WHERE id=10")
    db.conn.execute("INSERT INTO case_parties("+",".join(cols)+") VALUES ("+
                    ",".join("?" for _ in cols)+")",tuple(row))
    db.conn.commit()
    registry.recheck_all();QApplication.processEvents()
    with pytest.raises(ClientError):
        registry.open_monitored_trustor(owner,fresh)
    assert live.session is None or not live.session.alive
    # Local-only generation metadata contains no personal values.
    assert [r[1] for r in db.conn.execute("PRAGMA table_info(client_picker_role_epoch)")] == ["party_id","rev"]
    assert db.conn.execute("SELECT length(rev) FROM client_picker_role_epoch WHERE party_id=10").fetchone()[0]==16
    # Another SQLite connection must also change the exact identity generation.
    external=sqlite3.connect(db.path)
    try:
        latest={row[2][6]:row for row in registry.monitored_trustors()}[10]
        external.execute("UPDATE case_parties SET kind=kind WHERE id=10");external.commit()
        with pytest.raises(ClientError):
            registry.open_monitored_trustor(owner,latest)
    finally:
        external.close()
    assert db.conn.execute("SELECT count(*) FROM clients").fetchone()[0]==0
    registry.invalidate_all()


def test_client_linked_case_navigation_exact_and_fail_closed(activated, monkeypatch):
    from courtmon.ui_calendar_tab import case_identity
    db,owner,registry=activated
    db.conn.execute("UPDATE cases SET number='SAME-CASE-NUMBER' WHERE id IN (1,2)")
    db.conn.execute("INSERT INTO cases(id,category,number,created_at,monitored)"
                    "VALUES(3,'civil','NOT-MONITORED','2026-01-03',0)")
    db.conn.execute("INSERT INTO cases(id,category,number,created_at,monitored)"
                    "VALUES(4,'civil','NOT-LINKED','2026-01-04',1)")
    db.conn.commit()
    page=ClientDirectoryPage(registry,owner)
    page.resize(1024,768);page.show();QApplication.processEvents()
    w=page.session.widget
    click(w.new_button)
    w.fields["last_name"].setText("SYNTHETIC-NAV-CLIENT")
    w.fields["first_name"].setText("ONLY")
    click(w.save_button)
    cid=w._selected
    assert cid
    # Synthetic existing links; global directory must reopen and read current state.
    db.conn.executemany("INSERT INTO case_client_links(case_id,client_id) VALUES(?,?)",
                        ((1,cid),(2,cid),(3,cid)))
    db.conn.commit()
    page.open_directory();w=page.session.widget;select(w,cid)
    assert w.case_picker.count()==2
    assert [row[0] for row in w._linked_case_targets]==[1,2]
    assert all("SAME-CASE-NUMBER" in w.case_picker.itemText(i)
               for i in range(w.case_picker.count()))
    assert w.case_picker.itemText(0)!=w.case_picker.itemText(1)
    assert all("SYNTHETIC-NAV-CLIENT" not in w.case_picker.itemText(i)
               for i in range(w.case_picker.count()))
    calls=[]
    def route(case_id, identity):
        assert case_identity(db.case(case_id))==identity
        calls.append(case_id)
    monkeypatch.setattr(owner,"_open_case_from_calendar",route,raising=False)
    w.case_picker.setCurrentIndex(1);QApplication.processEvents()
    click(w.open_case_button)
    assert calls==[2]
    # No arbitrary case or inactive case navigation even with an exact identity.
    for forbidden in (3,4):
        with pytest.raises(ClientError):
            w.service.open_case_target(cid,w._revision,forbidden,case_identity(db.case(forbidden)))
    assert calls==[2]
    # An unsaved client draft does not permit navigation.
    click(w.edit_button)
    assert not w.open_case_button.isEnabled()
    w.open_linked_case()
    assert calls==[2]
    click(w.cancel_button)
    # Case identity can change after the list is rendered and before click.
    w.case_picker.setCurrentIndex(1)
    db.conn.execute("UPDATE cases SET number='CHANGED-IDENTITY' WHERE id=2");db.conn.commit()
    click(w.open_case_button)
    assert calls==[2]
    assert "CHANGED-IDENTITY" in w.case_picker.itemText(1)
    # Fresh explicit selection may open the changed case.
    w.case_picker.setCurrentIndex(1);click(w.open_case_button)
    assert calls==[2,2]
    # Link removal invalidates the displayed card and clears all navigation metadata.
    db.conn.execute("DELETE FROM case_client_links WHERE case_id=2 AND client_id=?",(cid,))
    db.conn.commit();registry.recheck_all();QApplication.processEvents()
    assert not w.open_case_button.isEnabled() and not w._linked_case_targets
    w.open_linked_case()
    assert calls==[2,2]
    registry.invalidate_all()
