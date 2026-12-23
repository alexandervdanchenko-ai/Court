"""Test-only bridge from synthetic health evidence to existing signed rollback.

Uses existing synthetic packages and DB, never an installed executable.
The fixture permit is not consumed by any production updater entry point.
"""
from hashlib import sha256
import sqlite3
from contextlib import closing

import pytest

from courtmon import commercial_install as install, commercial_package as package
from courtmon import layout, updater, paths
from courtmon.commercial_health_contract import (
    FailureObservation, HealthContractError, PreparedSwitch, ProcessIdentity,
    SignedVersionIdentity, StartupHealthFixture,
)
from test_commercial_install import initial, key, staged, ok


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def identity(root, vid):
    # Real vendor-signature/package and installed-file checks, synthetic keys.
    verified=install._history(root,vid)
    folder=root/install.HISTORY/vid
    package.verify_installed(root/layout.VERSIONS/vid,verified)
    exe=layout.exe_name(vid)
    return SignedVersionIdentity(vid,file_hash(folder/"manifest.json"),
                                 file_hash(folder/"package.zip"),verified.manifest["files"][exe][1])


def make_backup(src,dst):
    with closing(sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True)) as read:
        with closing(sqlite3.connect(dst)) as write:
            read.backup(write)
            assert write.execute("PRAGMA quick_check").fetchall()==[("ok",)]
            assert write.execute("SELECT text FROM marker").fetchall()==[("synthetic-case",)]
    return file_hash(dst)


@pytest.fixture
def switched(tmp_path,key,initial,monkeypatch):
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    second,v43=staged(tmp_path,key,43)
    install.activate(first,root,old,41,[ok])
    previous=identity(root,v42)

    db=tmp_path/"synthetic-health.db"
    with closing(sqlite3.connect(db)) as c,c:
        c.execute("CREATE TABLE marker(text TEXT)")
        c.execute("INSERT INTO marker VALUES('synthetic-case')")
        c.execute("PRAGMA user_version=10")
    monkeypatch.setattr(paths,"db_path",lambda:db)
    pre=tmp_path/"synthetic-pre-switch.db"
    checked=[]
    def precheck(directory,manifest):
        result=updater.commercial_db_schema_check(directory,manifest)
        if result:
            return result
        checked.append(make_backup(db,pre))
        return None
    source_before=file_hash(db)
    install.activate(second,root,v42,42,[precheck])
    assert len(checked)==1
    target=identity(root,v43)
    plan=PreparedSwitch("11"*32,previous,target,checked[0])
    obs=ProcessIdentity(42,123,target.executable_sha256)  # not an OS process
    f=StartupHealthFixture(plan,now=lambda:1000.0)
    f.launch(obs)
    return root,db,pre,plan,obs,f,source_before


def observation(root,db,pre,plan,proc,tmp_path,source_before):
    fresh=tmp_path/"fresh-before-rollback.db"
    make_backup(db,fresh)
    cur=identity(root,layout.read_pointer(root))
    prev=identity(root,layout.read_pointer(root,layout.PREVIOUS))
    compatible=updater.commercial_db_schema_check(root/layout.VERSIONS/prev.vid,
                                                 install._history(root,prev.vid).manifest) is None
    # Process exit, lock and maintenance measurements are synthetic only.
    # All history/archive/file/SQLite/backup evidence here is real isolated
    # fixture data, verified by actual existing production primitives.
    return FailureObservation(proc,True,"verified_startup_crash",cur,prev,True,True,
                              prev.vid not in layout.read_rejected(root),True,True,
                              file_hash(pre),file_hash(pre)==plan.pre_switch_backup_sha256,
                              compatible,file_hash(db)==source_before,fresh.is_file())


def test_signed_recovery_bridge_preserves_database_and_rejects_failed_version(switched,tmp_path):
    root,db,pre,plan,proc,f,source_before=switched
    before=file_hash(db)
    evidence=observation(root,db,pre,plan,proc,tmp_path,source_before)
    assert evidence.no_mutations_before_health is True
    permit=f.authorize_recovery(evidence)
    backup=tmp_path/"actual-rollback-backup.db"
    def rollback_backup(directory,manifest):
        make_backup(db,backup)
        return None
    result=install.rollback(root,[updater.commercial_db_schema_check,rollback_backup],
                            expected=(permit.expected_current.vid,permit.permitted_previous.vid))
    assert result==(plan.target.vid,plan.previous.vid)
    f.finish_recovery(permit,identity(root,layout.read_pointer(root)))
    assert f.phase=="recovered"
    assert file_hash(db)==before
    assert file_hash(pre)==plan.pre_switch_backup_sha256
    assert backup.is_file()
    assert plan.target.vid in layout.read_rejected(root)


def test_signed_recovery_permit_does_not_bypass_changed_archive(switched,tmp_path):
    root,db,pre,plan,proc,f,source_before=switched
    evidence=observation(root,db,pre,plan,proc,tmp_path,source_before)
    permit=f.authorize_recovery(evidence)
    archive=root/install.HISTORY/plan.previous.vid/"package.zip"
    archive.write_bytes(archive.read_bytes()+b"synthetic tamper")
    before=file_hash(db)
    with pytest.raises((package.PackageError,install.InstallError)):
        install.rollback(root,[updater.commercial_db_schema_check,ok],
                         expected=(permit.expected_current.vid,permit.permitted_previous.vid))
    assert layout.read_pointer(root)==plan.target.vid
    assert file_hash(db)==before
    with pytest.raises(HealthContractError):
        f.finish_recovery(permit,plan.target)
    assert f.phase=="blocked"


def test_incompatible_schema_refuses_recovery_without_restoring_old_copy(switched,tmp_path):
    root,db,pre,plan,proc,f,source_before=switched
    with closing(sqlite3.connect(db)) as c,c:
        c.execute("PRAGMA user_version=11")
    before=file_hash(db)
    evidence=observation(root,db,pre,plan,proc,tmp_path,source_before)
    assert evidence.current_db_compatible is False
    with pytest.raises(HealthContractError):
        f.authorize_recovery(evidence)
    assert f.phase=="blocked"
    with pytest.raises(install.InstallError):
        install.rollback(root,[updater.commercial_db_schema_check,ok])
    assert layout.read_pointer(root)==plan.target.vid
    assert file_hash(db)==before
    assert file_hash(pre)==plan.pre_switch_backup_sha256
