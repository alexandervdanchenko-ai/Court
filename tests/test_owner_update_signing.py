"""Synthetic only; no real key, service, network or production paths."""
import hashlib
import os
from pathlib import Path
import subprocess
import warnings
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from courtmon import signed_updates as signed
from tools.packaging import owner_update_signing as owner
from tools.packaging import init_owner_update_signer as init
from tools.packaging import sign_update_manifest as tool

PASS = b"fixture-only-passphrase"
CURRENT = "S-1-5-21-100-200-300-1001"


def acl_fixture():
    return {"current":CURRENT,"owner":CURRENT,"protected":True,
            "rules":[{"sid":CURRENT,"type":0,"inheritance":3},
                     {"sid":owner.SYSTEM_SID,"type":0,"inheritance":3}]}


@pytest.mark.parametrize("change",[
    {"protected":False},{"owner":"S-1-5-21-1"},{"rules":[]},
    {"rules":[{"sid":"S-1-1-0","type":0,"inheritance":3}]},
    {"rules":[{"sid":CURRENT,"type":0,"inheritance":0}]},
    {"rules":[{"sid":CURRENT,"type":"0","inheritance":3}]},
])
def test_acl_rejects_non_owner_or_unprotected(tmp_path,monkeypatch,change):
    monkeypatch.setattr(owner,"_read_windows_acl",lambda p:{**acl_fixture(),**change})
    with pytest.raises(ValueError):
        owner._verify_acl(tmp_path,directory=True)


def test_acl_exact_sid_only(tmp_path,monkeypatch):
    monkeypatch.setattr(owner,"_read_windows_acl",lambda p:acl_fixture())
    owner._verify_acl(tmp_path,directory=True)


def test_hidden_prompt_refuses_echo_and_redirect(monkeypatch):
    fake=Mock();fake.isatty.return_value=False
    monkeypatch.setattr(owner.sys,"stdin",fake)
    secret=Mock(return_value=PASS.decode())
    monkeypatch.setattr(owner.getpass,"getpass",secret)
    with pytest.raises(ValueError):
        owner.hidden_passphrase()
    secret.assert_not_called()
    fake.isatty.return_value=True
    monkeypatch.setattr(owner.sys,"stderr",fake)
    def fallback(prompt):
        warnings.warn("synthetic warning",owner.getpass.GetPassWarning)
        raise AssertionError("Echo fallback reached")
    monkeypatch.setattr(owner.getpass,"getpass",fallback)
    with pytest.raises(ValueError):
        owner.hidden_passphrase()


def test_hidden_prompt_confirmation(monkeypatch):
    fake=Mock();fake.isatty.return_value=True
    monkeypatch.setattr(owner.sys,"stdin",fake)
    monkeypatch.setattr(owner.sys,"stderr",fake)
    monkeypatch.setattr(owner.getpass,"getpass",Mock(side_effect=[PASS.decode(),PASS.decode()]))
    assert owner.hidden_passphrase(confirm=True)==PASS
    monkeypatch.setattr(owner.getpass,"getpass",Mock(side_effect=[PASS.decode(),"different-fixture-passphrase"]))
    with pytest.raises(ValueError):
        owner.hidden_passphrase(confirm=True)


