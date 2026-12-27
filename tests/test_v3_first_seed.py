"""Synthetic V3 first setup, no installed product, profile DB, or network."""
import os

import pytest

from courtmon import build_config as cfg, commercial_install as install
from courtmon import commercial_package as package, layout, paths, product_scope as scope
from courtmon import signed_updates as signed
from test_commercial_package import key,as_v3,STREAM,MANIFEST_URL
from test_commercial_install import setup_fixture


def setup_v3(tmp_path,key,monkeypatch,expired=False,legacy=False):
    monkeypatch.delenv(scope.home_env(),raising=False)
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path/"documents")
    root,vid,staging=setup_fixture(tmp_path,key,monkeypatch,expired)
    if not legacy:
        raw=(staging/"manifest.json").read_bytes()
        (staging/"manifest.json").write_bytes(as_v3(raw,key))
    monkeypatch.setattr(cfg,"UPDATE_EXPECTED_STREAM",STREAM)
    monkeypatch.setattr(cfg,"UPDATE_MANIFEST_URL",MANIFEST_URL)
    return root,vid,staging


@pytest.mark.parametrize("existing_empty",[False,True])
def test_v3_initial_fresh_seed_no_profile_writes(tmp_path,key,monkeypatch,existing_empty):
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch)
    profile=paths.documents_dir()/scope.documents_folder()
    if existing_empty:
        profile.mkdir(parents=True)
    assert install.seed_initial(root,vid,41)==vid
    assert layout.read_pointer(root)==vid
    assert not staging.exists()
    assert install.verify_active_history(root)==vid
    assert profile.exists()==existing_empty
    if existing_empty:
        assert not list(profile.iterdir())
    with pytest.raises(install.InstallError):
        install.seed_initial(root,vid,41)


@pytest.mark.parametrize("expired,legacy",[(True,False),(False,True)])
def test_v3_initial_refuses_expired_or_legacy_envelope(tmp_path,key,monkeypatch,expired,legacy):
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch,expired,legacy)
    with pytest.raises(signed.SignedUpdateError):
        install.seed_initial(root,vid,41)
    assert not (root/layout.POINTER).exists()
    assert staging.is_dir()


@pytest.mark.parametrize("obstacle",["profile","home_marker","override","other_version","other_history","previous"])
def test_v3_initial_does_not_overwrite_existing_state(tmp_path,key,monkeypatch,obstacle):
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch)
    profile=paths.documents_dir()/scope.documents_folder()
    if obstacle=="profile":
        profile.mkdir(parents=True)
        sentinel=profile/"court_monitor.db"
    elif obstacle=="home_marker":
        sentinel=root/"home.txt"
    elif obstacle=="override":
        sentinel=tmp_path/"external-profile"/"sentinel"
        sentinel.parent.mkdir()
        monkeypatch.setenv(scope.home_env(),str(sentinel.parent))
    elif obstacle=="other_version":
        sentinel=root/layout.VERSIONS/"older"/"sentinel"
        sentinel.parent.mkdir()
    elif obstacle=="other_history":
        sentinel=root/install.HISTORY/"older"/"sentinel"
        sentinel.parent.mkdir()
    else:
        sentinel=root/layout.PREVIOUS
    sentinel.write_bytes(b"untouched")
    with pytest.raises(install.InstallError):
        install.seed_initial(root,vid,41)
    assert sentinel.read_bytes()==b"untouched"
    assert not (root/layout.POINTER).exists()
    assert staging.is_dir()


@pytest.mark.parametrize("damage",["package","executable","launcher"])
def test_v3_initial_refuses_modified_bytes(tmp_path,key,monkeypatch,damage):
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch)
    if damage=="package":
        target=staging/"package.zip"
    elif damage=="launcher":
        target=root/layout.LAUNCHER_NAME
    else:
        target=root/layout.VERSIONS/vid/layout.exe_name(vid)
    target.write_bytes(b"tamper")
    with pytest.raises((signed.SignedUpdateError,package.PackageError,install.InstallError)):
        install.seed_initial(root,vid,41)
    assert not (root/layout.POINTER).exists()


def test_v3_first_pointer_never_replaces_concurrent_pointer(tmp_path,key,monkeypatch):
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch)
    original=os.link
    sentinel=root/layout.POINTER
    def race(source,target):
        sentinel.write_bytes(b"another pointer")
        return original(source,target)
    monkeypatch.setattr(install.os,"link",race)
    with pytest.raises(FileExistsError):
        install.seed_initial(root,vid,41)
    assert sentinel.read_bytes()==b"another pointer"


def during_final_launcher_hash(monkeypatch,root,callback):
    original=package._hash_stream
    count=0
    def wrapped(file,max_size):
        nonlocal count
        result=original(file,max_size)
        if str(file.name)==str(root/layout.LAUNCHER_NAME):
            count+=1
            if count==2:
                callback()
        return result
    monkeypatch.setattr(package,"_hash_stream",wrapped)


def test_v3_initial_late_expiry_refuses_pointer_and_preserves_record(tmp_path,key,monkeypatch):
    from datetime import datetime,timedelta
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch)
    advanced=False
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            value=datetime.now(tz)
            return value+timedelta(days=2) if advanced else value
    def advance():
        nonlocal advanced
        advanced=True
    monkeypatch.setattr(signed,"datetime",Clock)
    during_final_launcher_hash(monkeypatch,root,advance)
    with pytest.raises(signed.SignedUpdateError):
        install.seed_initial(root,vid,41)
    assert advanced
    assert not (root/layout.POINTER).exists()
    assert not staging.exists()
    assert (root/install.HISTORY/vid/"package.zip").is_file()
    assert (root/install.HISTORY/vid/"manifest.json").is_file()
    # Existing preserved record is not silently removed or reused by a retry.
    with pytest.raises(install.InstallError):
        install.seed_initial(root,vid,41)
    assert (root/install.HISTORY/vid/"package.zip").is_file()


def test_v3_initial_late_profile_appearance_refuses_pointer(tmp_path,key,monkeypatch):
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch)
    profile=paths.documents_dir()/scope.documents_folder()
    sentinel=profile/"court_monitor.db"
    def other_profile_appears():
        profile.mkdir(parents=True)
        sentinel.write_bytes(b"untouched")
    during_final_launcher_hash(monkeypatch,root,other_profile_appears)
    with pytest.raises(install.InstallError):
        install.seed_initial(root,vid,41)
    assert sentinel.read_bytes()==b"untouched"
    assert not (root/layout.POINTER).exists()
    assert (root/install.HISTORY/vid/"package.zip").is_file()


@pytest.mark.parametrize("target",["manifest.json","package.zip"])
def test_v3_initial_late_preserved_record_change_refuses_pointer(tmp_path,key,monkeypatch,target):
    root,vid,staging=setup_v3(tmp_path,key,monkeypatch)
    record=root/install.HISTORY/vid
    during_final_launcher_hash(monkeypatch,root,lambda:(record/target).write_bytes(b"tamper"))
    with pytest.raises((signed.SignedUpdateError,package.PackageError,install.InstallError)):
        install.seed_initial(root,vid,41)
    assert not (root/layout.POINTER).exists()
    assert (record/target).read_bytes()==b"tamper"
