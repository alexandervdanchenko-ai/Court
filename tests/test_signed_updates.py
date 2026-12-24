"""Коммерческая проверка обновлений: только синтетические ключи/ответы."""
import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import build_config as CFG, signed_updates as S, updater as U

MANIFEST = "https://updates.example.invalid/commercial/latest.json"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
EXE = b"MZ" + b"x" * 999998
ZIP = b"PK" + b"y" * 999998


def _date(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _asset(url, data):
    return {"url": url, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _payload():
    return {"format": S.FORMAT, "channel": S.CHANNEL, "version": "0.69.4", "build": 42,
            "issued_at": _date(NOW), "expires_at": _date(NOW + timedelta(days=1)),
            "notes": "synthetic release",
            "assets": {"exe": _asset("https://updates.example.invalid/42.exe", EXE),
                       "package": _asset("https://updates.example.invalid/42.zip", ZIP)}}


def _sign(key, payload):
    return json.dumps({"payload": payload, "signature": base64.b64encode(key.sign(S.canonical(payload))).decode("ascii")})


@pytest.fixture
def channel(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setattr(CFG, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(CFG, "UPDATE_PUBLIC_KEY_PEM", pem)
    monkeypatch.setattr(CFG, "UPDATE_MANIFEST_URL", MANIFEST)
    monkeypatch.setattr(U, "current_build", lambda: 41)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    return key, pem


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status
    def __enter__(self):
        return self
    def __exit__(self, *_a):
        pass
    def iter_content(self, n):
        for i in range(0, len(self.data), n):
            yield self.data[i:i+n]


def test_signed_latest_download_and_reverify_without_token(channel, monkeypatch):
    key, _ = channel
    raw = _sign(key, _payload())
    calls = []
    def fake(session, url, **kwargs):
        assert session.trust_env is False
        calls.append(url)
        assert kwargs["allow_redirects"] is False
        assert "Authorization" not in kwargs["headers"]
        if url == MANIFEST:
            return Response(raw.encode())
        assert url == "https://updates.example.invalid/42.zip"
        return Response(ZIP)
    monkeypatch.setattr(U.requests.Session, "get", fake)
    info = U.latest("secret-should-not-be-sent")
    assert info["download_url"] == info["package"]["download_url"] == "https://updates.example.invalid/42.zip"
    # mutable GUI info cannot redirect the file or replace content hash
    info["package"]["download_url"] = "https://attacker.invalid/evil.zip"
    info["package"]["sha256"] = "0" * 64
    path = U.download(info, "secret-should-not-be-sent", package=True)
    assert path.read_bytes() == ZIP
    assert S.verify_staged(path, 41, True)["build"] == 42
    assert calls == [MANIFEST, "https://updates.example.invalid/42.zip"]
    # Installation remains blocked until separation of the commercial install root.
    with pytest.raises(U.UpdateError, match="подписанного сервиса"):
        U.install_and_restart(path)
    path.write_bytes(b"PK" + b"z" * 999998)
    with pytest.raises(S.SignedUpdateError, match="изменился"):
        S.verify_staged(path, 41, True)


@pytest.mark.parametrize("change", ["channel", "expired", "future", "long", "downgrade", "bool_build",
                                    "url", "http", "credentials", "query", "bad_hash", "bad_size", "version"])
def test_signed_manifest_rejects_bad_fields_even_when_signed(channel, change):
    key, pem = channel
    p = _payload()
    if change == "channel":
        p["channel"] = "personal"
    elif change == "expired":
        p["issued_at"], p["expires_at"] = _date(NOW - timedelta(days=1)), _date(NOW)
    elif change == "future":
        p["issued_at"] = _date(NOW + timedelta(hours=1))
    elif change == "long":
        p["expires_at"] = _date(NOW + timedelta(days=8))
    elif change == "downgrade":
        p["build"] = 40
    elif change == "bool_build":
        p["build"] = True
    elif change == "url":
        p["assets"]["exe"]["url"] = "https://attacker.invalid/p.exe"
    elif change == "http":
        p["assets"]["exe"]["url"] = "http://updates.example.invalid/p.exe"
    elif change == "credentials":
        p["assets"]["exe"]["url"] = "https://user:pass@updates.example.invalid/p.exe"
    elif change == "query":
        p["assets"]["exe"]["url"] = "https://updates.example.invalid/p.exe?token=bad"
    elif change == "bad_hash":
        p["assets"]["exe"]["sha256"] = "xyz"
    elif change == "bad_size":
        p["assets"]["exe"]["size"] = S.MAX_ASSET + 1
    elif change == "version":
        p["version"] = "../bad"
    with pytest.raises(S.SignedUpdateError):
        S.verify_manifest(_sign(key, p), pem, MANIFEST, 41, now=NOW)


def test_wrong_key_tamper_and_duplicate_fields_rejected(channel):
    key, pem = channel
    wrong = Ed25519PrivateKey.generate()
    p = _payload()
    with pytest.raises(S.SignedUpdateError, match="Подпись"):
        S.verify_manifest(_sign(wrong, p), pem, MANIFEST, 41)
    raw = _sign(key, p)
    tampered = json.loads(raw)
    tampered["payload"]["build"] = 99
    with pytest.raises(S.SignedUpdateError, match="Подпись"):
        S.verify_manifest(json.dumps(tampered), pem, MANIFEST, 41)
    duplicate = raw.replace('"payload":', '"payload": {}, "payload":', 1)
    with pytest.raises(S.SignedUpdateError):
        S.verify_manifest(duplicate, pem, MANIFEST, 41)


@pytest.mark.parametrize("variant", ["oversize", "short", "wrong_hash", "redirect", "already_current"])
def test_signed_download_rejects_bad_asset_and_leaves_no_file(channel, monkeypatch, variant):
    key, _ = channel
    raw = _sign(key, _payload())
    data = ZIP + b"z" if variant == "oversize" else ZIP[:-1] if variant == "short" else b"PK"+b"z"*999998 if variant == "wrong_hash" else ZIP
    def fake(session, url, **kwargs):
        assert session.trust_env is False
        assert kwargs["allow_redirects"] is False
        return Response(data, 307 if variant == "redirect" else 200)
    monkeypatch.setattr(U.requests.Session, "get", fake)
    with pytest.raises(S.SignedUpdateError):
        S.download({"_signed_manifest": raw}, 42 if variant == "already_current" else 41, True)
    assert list(S.staging_dir().iterdir()) == []


def test_manifest_redirect_size_limit_and_missing_config(channel, monkeypatch):
    def fake(*_a, **kwargs):
        assert kwargs["allow_redirects"] is False
        return Response(b"x" * (S.MAX_MANIFEST + 1))
    monkeypatch.setattr(U.requests.Session, "get", fake)
    with pytest.raises(U.UpdateError, match="слишком большой"):
        U.latest()
    monkeypatch.setattr(CFG, "UPDATE_MANIFEST_URL", "")
    with pytest.raises(U.UpdateError, match="подписанного сервиса"):
        U.latest()


def test_staging_sidecar_is_required_and_no_replay_after_new_build(channel, monkeypatch):
    key, _ = channel
    raw = _sign(key, _payload())
    monkeypatch.setattr(U.requests.Session, "get", lambda *a, **k: Response(ZIP))
    path = S.download({"_signed_manifest": raw}, 41, True)
    with pytest.raises(S.SignedUpdateError):
        S.verify_staged(path, 42, True)
    S._sidecar(path).unlink()
    with pytest.raises(S.SignedUpdateError):
        S.verify_staged(path, 41, True)


def test_commercial_loose_executable_download_and_staging_denied_before_io(monkeypatch):
    def forbidden(*a, **kw):
        raise AssertionError("Loose EXE must be rejected before config, network or filesystem I/O")
    monkeypatch.setattr(S,"config",forbidden)
    monkeypatch.setattr(S,"staging_dir",forbidden)
    monkeypatch.setattr(S,"_get",forbidden)
    for flag in (False,None,1,"exe"):
        with pytest.raises(S.SignedUpdateError,match="ZIP"):
            S.download({},0,flag)
        with pytest.raises(S.SignedUpdateError,match="ZIP"):
            S.verify_staged("unused.exe",0,flag)


def test_offline_manifest_signing_roundtrip(tmp_path):
    import importlib.util
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "tools" / "packaging" / "sign_update_manifest.py"
    spec = importlib.util.spec_from_file_location("test_sign_update_manifest", script)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    key = Ed25519PrivateKey.generate()
    lic_key = Ed25519PrivateKey.generate()
    private = tmp_path / "synthetic.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    private.chmod(0o600)
    lic = tmp_path / "license-public.pem"
    lic.write_bytes(lic_key.public_key().public_bytes(serialization.Encoding.PEM,
                                                     serialization.PublicFormat.SubjectPublicKeyInfo))
    exe, package, output = tmp_path / "app.exe", tmp_path / "package.zip", tmp_path / "latest.json"
    exe.write_bytes(EXE)
    package.write_bytes(ZIP)
    tool.sign_manifest(private, lic, MANIFEST, exe, "https://updates.example.invalid/42.exe",
                       package, "https://updates.example.invalid/42.zip", "0.69.4", 42, output)
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    result = S.verify_manifest(output.read_bytes(), public, MANIFEST, 41)
    assert result["assets"]["exe"]["sha256"] == hashlib.sha256(EXE).hexdigest()
    assert "PRIVATE KEY" not in output.read_text()
    with pytest.raises(ValueError):
        tool.sign_manifest(private, lic, MANIFEST, exe, "https://updates.example.invalid/42.exe",
                           package, "https://updates.example.invalid/42.zip", "0.69.4", 42, private)


def _package_only_payload():
    p = _payload()
    p["format"] = S.PACKAGE_ONLY_FORMAT
    del p["assets"]["exe"]
    return p


@pytest.mark.parametrize("change", ["legacy_without_exe", "extra_exe", "unknown_format",
                                    "off_origin", "expiry", "downgrade", "digest", "size"])
def test_package_only_format_exact_and_security_unchanged(channel, change):
    key, pem = channel
    p = _package_only_payload()
    if change == "legacy_without_exe":
        p["format"] = S.FORMAT
    elif change == "extra_exe":
        p["assets"]["exe"] = _payload()["assets"]["exe"]
    elif change == "unknown_format":
        p["format"] = "courtmon-update/3"
    elif change == "off_origin":
        p["assets"]["package"]["url"] = "https://other.invalid/file.zip"
    elif change == "expiry":
        p["issued_at"], p["expires_at"] = _date(NOW-timedelta(days=1)), _date(NOW)
    elif change == "downgrade":
        p["build"] = 40
    elif change == "digest":
        p["assets"]["package"]["sha256"] = "wrong"
    elif change == "size":
        p["assets"]["package"]["size"] = True
    with pytest.raises(S.SignedUpdateError):
        S.verify_manifest(_sign(key,p), pem, MANIFEST, 41, now=NOW)


def test_package_only_download_reverify_and_tamper(channel, monkeypatch):
    key, pem = channel
    p = _package_only_payload()
    raw = _sign(key,p)
    calls = []
    def fake(session,url,**kwargs):
        calls.append(url)
        assert not session.trust_env and kwargs["allow_redirects"] is False
        assert "Authorization" not in kwargs["headers"]
        return Response(raw.encode() if url == MANIFEST else ZIP)
    monkeypatch.setattr(U.requests.Session,"get",fake)
    info = U.latest()
    path = U.download(info, package=True)
    assert S.verify_staged(path,41,True)==p
    assert calls == [MANIFEST,p["assets"]["package"]["url"]]
    with pytest.raises(S.SignedUpdateError):
        S.verify_staged(path,42,True)
    tampered = json.loads(raw)
    tampered["payload"]["format"] = S.FORMAT
    with pytest.raises(S.SignedUpdateError,match="Подпись"):
        S.verify_manifest(json.dumps(tampered),pem,MANIFEST,41)
    path.write_bytes(b"PK"+b"z"*999998)
    with pytest.raises(S.SignedUpdateError):
        S.verify_staged(path,41,True)


def test_package_only_signer_explicit_mode_no_exe(tmp_path):
    import importlib.util
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "tools" / "packaging" / "sign_update_manifest.py"
    spec = importlib.util.spec_from_file_location("test_sign_package_only",script)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    key, lic_key = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    private, lic = tmp_path/"fixture.pem",tmp_path/"fixture-license-public.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    private.chmod(0o600)
    lic.write_bytes(lic_key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    package, output = tmp_path/"package.zip",tmp_path/"latest.json"
    package.write_bytes(ZIP)
    args = (package,"https://updates.example.invalid/42.zip","0.69.4",42,output)
    tool.sign_manifest(private,lic,MANIFEST,None,None,*args,package_only=True)
    pem = key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
    result = S.verify_manifest(output.read_bytes(),pem,MANIFEST,41)
    assert result["format"]==S.PACKAGE_ONLY_FORMAT and set(result["assets"])=={"package"}
    assert "PRIVATE KEY" not in output.read_text()
    assert result["assets"]["package"]["sha256"]==hashlib.sha256(ZIP).hexdigest()
    prior = output.read_bytes()
    for exe,url,mode in ((None,None,False),(private,None,True),(None,"https://updates.example.invalid/42.exe",True),(None,None,1)):
        with pytest.raises(ValueError):
            tool.sign_manifest(private,lic,MANIFEST,exe,url,*args,package_only=mode)
        assert output.read_bytes()==prior
