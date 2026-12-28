"""Synthetic durable commercial home selection, never real data or installer."""
import hashlib
import json
import os
import sqlite3

import pytest
from courtmon import build_config, paths, commercial_profile_selection as selection


@pytest.fixture
def workspace(tmp_path,monkeypatch):
    docs=tmp_path/"docs";docs.mkdir()
    local=tmp_path/"local";local.mkdir()
    own=local/"CourtMonitor-commercial";own.mkdir()
    monkeypatch.setattr(paths,"documents_dir",lambda:docs)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setenv("LOCALAPPDATA",str(local))
    monkeypatch.delenv("COURTMON_HOME",raising=False)
    monkeypatch.delenv("COURTMON_COMMERCIAL_HOME",raising=False)
    monkeypatch.setattr(selection,"_pending_fresh",None)
    return docs,own,tmp_path


def existing(home, *, owner=True):
    home.mkdir(exist_ok=True)
    conn=sqlite3.connect(home/"court_monitor.db")
    try:
        conn.execute("create table settings(key text primary key,value text)")
        if owner:
            email="fixture@example.invalid"
            conn.executemany("insert into settings values(?,?)",[
                ("account_email",email),("commercial_profile_owner_v1",hashlib.sha256(email.encode()).hexdigest())])
        conn.commit()
    finally:conn.close()
    return home


def marker():
    return selection.marker_directory()/selection.MARKER_NAME


def test_new_first_install_then_missing_db_stops(workspace):
    docs,_,_=workspace
    default=docs/"Мониторинг дел (CourtMonitor Commercial)"
    assert not default.exists()
    assert selection.resolve_home(gui_start=True)==default
    assert paths.app_dir()==default
    assert selection.prepare_gui_database(default/selection.DB_NAME) is True
    existing(default)
    selection.finish_gui_database(default/selection.DB_NAME)
    assert json.loads(marker().read_text(encoding="utf-8"))=={"schema":1,"home":str(default)}
    assert paths.app_dir()==default
    (default/"court_monitor.db").unlink()
    with pytest.raises(selection.ProfileSelectionError):
        paths.app_dir()
    assert not (default/"court_monitor.db").exists()


def test_legacy_custom_path_survives_reinstall_and_pointer_loss(workspace):
    docs,own,root=workspace
    custom=existing(root/"custom-D")
    legacy=own/"home.txt";legacy.write_text(str(custom),encoding="utf-8")
    before=(custom/"court_monitor.db").read_bytes()
    assert paths.app_dir()==custom
    durable=marker().read_bytes()
    # Ordinary uninstall excludes home.txt; simulate also a lost compatibility
    # pointer after reinstall while durable selection remains authoritative.
    legacy.unlink()
    assert paths.app_dir()==custom
    assert legacy.read_text(encoding="utf-8")==str(custom)
    assert marker().read_bytes()==durable
    assert (custom/"court_monitor.db").read_bytes()==before
    assert not (docs/"Мониторинг дел (CourtMonitor Commercial)").exists()


@pytest.mark.parametrize("kind",["missing","corrupt","different"])
def test_known_lost_or_conflicting_marker_never_falls_back(workspace,kind):
    docs,own,root=workspace
    a=existing(root/"one");b=existing(root/"two")
    (own/"home.txt").write_text(str(a),encoding="utf-8")
    selection.marker_directory().mkdir()
    if kind=="corrupt":marker().write_bytes(b"not-json")
    if kind=="different":marker().write_bytes(selection._manifest_bytes(b))
    with pytest.raises(selection.ProfileSelectionError):
        paths.app_dir()
    assert not (docs/"Мониторинг дел (CourtMonitor Commercial)").exists()
    assert (own/"home.txt").read_text(encoding="utf-8")==str(a)


def test_confirmed_selection_reconciles_and_rolls_back(workspace,monkeypatch):
    docs,own,root=workspace
    a=existing(root/"one");b=existing(root/"two")
    legacy=own/"home.txt";legacy.write_text(str(a),encoding="utf-8")
    selection.marker_directory().mkdir();marker().write_bytes(b"broken")
    with pytest.raises(selection.ProfileSelectionError):selection.select_existing(b)
    prior_legacy,prior_marker=legacy.read_bytes(),marker().read_bytes()
    atomic=selection._atomic;failed=False
    def fail_after(path,raw):
        nonlocal failed
        atomic(path,raw)
        if path==marker() and not failed:
            failed=True;raise OSError("fixture marker replacement interruption")
    with monkeypatch.context() as m:
        m.setattr(selection,"_atomic",fail_after)
        with pytest.raises(OSError):selection.select_existing(b,confirmed=True)
    assert legacy.read_bytes()==prior_legacy and marker().read_bytes()==prior_marker
    assert selection.select_existing(b,confirmed=True)==b
    assert paths.app_dir()==b and legacy.read_text(encoding="utf-8")==str(b)
    assert not (docs/"Мониторинг дел (CourtMonitor Commercial)").exists()


