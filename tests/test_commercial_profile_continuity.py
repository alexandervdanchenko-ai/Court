"""Synthetic continuity gate for SAME-channel signed update (no installer execution)."""
import base64
import hashlib
import json
import sqlite3
import shutil
from datetime import date, datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from courtmon import backup, commercial_install as install, commercial_package as package, layout, license as lic, signed_updates as signed
from courtmon import paths, product_scope as scope, secretstore, updater
from courtmon.db import Database
from courtmon.calendar_local import ProfileCalendar, MARKER
from courtmon.internal_calendar import PersonalDraft
from test_commercial_package import make, key

def setup_fixture(tmp_path,key,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'local'))
    root=scope.local_root()
    (root/layout.VERSIONS).mkdir(parents=True)
    path,raw,vid=make(tmp_path,key,build=41,package_only=True)
    stage=root/install.HISTORY/('.setup-'+vid)
    stage.mkdir(parents=True)
    shutil.copyfile(path,stage/'package.zip')
    (stage/'manifest.json').write_bytes(raw)
    package.verify_archive(path,raw,0,root/layout.VERSIONS/vid,historical=True)
    shutil.copyfile(root/layout.VERSIONS/vid/layout.LAUNCHER_IN_VERSION,root/layout.LAUNCHER_NAME)
    return root,vid,stage

def staged(tmp_path,key,build):
    path,raw,vid=make(tmp_path,key,build=build,package_only=True)
    target=signed.staging_dir()/(vid+'.zip')
    shutil.copyfile(path,target)
    signed._sidecar(target).write_bytes(raw)
    return target,vid

