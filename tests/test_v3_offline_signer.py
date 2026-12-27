"""Synthetic V3 signer integration, no CLI or real signing key."""
import hashlib
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import signed_updates as signed, commercial_package as pkg
from tools.packaging import sign_update_manifest as tool
from test_commercial_package import make, STREAM, BASE, MANIFEST_URL


def public_of(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo)


@pytest.fixture
def local_signer(tmp_path):
    key=Ed25519PrivateKey.generate()
    private=tmp_path/"fixture-update.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    private.chmod(0o600)
    (tmp_path/"fixture-update-public.pem").write_bytes(public_of(key))
    lic=tmp_path/"fixture-license-public.pem"
    lic.write_bytes(public_of(Ed25519PrivateKey.generate()))
    return key,private,lic


def sign_archive(local_signer,path,output,stream=STREAM):
    key,private,lic=local_signer
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    url=f"{BASE}/b42/{digest}/CourtMonitor-commercial-win64.zip"
    return tool.sign_manifest(private,lic,MANIFEST_URL,None,None,path,url,
        "0.70.0",42,output,package_only=True,stream=stream,
        owner_public_key=private.parent/"fixture-update-public.pem")


def test_signs_valid_full_archive_and_refuses_overwrite(tmp_path,local_signer):
    key,_,_=local_signer
    path,_,vid=make(tmp_path,key,package_only=True)
    output=tmp_path/"manifest-v3.json"
    assert sign_archive(local_signer,path,output)==output
    raw=output.read_bytes()
    result=pkg._verify_signing_archive(path,raw,public_key=public_of(key),
        manifest_url=MANIFEST_URL,expected_stream=STREAM)
    assert result.vid==vid
    with pytest.raises(FileExistsError):
        sign_archive(local_signer,path,output)
    assert output.read_bytes()==raw


@pytest.mark.parametrize("variant",["channel","build","bad_hash","wrong_format","extra","duplicate",
                                     "traversal","ads","reserved","symlink"])
def test_malformed_full_archive_never_outputs_manifest(tmp_path,local_signer,variant):
    key,_,_=local_signer
    path,_,_=make(tmp_path,key,variant,package_only=True)
    output=tmp_path/"manifest-v3.json"
    with pytest.raises(pkg.PackageError):
        sign_archive(local_signer,path,output)
    assert not output.exists()


def test_v3_wrong_stream_never_outputs_manifest(tmp_path,local_signer):
    key,_,_=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    output=tmp_path/"manifest-v3.json"
    with pytest.raises(signed.SignedUpdateError):
        sign_archive(local_signer,path,output,STREAM[:3]+("stable",))
    assert not output.exists()


def test_legacy_zip_only_unchanged(tmp_path,local_signer):
    key,private,lic=local_signer
    path=tmp_path/"legacy.zip"
    path.write_bytes(b"PK"+b"x"*signed.MIN_ASSET)
    output=tmp_path/"legacy.json"
    url="https://updates.example.invalid/latest.json"
    args=(private,lic,url,None,None,path,"https://updates.example.invalid/42.zip","0.69.4",42,output)
    tool.sign_manifest(*args,package_only=True)
    tool.sign_manifest(*args,package_only=True)
    assert signed.verify_manifest(output.read_bytes(),public_of(key),url,41)["format"]==signed.PACKAGE_ONLY_FORMAT
