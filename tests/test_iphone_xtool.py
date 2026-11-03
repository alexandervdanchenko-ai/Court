"""Установка приложения для iPhone через xtool: выбор сборки в выпусках, проверка загрузки, скрипты установщика."""
import hashlib

import pytest

from courtmon import iphone_xtool as X


def _asset(name="CourtMobile.ipa", uploader="github-actions[bot]", digest="sha256:" + "a" * 64):
    return {"name": name, "url": f"https://api/{name}", "browser_download_url": f"https://dl/{name}",
            "uploader": {"login": uploader}, "digest": digest, "size": 3_000_000}


class _R:
    def __init__(self, data=None, status=200, body=b""):
        self._d, self.status_code, self.body = data, status, body
        self.headers = {"Content-Length": str(len(body))}

    def json(self):
        return self._d

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        yield self.body


def test_latest_ipa_picks_newest_trusted_build(monkeypatch):
    rels = [
        {"tag_name": "v0.56.0-build900", "assets": [_asset("CourtMonitor.exe")]},
        {"tag_name": "ios-build41", "assets": [_asset(uploader="someone")]},          # загружен вручную
        {"tag_name": "ios-build40", "assets": [_asset(digest="")]},                  # без контрольной суммы
        {"tag_name": "ios-build38", "assets": [_asset()]},
        {"tag_name": "ios-build39", "draft": True, "assets": [_asset()]},
        {"tag_name": "ios-build37", "assets": [_asset()]},
    ]
    monkeypatch.setattr(X.requests, "get", lambda *a, **k: _R(rels))
    info = X.latest_ipa("tok")
    assert info["build"] == 38 and info["tag"] == "ios-build38" and info["sha256"] == "a" * 64


def test_latest_ipa_errors(monkeypatch):
    monkeypatch.setattr(X.requests, "get", lambda *a, **k: _R([], status=404))
    with pytest.raises(X.IphoneError, match="токен"):
        X.latest_ipa("")
    monkeypatch.setattr(X.requests, "get", lambda *a, **k: _R([{"tag_name": "v1-build1", "assets": []}]))
    with pytest.raises(X.IphoneError, match="ios-build"):
        X.latest_ipa("")


def test_download_checks_zip_and_checksum(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    body = b"PK\x03\x04" + b"\0" * 300_000
    monkeypatch.setattr(X.requests, "get", lambda *a, **k: _R(body=body))
    info = {"download_url": "u", "asset_url": "a", "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    p = X.download_ipa(info)
    assert p.name == "CourtMobile.ipa" and p.read_bytes() == body
    with pytest.raises(X.IphoneError, match="Контрольная сумма"):
        X.download_ipa(dict(info, sha256="0" * 64), token="t")
    monkeypatch.setattr(X.requests, "get", lambda *a, **k: _R(body=b"MZ" + b"\0" * 300_000))
    with pytest.raises(X.IphoneError, match="повреждён"):
        X.download_ipa(info)


def test_stage_scripts_lf_for_linux(tmp_path):
    ps1 = X.stage_scripts(tmp_path)
    assert ps1.name == "ustanovka-iphone.ps1" and ps1.read_bytes()[:3] == b"\xef\xbb\xbf"   # BOM: кириллица в PowerShell 5.1
    sh = (tmp_path / "wsl-xtool.sh").read_bytes()
    assert b"\r\n" not in sh and b"xtool install" in sh


def test_launch_only_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(X.sys, "platform", "linux")
    with pytest.raises(X.IphoneError, match="Windows"):
        X.launch(tmp_path / "a.ps1", tmp_path / "b.ipa")
