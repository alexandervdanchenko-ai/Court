"""Диагностика: локальные проверки, внешних запросов нет."""
import pytest

from courtmon import diag, license as lic

KEY = "A1" + "b" * 58


class Settings:
    def __init__(self, server="https://example.invalid", key=KEY):
        self.data = {lic.SETTING_SERVER: server, lic.SETTING_KEY: key,
                     lic.SETTING_ENABLED: "1", diag.SETTING_SEND: "1", "install_id": "test"}

    def get_setting(self, name, default=""):
        return self.data.get(name, default)


@pytest.mark.parametrize("server", ["http://example.invalid", "https://user:pass@example.invalid",
                                    "https://example.invalid?key=foo", "ftp://example.invalid"])
def test_diag_rejects_unsafe_urls(monkeypatch, server):
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("unexpected request"))
    assert not diag.report(Settings(server), "test", "synthetic")[0]


def test_diag_no_redirect_and_scrubs_activation_key(monkeypatch):
    import requests
    class Response:
        status_code = 307

    def fake(url, **kwargs):
        assert url == "https://example.invalid/api/diag"
        assert kwargs["allow_redirects"] is False
        assert kwargs["json"]["key"] == KEY
        assert KEY not in kwargs["json"]["message"]
        return Response()
    monkeypatch.setattr(requests, "post", fake)
    assert not diag.report(Settings(), "test", "synthetic " + KEY)[0]


def test_diag_requires_confirmation_and_explicit_consent(monkeypatch):
    import requests
    class Response:
        status_code = 200
        def json(self):
            return {"ok": True}

    calls = []
    def fake(*a, **k):
        calls.append(k)
        return Response()
    monkeypatch.setattr(requests, "post", fake)
    db = Settings()
    db.data[diag.SETTING_SEND] = "0"
    assert not diag.report(db, "test", "synthetic")[0]
    assert not calls
    db.data[diag.SETTING_SEND] = "1"
    assert diag.report(db, "test", "synthetic")[0]
    assert len(calls) == 1


def test_diag_masks_common_secret_formats():
    secret = "ghp_" + "Z" * 36
    bearer = "Bearer " + "x" * 32
    result = diag.sanitize(secret + " " + bearer)
    assert secret not in result and bearer not in result