def db_snapshot(p):
    with sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True) as db:
        assert db.execute("pragma quick_check").fetchall()==[("ok",)]
        names=[r[0] for r in db.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
        return {name:sorted(db.execute('select * from "'+name+'"').fetchall(),key=repr) for name in names}

@pytest.fixture
def profile(tmp_path,key,monkeypatch):
    monkeypatch.delenv(scope.home_env(),raising=False)
    monkeypatch.delenv("COURTMON_HOME",raising=False)
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path/"docs")
    root,old,_=setup_fixture(tmp_path,key,monkeypatch)
    personal=root.parent/"CourtMonitor"; personal.mkdir()
    original=tmp_path/"personal"; original.mkdir()
    (personal/"home.txt").write_text(str(original),encoding="utf-8")
    (original/"sentinel").write_bytes(b"personal")
    home=tmp_path/"commercial"; home.mkdir()
    # Explicitly selected destination must already exist for positive updates.
    (home/"backups").mkdir()
    # Existing selected profile predates the durable marker; identify it before
    # testing migration, then exercise the normal same-channel update.
    pre=Database(home/"court_monitor.db")
    pre.set_setting(lic.SETTING_ACCOUNT_EMAIL,"fixture@example.invalid")
    pre.set_setting(lic.SETTING_PROFILE_OWNER,lic._profile_owner("fixture@example.invalid"))
    pre.conn.close()
    (root/"home.txt").write_text(str(home),encoding="utf-8")
    assert paths.app_dir()==home
    db=Database(paths.db_path())
    conn=db.conn
    court=conn.execute("select id from courts limit 1").fetchone()[0]
    cid=conn.execute("insert into cases(category,court_id,number,notes) values(?,?,?,?)",("civil",court,"TEST-1","fixture note")).lastrowid
    conn.execute("insert into events(case_id,event_date,name,fingerprint) values(?,?,?,?)",(cid,"2027-01-03","fixture hearing","fixture"))
    conn.execute("insert into changes(case_id,description) values(?,?)",(cid,"fixture history"))
    gid=conn.execute("insert into case_groups(name) values(?)",("fixture group",)).lastrowid
    conn.execute("insert into case_group_members(group_id,case_id) values(?,?)",(gid,cid))
    conn.execute("insert into hearing_plan(case_id,text) values(?,?)",(cid,"fixture task"))
    conn.execute("insert into writs(case_id,number) values(?,?)",(cid,"fixture writ"))
    conn.execute("insert into case_money(case_id,title,amount) values(?,?,?)",(cid,"fixture sum",100))
    conn.execute("insert into deadlines(case_id,title) values(?,?)",(cid,"fixture deadline"))
    docs=home/"docs"; docs.mkdir()
    doc=docs/"fixture.pdf"; doc.write_bytes(b"%PDF-1.4 fixture only")
    conn.execute("insert into acts(case_id,name,url,saved_path) values(?,?,?,?)",(cid,"fixture act","https://fixture.invalid",str(doc)))
    conn.execute("insert into gas_appeals(number,case_id) values(?,?)",("fixture-gas",cid))
    conn.execute("insert into mos_lk(kind,ext_id,case_id) values(?,?,?)",("doc","fixture-mgs",cid))
    conn.execute("insert into notify_prefs(scope,kind) values(?,?)",("owner","fixture"))
    conn.commit()
    assert secretstore.available()
    token="a"*43
    secrets={"tg_token":"fixture telegram","cal_feed_token":"fixture calendar","esia_password":"fixture password",lic.SETTING_ACCOUNT_TOKEN:token}
    for k,v in secrets.items():
        db.set_setting(k,v)
    for k,v in {"cal_feed_commercial_gist":"fixture-only","cal_feed_commercial_enabled":"1","cases_dir":str(docs),"backup_dir":str(home/"backups"),"theme":"fixture",lic.SETTING_ACCOUNT_EMAIL:"fixture@example.invalid",lic.SETTING_ACCOUNT_STATUS:"active",lic.SETTING_PROFILE_OWNER:lic._profile_owner("fixture@example.invalid")}.items():
        db.set_setting(k,v)
    signer=Ed25519PrivateKey.generate()
    monkeypatch.setattr(lic,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(lic,"SERVER_PUBLIC_KEY_PEM",signer.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    dt=lambda x:x.strftime("%Y-%m-%d %H:%M:%S")
    iid=lic.install_id(db)
    p={"format":"courtmon-license/1","account_kind":"personal","install_id":iid,"session_tag":hashlib.sha256(token.encode()).hexdigest(),"status":"active","issued_at":dt(now),"lease_until":dt(now+timedelta(hours=1)),"paid_until":dt(now+timedelta(days=1)),"nonce":"fixture","lock_mode":"hard"}
    blob=json.dumps({"payload":p,"sig":base64.b64encode(signer.sign(lic.canonical(p))).decode()})
    assert lic.apply_license(db,blob)[0] and not lic.is_blocked(db)
    for k,v in secrets.items():
        raw=conn.execute("select value from settings where key=?",(k,)).fetchone()[0]
        assert raw.startswith(secretstore.PREFIX) and raw!=v
        assert db.get_setting(k)==v
    cal=ProfileCalendar.open(db)
    record=cal.create(PersonalDraft("task","fixture private task",due=date(2027,1,3)))
    cal_path=cal.path
    cal.close()
    marker=(home/MARKER).read_bytes()
    cal_before=db_snapshot(cal_path)
    conn.close()
    install.seed_initial(root,old,41)
    before=db_snapshot(paths.db_path())
    return root,old,home,original,doc,before,cal_path,marker,record,cal_before

def unchanged(profile):
    root,old,home,original,doc,before,cal_path,marker,record,cal_before=profile
    assert paths.app_dir()==home
    assert (root/"home.txt").read_text(encoding="utf-8")==str(home)
    assert db_snapshot(paths.db_path())==before
    assert doc.read_bytes()==b"%PDF-1.4 fixture only"
    assert (original/"sentinel").read_bytes()==b"personal"
    db=Database(paths.db_path())
    try:
        assert not lic.is_blocked(db)
        assert db.get_setting("tg_token")=="fixture telegram"
        assert db.get_setting("cal_feed_token")=="fixture calendar"
        assert (home/MARKER).read_bytes()==marker
        assert db_snapshot(cal_path)==cal_before
        cal=ProfileCalendar.open(db)
        try:
            assert cal.path==cal_path and cal.get(record.id)==record
        finally:
            cal.close()
    finally:
        db.conn.close()

def checks():
    return [updater.commercial_db_schema_check,updater.backup_before_switch]

def test_update_and_rollback_preserve_full_profile(profile,tmp_path,key):
    root,old,home,_,_,before,*_=profile
    target,new=staged(tmp_path,key,42)
    assert install.activate(target,root,old,41,checks())==new
    unchanged(profile)
    assert install.verify_active_history(root)==new
    copies=list(backup.list_backups(home/"backups"))
    assert copies and db_snapshot(copies[0][0])==before
    assert install.rollback(root,checks())==(new,old)
    unchanged(profile)
    assert install.verify_active_history(root)==old

def test_reinstall_guard_preserves_existing_profile(profile):
    root,old,*_=profile
    with pytest.raises(install.InstallError):
        install.seed_initial(root,old,41)
    assert install.verify_active_history(root)==old
    unchanged(profile)

def test_failed_backup_and_pointer_interruption_preserve_profile(profile,tmp_path,key,monkeypatch):
    root,old,*_=profile
    target,new=staged(tmp_path,key,42)
    with pytest.raises(install.InstallError):
        install.activate(target,root,old,41,[updater.commercial_db_schema_check,lambda *_:"fixture backup failed"])
    assert install.verify_active_history(root)==old
    unchanged(profile)
    original=install._atomic_text
    def fail_pointer(root,name,text):
        if name==layout.POINTER: raise OSError("fixture interruption")
        return original(root,name,text)
    monkeypatch.setattr(install,"_atomic_text",fail_pointer)
    with pytest.raises(OSError):
        install.activate(target,root,old,41,checks())
    assert install.verify_active_history(root)==old
    unchanged(profile)

def test_wrong_profile_pointer_refuses_before_db_access(profile):
    root,old,home,original,doc,before,*_=profile
    pointer=root/"home.txt"
    pointer.write_text(str(original),encoding="utf-8")
    try:
        with pytest.raises(paths.ProfilePathError):
            paths.db_path()
        assert (original/"sentinel").read_bytes()==b"personal"
    finally:
        pointer.write_text(str(home),encoding="utf-8")
    unchanged(profile)


def test_normal_updater_entrypoint_and_maintenance(profile,tmp_path,key,monkeypatch):
    from courtmon import maintenance, __dict__ as package_dict
    root,old,home,*_=profile
    target,new=staged(tmp_path,key,42)
    monkeypatch.setitem(package_dict,"__version__","0.70.0")
    monkeypatch.setattr(updater,"current_build",lambda:41)
    monkeypatch.setattr(updater,"is_frozen",lambda:True)
    monkeypatch.setattr(updater,"versioned",lambda:True)
    monkeypatch.setattr(layout,"version_root",lambda:root)
    monkeypatch.setattr(layout,"version_dir",lambda:root/layout.VERSIONS/old)
    db=Database(paths.db_path())
    try:
        with pytest.raises(updater.UpdateError):
            updater.install_and_restart(target,launch=False)
        token=maintenance.acquire(db)
        try:
            assert updater.install_and_restart(target,launch=False,maintenance_token=token)==new
        finally:
            maintenance.release(db,token)
    finally:
        db.conn.close()
    assert install.verify_active_history(root)==new
    unchanged(profile)


def test_missing_selected_backup_dir_refuses_switch_without_fallback(profile,tmp_path,key):
    root,old,home,*_=profile
    selected=home/"backups"
    selected.rmdir()
    target,new=staged(tmp_path,key,42)
    before={p.relative_to(home) for p in home.iterdir()}
    with pytest.raises((backup.BackupDestinationUnavailable,install.InstallError)):
        install.activate(target,root,old,41,checks())
    assert install.verify_active_history(root)==old
    assert not selected.exists()
    assert {p.relative_to(home) for p in home.iterdir()}==before
    unchanged(profile)
