"""Synthetic signed package, strict inner manifest and installed file checks."""
import base64
import hashlib
import json
import stat
import zipfile
from datetime import datetime,timedelta,timezone

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import build_config as cfg, layout, signed_updates as signed
from courtmon import commercial_package as pkg


@pytest.fixture
def key(monkeypatch):
    private=Ed25519PrivateKey.generate()
    monkeypatch.setattr(cfg,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(cfg,"UPDATE_PUBLIC_KEY_PEM",private.public_key().public_bytes(
        serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(cfg,"UPDATE_MANIFEST_URL","https://updates.example.invalid/latest.json")
    return private


def make(tmp_path,key,variant=None,build=42,expired=False,package_only=False):
    version="0.70.0"
    vid=layout.vid_for(version,build)
    exe=layout.exe_name(vid)
    launcher=layout.LAUNCHER_IN_VERSION
    files={exe:b"MZ"+b"x"*1000000,launcher:b"MZ launcher","_internal/example.dll":b"test"}
    inner={"schema":1,"app":"CourtMonitor","version":version,"build":build,"vid":vid,
           "exe":exe,"launcher":launcher,"db_schema":10,"db_min_reader":9,"channel":signed.CHANNEL,
           "files":{rel:[len(b),hashlib.sha256(b).hexdigest()] for rel,b in files.items()}}
    if variant=="channel":
        inner["channel"]="personal"
    if variant=="build":
        inner["build"]=build+1
    if variant=="bad_hash":
        inner["files"][exe][1]="0"*64
    if variant=="wrong_format":
        files[launcher]=b"no launcher"
        inner["files"][launcher]=[len(files[launcher]),hashlib.sha256(files[launcher]).hexdigest()]
    path=tmp_path/(f"candidate-{build}.zip")
    with zipfile.ZipFile(path,"w",zipfile.ZIP_STORED) as z:
        for rel,data in files.items():
            z.writestr(vid+"/"+rel,data)
        z.writestr(vid+"/manifest.json",json.dumps(inner))
        if variant=="extra":
            z.writestr(vid+"/unsigned.dll",b"extra")
        if variant=="duplicate":
            z.writestr(vid+"/"+exe.upper(),b"collision")
        if variant=="traversal":
            z.writestr(vid+"/../outside.exe",b"outside")
        if variant=="ads":
            z.writestr(vid+"/file.txt:secret",b"ads")
        if variant=="reserved":
            z.writestr(vid+"/CON.txt",b"reserved")
        if variant=="symlink":
            info=zipfile.ZipInfo(vid+"/link")
            info.create_system=3
            info.external_attr=(stat.S_IFLNK|0o777)<<16
            z.writestr(info,"../../outside")
    data=path.read_bytes()
    now=datetime.now(timezone.utc).replace(microsecond=0)
    if expired:
        now-=timedelta(days=2)
    def asset(name,b):
        return {"url":"https://updates.example.invalid/"+name,"size":len(b),"sha256":hashlib.sha256(b).hexdigest()}
    payload={"format":signed.FORMAT,"channel":signed.CHANNEL,"version":version,"build":build,
             "issued_at":now.strftime("%Y-%m-%dT%H:%M:%SZ"),
             "expires_at":(now+timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "assets":{"exe":asset("exe",files[exe]),"package":asset("zip",data)}}
    if package_only:
        payload["format"]=signed.PACKAGE_ONLY_FORMAT
        del payload["assets"]["exe"]
    raw=json.dumps({"payload":payload,"signature":base64.b64encode(key.sign(signed.canonical(payload))).decode()}).encode()
    return path,raw,vid


@pytest.mark.parametrize("package_only",[False,True])
def test_verified_extraction_and_installed_tamper(tmp_path,key,package_only):
    path,raw,vid=make(tmp_path,key,package_only=package_only)
    dest=tmp_path/vid
    result=pkg.verify_archive(path,raw,41,dest)
    assert result.vid==vid
    pkg.verify_installed(dest,result)
    (dest/"_internal"/"new.dll").write_bytes(b"unexpected")
    with pytest.raises(pkg.PackageError):
        pkg.verify_installed(dest,result)
    (dest/"_internal"/"new.dll").unlink()
    (dest/"_internal"/"example.dll").write_bytes(b"evil")
    with pytest.raises(pkg.PackageError):
        pkg.verify_installed(dest,result)


@pytest.mark.parametrize("variant",["channel","build","bad_hash","wrong_format","extra","duplicate",
                                     "traversal","ads","reserved","symlink"])
def test_signed_malformed_zip_fails_closed(tmp_path,key,variant):
    path,raw,vid=make(tmp_path,key,variant)
    dest=tmp_path/vid
    with pytest.raises(pkg.PackageError):
        pkg.verify_archive(path,raw,41,dest)
    assert not dest.exists() and not (tmp_path/"outside.exe").exists()


@pytest.mark.parametrize("package_only",[False,True])
def test_expired_history_only_and_wrong_archive(tmp_path,key,package_only):
    path,raw,vid=make(tmp_path,key,expired=True,package_only=package_only)
    with pytest.raises(signed.SignedUpdateError):
        pkg.verify_archive(path,raw,41)
    assert pkg.verify_archive(path,raw,0,historical=True).vid==vid
    path.write_bytes(path.read_bytes()+b"changed")
    with pytest.raises(pkg.PackageError):
        pkg.verify_archive(path,raw,0,historical=True)


def test_refuse_nonempty_target(tmp_path,key):
    path,raw,vid=make(tmp_path,key)
    dest=tmp_path/vid
    dest.mkdir()
    (dest/"sentinel").write_text("leave intact")
    with pytest.raises(pkg.PackageError):
        pkg.verify_archive(path,raw,41,dest)
    assert (dest/"sentinel").read_text()=="leave intact"


# V3 offline signing preflight. Existing v1/v2 runtime tests above unchanged.
STREAM=("courtmonitor-commercial","windows","x64","beta")
BASE="https://updates.example.invalid/updates/v3/" + "/".join(STREAM)
MANIFEST_URL=BASE+"/manifest.json"


def as_v3(raw,key):
    p=json.loads(raw)["payload"]
    p.update(format=signed.STREAM_FORMAT,product=STREAM[0],platform=STREAM[1],
        architecture=STREAM[2],channel=STREAM[3],artifact_kind=signed.STREAM_ARTIFACT_KIND,
        notes="Synthetic V3 package")
    p["assets"].pop("exe",None)
    asset=p["assets"]["package"]
    asset["url"]=f"{BASE}/b{p['build']}/{asset['sha256']}/CourtMonitor-commercial-win64.zip"
    return json.dumps({"payload":p,"signature":base64.b64encode(
        key.sign(signed.canonical(p))).decode()}).encode()


def pub_of(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo)


def check_v3(path,raw,key,stream=STREAM):
    return pkg._verify_signing_archive(path,raw,public_key=pub_of(key),
        manifest_url=MANIFEST_URL,expected_stream=stream)


def test_v3_signing_archive_no_runtime_config_no_extraction(tmp_path,key,monkeypatch):
    path,raw,vid=make(tmp_path,key,package_only=True)
    raw=as_v3(raw,key)
    def runtime_config_forbidden():
        pytest.fail("Signing preflight must not load runtime config")
    monkeypatch.setattr(signed,"config",runtime_config_forbidden)
    before=set(tmp_path.iterdir())
    result=check_v3(path,raw,key)
    assert result.vid==vid and result.build==42
    assert set(tmp_path.iterdir())==before


@pytest.mark.parametrize("variant",["channel","build","bad_hash","wrong_format","extra","duplicate",
                                     "traversal","ads","reserved","symlink"])
def test_v3_signing_archive_checks_every_member(tmp_path,key,variant):
    path,raw,vid=make(tmp_path,key,variant,package_only=True)
    before=set(tmp_path.iterdir())
    with pytest.raises(pkg.PackageError):
        check_v3(path,as_v3(raw,key),key)
    assert set(tmp_path.iterdir())==before


def test_v3_signing_preflight_refuses_wrong_key_scope_expiry_and_legacy(tmp_path,key):
    path,raw,vid=make(tmp_path,key,package_only=True)
    v3=as_v3(raw,key)
    other=Ed25519PrivateKey.generate()
    with pytest.raises(signed.SignedUpdateError):
        check_v3(path,v3,other)
    with pytest.raises(signed.SignedUpdateError):
        check_v3(path,v3,key,STREAM[:3]+("stable",))
    with pytest.raises(signed.SignedUpdateError):
        check_v3(path,raw,key)
    path,expired,vid=make(tmp_path,key,expired=True,package_only=True)
    with pytest.raises(signed.SignedUpdateError):
        check_v3(path,as_v3(expired,key),key)


def test_v3_signing_preflight_detects_outer_hash_change(tmp_path,key):
    path,raw,vid=make(tmp_path,key,package_only=True)
    v3=as_v3(raw,key)
    path.write_bytes(path.read_bytes()+b"changed")
    with pytest.raises(pkg.PackageError):
        check_v3(path,v3,key)


def test_runtime_default_still_refuses_v3(tmp_path,key):
    path,raw,vid=make(tmp_path,key,package_only=True)
    with pytest.raises(signed.SignedUpdateError):
        pkg.verify_archive(path,as_v3(raw,key),41)