def test_noncommercial_db_and_overlapping_selection_rejected(workspace):
    docs,own,root=workspace
    noncommercial=existing(root/"unknown",owner=False)
    personal=existing(docs/"Мониторинг дел")
    for p in (noncommercial,personal,own,docs):
        with pytest.raises(selection.ProfileSelectionError):
            selection.select_existing(p,confirmed=True)
    assert not marker().exists() and not (own/"home.txt").exists()


def test_legacy_marker_without_db_is_not_blank_reset(workspace):
    docs,own,root=workspace
    blank=root/"selected-but-missing-db";blank.mkdir()
    (own/"home.txt").write_text(str(blank),encoding="utf-8")
    with pytest.raises(selection.ProfileSelectionError):
        paths.app_dir()
    assert not (blank/"court_monitor.db").exists()
    assert not (docs/"Мониторинг дел (CourtMonitor Commercial)").exists()


def test_override_does_not_change_durable_profile(workspace,monkeypatch):
    _,own,root=workspace
    custom=existing(root/"custom")
    (own/"home.txt").write_text(str(custom),encoding="utf-8")
    assert paths.app_dir()==custom
    before=marker().read_bytes()
    override=root/"isolated-test";monkeypatch.setenv("COURTMON_COMMERCIAL_HOME",str(override))
    assert paths.app_dir()==override
    assert marker().read_bytes()==before and (own/"home.txt").read_text(encoding="utf-8")==str(custom)


def test_hardlinked_profile_db_not_selected(workspace):
    _,own,root=workspace
    a=existing(root/"original")
    alias=root/"alias";alias.mkdir()
    try:os.link(a/"court_monitor.db",alias/"court_monitor.db")
    except OSError:pytest.skip("hardlink unavailable")
    with pytest.raises(selection.ProfileSelectionError):
        selection.select_existing(alias,confirmed=True)
    assert not marker().exists()


def test_gui_selection_requires_explicit_confirmation(monkeypatch,workspace):
    from PySide6.QtWidgets import QFileDialog,QMessageBox
    _,_,root=workspace
    home=existing(root/"existing")
    monkeypatch.setattr(QFileDialog,"getExistingDirectory",lambda *a:str(home))
    monkeypatch.setattr(QMessageBox,"question",lambda *a:QMessageBox.No)
    assert selection.choose_existing_profile() is False and not marker().exists()
    monkeypatch.setattr(QMessageBox,"question",lambda *a:QMessageBox.Yes)
    assert selection.choose_existing_profile() is True
    assert paths.app_dir()==home


def test_duplicate_marker_fields_are_ambiguous(workspace):
    docs,_,root=workspace
    home=existing(root/"existing")
    selection.marker_directory().mkdir()
    marker().write_text('{"schema":1,"home":'+json.dumps(str(home))+',"home":'+json.dumps(str(home))+'}',encoding="utf-8")
    with pytest.raises(selection.ProfileSelectionError):
        paths.app_dir()
    assert not (docs/"Мониторинг дел (CourtMonitor Commercial)").exists()


def test_hardlinked_marker_is_not_trusted(workspace):
    docs,_,root=workspace
    home=existing(root/"existing")
    other=root/"outside-marker.json";other.write_bytes(selection._manifest_bytes(home))
    selection.marker_directory().mkdir()
    try:os.link(other,marker())
    except OSError:pytest.skip("hardlink unavailable")
    before=other.read_bytes()
    with pytest.raises(selection.ProfileSelectionError):
        paths.app_dir()
    assert other.read_bytes()==before
    assert not (docs/"Мониторинг дел (CourtMonitor Commercial)").exists()


def test_explicit_selection_refuses_unconfirmed_sqlite_sidecar(workspace):
    _,own,root=workspace
    home=existing(root/"existing")
    (home/"court_monitor.db-wal").write_bytes(b"fixture unresolved WAL")
    with pytest.raises(selection.ProfileSelectionError):
        selection.select_existing(home,confirmed=True)
    assert not marker().exists() and not (own/"home.txt").exists()
