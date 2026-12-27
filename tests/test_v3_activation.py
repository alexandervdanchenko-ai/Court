"""Synthetic V3 activation and protected history only: no installed product or network."""
import base64
import json
import shutil

import pytest

from courtmon import build_config as cfg, commercial_install as install
from courtmon import commercial_package as package, layout, signed_updates as signed
from test_commercial_package import key,make,as_v3,STREAM,MANIFEST_URL
from test_commercial_install import setup_fixture,ok


@pytest.fixture
def initial_v3(tmp_path,key,monkeypatch):
    root,vid,staging=setup_fixture(tmp_path,key,monkeypatch)
    assert install.seed_initial(root,vid,41)==vid
    monkeypatch.setattr(cfg,"UPDATE_EXPECTED_STREAM",STREAM)
    monkeypatch.setattr(cfg,"UPDATE_MANIFEST_URL",MANIFEST_URL)
    return root,vid


def staged_v3(tmp_path,key,build,legacy=False,expired=False):
    path,raw,vid=make(tmp_path,key,build=build,expired=expired,package_only=True)
    target=signed.staging_dir()/(vid+".zip")
    shutil.copyfile(path,target)
    signed._sidecar(target).write_bytes(raw if legacy else as_v3(raw,key))
    return target,vid


def test_v3_activation_history_legacy_rollback_and_forward_recovery(tmp_path,key,initial_v3):
    root,old=initial_v3
    target,vid=staged_v3(tmp_path,key,42)
    assert install.activate(target,root,old,41,[ok])==vid
    assert install.verify_active_history(root)==vid
    assert install.verify_active_identity(root,42)[0]==42
    assert install.rollback(root,[ok])==(vid,old)
    assert install.verify_active_history(root)==old
    assert vid in layout.read_rejected(root)
    with pytest.raises(install.InstallError):
        install.activate(target,root,old,41,[ok])
    recovered,v43=staged_v3(tmp_path,key,43)
    assert install.activate(recovered,root,old,41,[ok])==v43
    assert install.verify_active_history(root)==v43


@pytest.mark.parametrize("legacy,expired,build",[(True,False,42),(False,True,42),(False,False,41)])
def test_v3_fresh_activation_rejects_bad_envelope(tmp_path,key,initial_v3,legacy,expired,build):
    root,old=initial_v3
    target,vid=staged_v3(tmp_path,key,build,legacy=legacy,expired=expired)
    before=layout.read_pointer(root)
    with pytest.raises((signed.SignedUpdateError,install.InstallError)):
        install.activate(target,root,old,41,[ok])
    assert layout.read_pointer(root)==before==old


def test_v3_activation_checks_current_protected_history(tmp_path,key,initial_v3):
    root,old=initial_v3
    target,vid=staged_v3(tmp_path,key,42)
    (root/layout.VERSIONS/old/layout.exe_name(old)).write_bytes(b"tamper")
    with pytest.raises(package.PackageError):
        install.activate(target,root,old,41,[ok])
    assert layout.read_pointer(root)==old


def test_v3_failed_check_then_retry_exact_manifest_only(tmp_path,key,initial_v3):
    root,old=initial_v3
    target,vid=staged_v3(tmp_path,key,42)
    def fail(*_):
        return "synthetic backup denied"
    with pytest.raises(install.InstallError):
        install.activate(target,root,old,41,[fail])
    original=signed._sidecar(target).read_bytes()
    p=json.loads(original)["payload"]
    p["notes"]="same archive, conflicting metadata"
    signed._sidecar(target).write_bytes(json.dumps({"payload":p,"signature":base64.b64encode(
         key.sign(signed.canonical(p))).decode()}).encode())
    with pytest.raises(install.InstallError):
        install.activate(target,root,old,41,[ok])
    assert layout.read_pointer(root)==old
    signed._sidecar(target).write_bytes(original)
    assert install.activate(target,root,old,41,[ok])==vid


def test_v3_protected_history_rejects_wrong_pinned_channel(tmp_path,key,initial_v3,monkeypatch):
    root,old=initial_v3
    target,vid=staged_v3(tmp_path,key,42)
    assert install.activate(target,root,old,41,[ok])==vid
    new_stream=STREAM[:3]+("stable",)
    monkeypatch.setattr(cfg,"UPDATE_EXPECTED_STREAM",new_stream)
    monkeypatch.setattr(cfg,"UPDATE_MANIFEST_URL",MANIFEST_URL.replace("/beta/","/stable/"))
    with pytest.raises(signed.SignedUpdateError):
        install.verify_active_history(root)


@pytest.mark.parametrize("damage",["metadata","missing_metadata","executable"])
def test_v3_rollback_recovers_damaged_current_install(tmp_path,key,initial_v3,damage):
    root,old=initial_v3
    target,vid=staged_v3(tmp_path,key,42)
    assert install.activate(target,root,old,41,[ok])==vid
    directory=root/layout.VERSIONS/vid
    if damage=="metadata":
        (directory/layout.MANIFEST).write_text('{"channel":"personal","build":1}',encoding="utf-8")
    elif damage=="missing_metadata":
        (directory/layout.MANIFEST).unlink()
    else:
        (directory/layout.exe_name(vid)).write_bytes(b"damaged")
    assert install.rollback(root,[ok])==(vid,old)
    assert install.verify_active_history(root)==old
    # Fresh forward-number recovery still checks the restored signed history.
    recovered,v43=staged_v3(tmp_path,key,43)
    assert install.activate(recovered,root,old,41,[ok])==v43
    assert install.verify_active_history(root)==v43


@pytest.mark.parametrize("damage",["missing","archive","signature","wrong_identity"])
def test_v3_rollback_rejects_untrusted_current_history(tmp_path,key,initial_v3,damage):
    root,old=initial_v3
    target,vid=staged_v3(tmp_path,key,42)
    assert install.activate(target,root,old,41,[ok])==vid
    folder=root/install.HISTORY/vid
    if damage=="missing":
        (folder/"package.zip").unlink()
    elif damage=="archive":
        (folder/"package.zip").write_bytes(b"damaged")
    elif damage=="signature":
        (folder/"manifest.json").write_bytes(b"{}")
    else:
        source=root/install.HISTORY/old
        shutil.copyfile(source/"manifest.json",folder/"manifest.json")
        shutil.copyfile(source/"package.zip",folder/"package.zip")
    before=layout.read_pointer(root)
    with pytest.raises((signed.SignedUpdateError,package.PackageError,install.InstallError)):
        install.rollback(root,[ok])
    assert layout.read_pointer(root)==before==vid


def test_v3_rollback_order_uses_signed_history_not_inner_build(tmp_path,key,initial_v3):
    root,old=initial_v3
    target,v42=staged_v3(tmp_path,key,42)
    assert install.activate(target,root,old,41,[ok])==v42
    # Keep a later signed history/candidate without activating it.
    future,v43=staged_v3(tmp_path,key,43)
    def fail(*_):
        return "synthetic backup denied"
    with pytest.raises(install.InstallError):
        install.activate(future,root,v42,42,[fail])
    layout.write_pointer(root,v43,layout.PREVIOUS)
    # An untrusted inflated build cannot make the newer archive a rollback.
    manifest_path=root/layout.VERSIONS/v42/layout.MANIFEST
    inner=json.loads(manifest_path.read_text(encoding="utf-8"))
    inner["build"]=100000
    manifest_path.write_text(json.dumps(inner),encoding="utf-8")
    with pytest.raises(install.InstallError):
        install.rollback(root,[ok])
    assert layout.read_pointer(root)==v42
