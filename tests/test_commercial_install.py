"""Synthetic update transaction, trusted history, rollback and old pointer survival."""
import shutil

import pytest

from courtmon import commercial_install as install, commercial_package as package
from courtmon import layout, product_scope as scope, signed_updates as signed
from test_commercial_package import key,make


@pytest.fixture
def initial(tmp_path,key,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    root=scope.local_root()
    vid=layout.vid_for("0.70.0",41)
    vdir=root/layout.VERSIONS/vid
    vdir.mkdir(parents=True)
    (root/layout.LAUNCHER_NAME).write_bytes(b"MZ stable launcher")
    exe=layout.exe_name(vid)
    (vdir/exe).write_bytes(b"MZ initial")
    layout.make_manifest(vdir,"0.70.0",41,exe,db_schema=10,db_min_reader=9)
    layout.write_pointer(root,vid)
    personal=root.parent/"CourtMonitor"
    personal.mkdir()
    (personal/"sentinel").write_text("unchanged")
    return root,vid


def staged(tmp_path,key,build,*,package_only=False):
    path,raw,vid=make(tmp_path,key,build=build,package_only=package_only)
    target=signed.staging_dir()/(vid+".zip")
    shutil.copyfile(path,target)
    signed._sidecar(target).write_bytes(raw)
    return target,vid


def ok(*_):
    return None


def test_atomic_activation_failed_check_retry_and_rollback(tmp_path,key,initial):
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    assert layout.read_pointer(root)==old
    def fail(directory,manifest):
        assert layout.read_pointer(root)==old
        assert manifest["channel"]==signed.CHANNEL
        return "backup failed"
    with pytest.raises(install.InstallError):
        install.activate(first,root,old,41,[fail])
    assert layout.read_pointer(root)==old
    assert install.activate(first,root,old,41,[ok])==v42
    assert layout.read_pointer(root)==v42 and layout.read_pointer(root,layout.PREVIOUS)==old
    assert (root/layout.LAUNCHER_NAME).read_bytes()==b"MZ stable launcher"
    assert (root.parent/"CourtMonitor"/"sentinel").read_text()=="unchanged"
    assert (root/install.HISTORY/v42/"package.zip").is_file()
    # Initial setup has no independently signed archive here: do not fall back.
    with pytest.raises(install.InstallError):
        install.rollback(root,[ok])
    assert layout.read_pointer(root)==v42
    second,v43=staged(tmp_path,key,43)
    assert install.activate(second,root,v42,42,[ok])==v43
    assert install.rollback(root,[ok])==(v43,v42)
    assert layout.read_pointer(root)==v42 and v43 in layout.read_rejected(root)
    with pytest.raises(install.InstallError):
        install.activate(second,root,v42,42,[ok])
    assert layout.read_pointer(root)==v42


def test_reject_tampered_prior_and_wrong_root(tmp_path,key,initial):
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    second,v43=staged(tmp_path,key,43)
    with pytest.raises(install.InstallError):
        install.activate(first,root.parent/"CourtMonitor",old,41,[ok])
    install.activate(first,root,old,41,[ok])
    install.activate(second,root,v42,42,[ok])
    (root/layout.VERSIONS/v42/"_internal"/"example.dll").write_bytes(b"evil")
    with pytest.raises(package.PackageError):
        install.rollback(root,[ok])
    assert layout.read_pointer(root)==v43


def test_concurrent_lock_and_stale_current(tmp_path,key,initial):
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    (root/install.LOCK).write_text("in progress")
    with pytest.raises(install.InstallError):
        install.activate(first,root,old,41,[ok])
    (root/install.LOCK).unlink()
    with pytest.raises(install.InstallError):
        install.activate(first,root,"0.70.0-b40",40,[ok])
    assert layout.read_pointer(root)==old
    with pytest.raises(install.InstallError):
        install.activate(first,root,old,41,[])
    assert layout.read_pointer(root)==old


def test_updater_uses_signed_activation_only_isolated(tmp_path,key,initial,monkeypatch):
    from courtmon import updater, __dict__ as package_dict
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    monkeypatch.setitem(package_dict,"__version__","0.70.0")
    monkeypatch.setattr(updater,"current_build",lambda:41)
    monkeypatch.setattr(updater,"is_frozen",lambda:True)
    monkeypatch.setattr(updater,"versioned",lambda:True)
    monkeypatch.setattr(layout,"version_root",lambda:root)
    monkeypatch.setattr(layout,"version_dir",lambda:root/layout.VERSIONS/old)
    monkeypatch.setattr(updater,"commercial_db_schema_check",ok)
    monkeypatch.setattr(updater,"backup_before_switch",ok)
    from courtmon import maintenance
    from courtmon.db import Database
    from courtmon import paths
    db=Database(tmp_path/"switch.db")
    monkeypatch.setattr(paths,"db_path",lambda:db.path)
    with pytest.raises(updater.UpdateError):
        updater.install_and_restart(first,launch=False)
    token=maintenance.acquire(db)
    assert updater.install_and_restart(first,launch=False,maintenance_token=token)==v42
    assert layout.read_pointer(root)==v42
    # The still-running old process cannot switch again.
    with pytest.raises(updater.UpdateError):
        updater.install_and_restart(first,launch=False,maintenance_token=token)
    db.conn.close()


def test_last_check_before_launch(tmp_path,key,initial):
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    install.activate(first,root,old,41,[ok])
    assert install.verify_active_history(root)==v42
    (root/layout.VERSIONS/v42/"_internal"/"new.dll").write_bytes(b"evil")
    with pytest.raises(package.PackageError):
        install.verify_active_history(root)


def test_commercial_db_check_fails_closed(tmp_path,monkeypatch):
    from courtmon import updater,paths
    p=tmp_path/"broken.db"
    p.write_bytes(b"not a sqlite database")
    monkeypatch.setattr(paths,"db_path",lambda:p)
    assert updater.commercial_db_schema_check(None,{"db_schema":10})
    p.unlink()
    assert updater.commercial_db_schema_check(None,{"db_schema":10}) is None


def setup_fixture(tmp_path,key,monkeypatch,expired=False):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    root=scope.local_root()
    (root/layout.VERSIONS).mkdir(parents=True)
    path,raw,vid=make(tmp_path,key,build=41,expired=expired)
    folder=root/install.HISTORY
    folder.mkdir()
    staging=folder/(".setup-"+vid)
    staging.mkdir()
    shutil.copyfile(path,staging/"package.zip")
    (staging/"manifest.json").write_bytes(raw)
    pkg=package.verify_archive(path,raw,0,root/layout.VERSIONS/vid,historical=True)
    assert pkg.vid==vid
    shutil.copyfile(root/layout.VERSIONS/vid/layout.LAUNCHER_IN_VERSION,root/layout.LAUNCHER_NAME)
    return root,vid,staging


@pytest.mark.parametrize("expired",[False,True])
def test_first_signed_setup_and_rollback(tmp_path,key,monkeypatch,expired):
    root,vid,staging=setup_fixture(tmp_path,key,monkeypatch,expired)
    assert not (root/layout.POINTER).exists()
    assert install.seed_initial(root,vid,41)==vid
    assert not staging.exists()
    assert install.verify_active_history(root)==vid
    with pytest.raises(install.InstallError):
        install.seed_initial(root,vid,41)
    target,v42=staged(tmp_path,key,42)
    assert install.activate(target,root,vid,41,[ok])==v42
    assert install.rollback(root,[ok])==(v42,vid)
    assert install.verify_active_history(root)==vid


@pytest.mark.parametrize("tamper",["archive","manifest","launcher","installed","wrong_build","existing_pointer","history"])
def test_first_setup_refuses_invalid_material(tmp_path,key,monkeypatch,tamper):
    root,vid,staging=setup_fixture(tmp_path,key,monkeypatch)
    expected=41
    if tamper=="archive":
        (staging/"package.zip").write_bytes(b"tamper")
    elif tamper=="manifest":
        (staging/"manifest.json").write_bytes(b"{}")
    elif tamper=="launcher":
        (root/layout.LAUNCHER_NAME).write_bytes(b"evil")
    elif tamper=="installed":
        (root/layout.VERSIONS/vid/layout.exe_name(vid)).write_bytes(b"bad")
    elif tamper=="wrong_build":
        expected=42
    elif tamper=="existing_pointer":
        (root/layout.POINTER).write_text("do not overwrite")
    else:
        (root/install.HISTORY/vid).mkdir()
    with pytest.raises((install.InstallError,package.PackageError,signed.SignedUpdateError)):
        install.seed_initial(root,vid,expected)
    if tamper=="existing_pointer":
        assert (root/layout.POINTER).read_text()=="do not overwrite"
    else:
        assert not (root/layout.POINTER).exists()


def test_rollback_pointer_failure_restores_metadata(tmp_path,key,initial,monkeypatch):
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    second,v43=staged(tmp_path,key,43)
    install.activate(first,root,old,41,[ok])
    install.activate(second,root,v42,42,[ok])
    original=install._atomic_text
    def fail_pointer(root,name,text):
        if name==layout.POINTER:
            raise OSError("synthetic pointer failure")
        return original(root,name,text)
    monkeypatch.setattr(install,"_atomic_text",fail_pointer)
    with pytest.raises(OSError):
        install.rollback(root,[ok],expected=(v43,v42))
    assert layout.read_pointer(root)==v43
    assert layout.read_pointer(root,layout.PREVIOUS)==v42
    assert v43 not in layout.read_rejected(root)
    assert install.verify_active_history(root)==v43


@pytest.mark.parametrize("operation,package_only,damaged",[
    (op,v2,file) for op in ("activate","rollback") for v2 in (False,True)
    for file in ("manifest.json","package.zip")
])
def test_interrupted_history_before_commit(tmp_path,key,initial,operation,package_only,damaged):
    root,old=initial
    first,v42=staged(tmp_path,key,42,package_only=package_only)
    second,v43=staged(tmp_path,key,43,package_only=package_only)
    install.activate(first,root,old,41,[ok])
    if operation=="rollback":
        install.activate(second,root,v42,42,[ok])
    current,target=(v43,v42) if operation=="rollback" else (v42,v43)
    from courtmon import backup
    from courtmon.db import Database
    data=tmp_path/"synthetic.db"
    db=Database(data)
    db.conn.close()
    original=data.read_bytes()
    copies=[]

    def snapshot():
        return {name:(root/name).read_bytes() if (root/name).exists() else None
                for name in (layout.POINTER,layout.PREVIOUS,layout.REJECTED,layout.LAUNCHER_NAME)}

    before=snapshot()
    record=root/install.HISTORY/target/damaged
    def truncate_during_backup(*_):
        copies.append(backup.make_backup(tmp_path/"copies",source=data))
        # The in-memory envelope and installed files remain valid.
        with record.open("r+b") as f:
            f.truncate(7)

    with pytest.raises((install.InstallError,package.PackageError,signed.SignedUpdateError)):
        if operation=="rollback":
            install.rollback(root,[truncate_during_backup],expected=(v43,v42))
        else:
            install.activate(second,root,v42,42,[truncate_during_backup])
    assert record.stat().st_size==7
    assert snapshot()==before
    assert install.verify_active_history(root)==current
    assert data.read_bytes()==original
    assert len(copies)==1 and backup.check_backup(copies[0])==""
    assert (root.parent/"CourtMonitor"/"sentinel").read_text()=="unchanged"


def test_envelope_flush_failure_does_not_publish_history(tmp_path,key,initial,monkeypatch):
    root,old=initial
    staged_zip,vid=staged(tmp_path,key,42,package_only=True)
    real=install.os.fsync
    def fail_envelope(fd):
        if install.os.fstat(fd).st_size==signed._sidecar(staged_zip).stat().st_size:
            raise OSError("synthetic envelope flush failure")
        real(fd)
    monkeypatch.setattr(install.os,"fsync",fail_envelope)
    with pytest.raises(OSError,match="synthetic envelope flush failure"):
        install.activate(staged_zip,root,old,41,[ok])
    assert layout.read_pointer(root)==old
    assert not (root/install.HISTORY/vid).exists()
    assert not (root/layout.VERSIONS/vid).exists()
    assert not (root/install.LOCK).exists()
    monkeypatch.setattr(install.os,"fsync",real)
    assert install.activate(staged_zip,root,old,41,[ok])==vid
    assert install.verify_active_history(root)==vid


@pytest.mark.parametrize("package_only",[False,True])
def test_valid_history_and_backup_preserve_working_data(tmp_path,key,initial,package_only):
    """Ordinary update and rollback use signed synthetic archives; never live data."""
    from courtmon import backup
    from courtmon.db import Database
    root,old=initial
    workspace=tmp_path/"workspace"
    workspace.mkdir()
    case_directory=workspace/"case-1"
    case_directory.mkdir()
    document=case_directory/"example.pdf"
    document.write_bytes(b"synthetic document")
    data=workspace/"synthetic.db"
    db=Database(data)
    db.conn.close()
    original=data.read_bytes()
    install.activate(staged(tmp_path,key,42,package_only=package_only)[0],root,old,41,[ok])
    v42=layout.read_pointer(root)
    next_package,v43=staged(tmp_path,key,43,package_only=package_only)
    copies=[]
    def snapshot(*_):
        copies.append(backup.make_backup(tmp_path/"copies",source=data,note=f"fixture-{len(copies)+1}"))
    assert install.activate(next_package,root,v42,42,[snapshot])==v43
    assert install.verify_active_history(root)==v43
    assert install.rollback(root,[snapshot],expected=(v43,v42))==(v43,v42)
    assert install.verify_active_history(root)==v42
    assert data.read_bytes()==original
    assert document.read_bytes()==b"synthetic document"
    assert (root.parent/"CourtMonitor"/"sentinel").read_text()=="unchanged"
    assert len(copies)==2 and copies[0]!=copies[1]
    assert all(backup.check_backup(copy)=="" for copy in copies)