def test_encrypted_initializer_recovery_and_signed_manifest(tmp_path):
    private=tmp_path/"fixture-encrypted.pem"
    public=tmp_path/"fixture-public.pem"
    recovered=tmp_path/"fixture-recovered.pem"
    init.create_encrypted(private,PASS)
    original=private.read_bytes()
    assert original.startswith(b"-----BEGIN " + b"ENCRYPTED PRIVATE KEY-----")
    with pytest.raises(TypeError):
        serialization.load_pem_private_key(original,password=None)
    with pytest.raises(ValueError):
        init.export_public(private,public,b"incorrect-fixture-secret")
    assert not public.exists()
    fingerprint=init.export_public(private,public,PASS)
    assert fingerprint==hashlib.sha256(public.read_bytes()).hexdigest()
    assert init.export_public(private,recovered,PASS)==fingerprint
    assert recovered.read_bytes()==public.read_bytes()
    with pytest.raises(FileExistsError):
        init.create_encrypted(private,PASS)
    with pytest.raises(FileExistsError):
        init.export_public(private,public,PASS)
    assert private.read_bytes()==original
    license_pub=tmp_path/"fixture-license-public.pem"
    license_pub.write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    package=tmp_path/"fixture.zip"
    package.write_bytes(b"PK"+b"x"*signed.MIN_ASSET)
    output=tmp_path/"manifest.json"
    url="https://updates.example.invalid/latest.json"
    args=(private,license_pub,url,None,None,package,
          "https://updates.example.invalid/42.zip","0.69.4",42,output)
    with pytest.raises(TypeError):
        tool.sign_manifest(*args,package_only=True)
    with pytest.raises(ValueError):
        tool.sign_manifest(*args,package_only=True,key_password=b"incorrect-fixture-secret")
    assert not output.exists()
    tool.sign_manifest(*args,package_only=True,key_password=PASS)
    manifest=signed.verify_manifest(output.read_bytes(),public.read_bytes(),url,41)
    assert manifest["format"]==signed.PACKAGE_ONLY_FORMAT
    assert manifest["assets"]["package"]["sha256"]==hashlib.sha256(package.read_bytes()).hexdigest()
    assert PASS not in output.read_bytes() and b"PRIVATE KEY" not in output.read_bytes()


@pytest.mark.skipif(os.name!="nt",reason="Native Windows ACL")
def test_native_acl_and_encrypted_key_in_protected_synthetic_folder(tmp_path,monkeypatch):
    # This ACL change is limited to one newly created pytest temporary directory.
    import ctypes
    folder=tmp_path/owner.DIRECTORY_NAME
    folder.mkdir()
    assert folder.parent==tmp_path
    data=owner._read_windows_acl(folder)
    assert data["owner"]==data["current"]
    # No production profile is accessed; the actual current user owns this fixture.
    buffer=ctypes.create_unicode_buffer(32768)
    assert 0<ctypes.windll.kernel32.GetSystemDirectoryW(buffer,len(buffer))<len(buffer)
    icacls=Path(buffer.value)/"icacls.exe"
    rule="*"+data["current"]+":(OI)(CI)F"
    for args in (["/grant:r",rule], ["/inheritance:r"]):
        subprocess.run([str(icacls),str(folder),*args],env=dict(os.environ,CM_OWNER_ACL_FIXTURE=str(folder)),stdin=subprocess.DEVNULL,
            capture_output=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW,check=True)
    monkeypatch.setattr(owner,"_local_appdata",lambda:tmp_path)
    assert owner.owner_directory()==folder
    private=owner.owner_private_path(must_exist=False)
    init.create_encrypted(private,PASS)
    assert owner.owner_private_path()==private
    assert private.read_bytes().startswith(b"-----BEGIN " + b"ENCRYPTED PRIVATE KEY-----")


def test_cli_prompt_only_for_verified_fixed_owner_path(tmp_path,monkeypatch):
    private=tmp_path/owner.PRIVATE_NAME
    public=tmp_path/"license-public.pem"
    package=tmp_path/"fixture.zip"
    output=tmp_path/"latest.json"
    call=Mock(return_value=output)
    prompt=Mock(return_value=PASS)
    monkeypatch.setattr(owner,"owner_private_path",lambda:private)
    monkeypatch.setattr(owner,"hidden_passphrase",prompt)
    monkeypatch.setattr(tool,"sign_manifest",call)
    argv=["sign_update_manifest.py","--private-key",str(private),
          "--license-public-key",str(public),"--manifest-url","https://updates.example.invalid/latest.json",
          "--package",str(package),"--package-url","https://updates.example.invalid/42.zip",
          "--version","0.69.4","--build","42","--output",str(output),"--package-only","--prompt-passphrase"]
    monkeypatch.setattr(tool.sys,"argv",argv)
    tool.main()
    prompt.assert_called_once_with()
    assert call.call_args.kwargs["key_password"]==PASS
    assert "prompt_passphrase" not in call.call_args.kwargs
    prompt.reset_mock()
    call.reset_mock()
    argv[2]=str(tmp_path/"foreign.pem")
    with pytest.raises(SystemExit):
        tool.main()
    prompt.assert_not_called()
    call.assert_not_called()
