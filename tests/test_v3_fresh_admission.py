"""V3 fresh metadata and staging only; production activation unchanged."""
from pathlib import Path
import json
import base64

import pytest

from courtmon import build_config as cfg, signed_updates as signed
from courtmon import commercial_install as install, layout
from tools.packaging import generate_build_config as gen
from test_commercial_package import key, make, as_v3, STREAM, MANIFEST_URL
from test_commercial_install import setup_fixture


@pytest.fixture
def v3_config(monkeypatch,key):
    monkeypatch.setattr(cfg,"UPDATE_EXPECTED_STREAM",STREAM)
    monkeypatch.setattr(cfg,"UPDATE_MANIFEST_URL",MANIFEST_URL)
    return key


def test_v3_generator_explicit_compile_time_and_legacy_default():
    old=gen.render(b"test-public","https://example.invalid",commercial=True)
    assert "UPDATE_EXPECTED_STREAM" not in old
    new=gen.render(b"test-public","https://example.invalid",commercial=True,build=42,
         update_pem=b"test-update",update_manifest=MANIFEST_URL,update_expected_stream=STREAM)
    assert f"UPDATE_EXPECTED_STREAM = {STREAM!r}" in new
    with pytest.raises(ValueError):
        gen.render(b"test-public","https://example.invalid",commercial=True,build=42,
            update_pem=b"test-update",update_manifest=MANIFEST_URL+"?",update_expected_stream=STREAM)


@pytest.mark.parametrize("delimiter",["?","#"])
def test_empty_query_fragment_literals_rejected(tmp_path,v3_config,delimiter):
    path,raw,_=make(tmp_path,v3_config,package_only=True)
    v3=as_v3(raw,v3_config)
    pub=cfg.UPDATE_PUBLIC_KEY_PEM
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_manifest(v3,pub,MANIFEST_URL+delimiter,41,expected_stream=STREAM)
    p=json.loads(v3)["payload"]
    p["assets"]["package"]["url"]+=delimiter
    broken=json.dumps({"payload":p,"signature":base64.b64encode(
         v3_config.sign(signed.canonical(p))).decode()})
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_fresh_manifest(broken,41)


def test_fresh_no_legacy_fallback(tmp_path,v3_config,monkeypatch):
    path,raw,_=make(tmp_path,v3_config,package_only=True)
    monkeypatch.setattr(signed,"_read_manifest",lambda url:raw)
    with pytest.raises(signed.SignedUpdateError):
        signed.latest(41)
    with pytest.raises(signed.SignedUpdateError):
        signed.download({"_signed_manifest":raw},41,True)


def test_fresh_staged_zip_and_strict_newer(tmp_path,v3_config,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    path,raw,vid=make(tmp_path,v3_config,package_only=True)
    v3=as_v3(raw,v3_config)
    target=signed.staging_dir()/(vid+".zip")
    target.write_bytes(path.read_bytes())
    signed._sidecar(target).write_bytes(v3)
    assert signed.verify_staged(target,41,True)["build"]==42
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_staged(target,42,True)
    with pytest.raises(signed.SignedUpdateError):
        signed.download({"_signed_manifest":v3},42,True)
    signed._sidecar(target).write_bytes(raw)
    with pytest.raises(signed.SignedUpdateError):
        signed.verify_staged(target,41,True)


def test_same_build_matches_real_verified_legacy_history(tmp_path,key,monkeypatch):
    root,vid,staging=setup_fixture(tmp_path,key,monkeypatch)
    assert install.seed_initial(root,vid,41)==vid
    legacy=(root/install.HISTORY/vid/"manifest.json").read_bytes()
    v3=as_v3(legacy,key)
    monkeypatch.setattr(cfg,"UPDATE_EXPECTED_STREAM",STREAM)
    monkeypatch.setattr(cfg,"UPDATE_MANIFEST_URL",MANIFEST_URL)
    monkeypatch.setattr(layout,"version_root",lambda:root)
    monkeypatch.setattr(signed,"_read_manifest",lambda url:v3)
    assert signed.latest(41)["build"]==41
    p=json.loads(v3)["payload"]
    asset=p["assets"]["package"]
    assert install.verify_active_identity(root,41)==(41,p["version"],asset["size"],asset["sha256"])
    # Correctly signed metadata with conflicting artifact identity fails closed.
    asset["sha256"]="a"*64
    asset["url"]=f"{MANIFEST_URL.rsplit('/',1)[0]}/b41/{asset['sha256']}/CourtMonitor-commercial-win64.zip"
    changed=json.dumps({"payload":p,"signature":base64.b64encode(key.sign(signed.canonical(p))).decode()})
    monkeypatch.setattr(signed,"_read_manifest",lambda url:changed)
    with pytest.raises(signed.SignedUpdateError):
        signed.latest(41)
    # Even matching metadata cannot bypass tampered installed file verification.
    monkeypatch.setattr(signed,"_read_manifest",lambda url:v3)
    (root/layout.VERSIONS/vid/layout.exe_name(vid)).write_bytes(b"tamper")
    with pytest.raises(signed.SignedUpdateError):
        signed.latest(41)


def test_v3_fresh_download_uses_only_verified_url(tmp_path,v3_config,monkeypatch):
    from contextlib import contextmanager
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    path,raw,vid=make(tmp_path,v3_config,package_only=True)
    v3=as_v3(raw,v3_config)
    expected=json.loads(v3)["payload"]["assets"]["package"]["url"]
    calls=[]
    class FixtureResponse:
        status_code=200
        def iter_content(self,n):
            data=path.read_bytes()
            for offset in range(0,len(data),n):
                yield data[offset:offset+n]
    @contextmanager
    def fake_get(url):
        calls.append(url)
        assert url==expected
        yield FixtureResponse()
    monkeypatch.setattr(signed,"_get",fake_get)
    monkeypatch.setattr(signed,"_read_manifest",lambda url:v3)
    info=signed.latest(41)
    info["download_url"]="https://invalid.example.invalid/alternate.zip"
    target=signed.download(info,41,True)
    assert calls==[expected]
    assert target.read_bytes()==path.read_bytes()
    assert signed.verify_staged(target,41,True)["build"]==42
