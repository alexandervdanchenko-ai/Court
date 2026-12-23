"""Credentialed receipt fetch stays inside the verified GAS history endpoint."""
from pathlib import Path
from unittest.mock import MagicMock
from contextlib import contextmanager

from courtmon import gas

GOOD = "https://ej.sudrf.ru/api/appealsHistory/getFile?fileId=123"


def test_invalid_receipt_urls_never_open_authorized_browser(monkeypatch):
    ch = MagicMock()
    monkeypatch.setattr(gas, "chrome", ch)
    bad = ["https://example.invalid/api/appealsHistory/getFile?fileId=1",
           "//example.invalid/api/appealsHistory/getFile?fileId=1",
           "http://ej.sudrf.ru/api/appealsHistory/getFile?fileId=1",
           "https://ej.sudrf.ru.invalid/api/appealsHistory/getFile?fileId=1",
           "https://ej.sudrf.ru@example.invalid/api/appealsHistory/getFile?fileId=1",
           "https://ej.sudrf.ru/api/submit?fileId=1", GOOD + "&redirect=https://example.invalid",
           GOOD + "&fileId=4", GOOD + "#fragment", "https://ej.sudrf.ru/api/appealsHistory/getFile?fileId=",
           "https://ej.sudrf.ru\\@example.invalid/api/appealsHistory/getFile?fileId=1",
           "https://[malformed", None]
    for url in bad:
        assert gas.download(None, url, Path("never.pdf")) is None
    ch.assert_not_called()


def test_receipt_relative_path_normalized_and_credentialed_fetch_disallows_redirect(monkeypatch):
    assert gas.receipt_url("/api/appealsHistory/getFile?fileId=123") == GOOD
    assert gas.receipt_url("api/appealsHistory/getFile?fileId=abcd-ef_123") == GOOD.replace("123", "abcd-ef_123")
    ch = MagicMock()
    tab = MagicMock()
    tab.wait.return_value = True
    tab.eval.return_value = {"error": "fetch"}  # e.g. redirect rejected; no data or file write
    closed = []
    @contextmanager
    def background(*args, **kwargs):
        try:
            yield tab
        finally:
            closed.append(True)
    ch.background_tab = background
    monkeypatch.setattr(gas, "chrome", lambda _db: ch)
    assert gas.download(None, GOOD, Path("never.pdf")) is None
    js = tab.eval.call_args.args[0]
    assert GOOD in js and "credentials: 'same-origin'" in js and "mode: 'same-origin'" in js
    assert "redirect: 'error'" in js and "r.redirected" in js and "location.origin" in js
    assert closed == [True]


def test_save_files_skips_unverified_history_links_and_preserves_receipt_flow(monkeypatch):
    seen = []
    monkeypatch.setattr(gas, "download", lambda _db, url, target: seen.append((url, target)))
    monkeypatch.setattr(gas, "files_dir", lambda: Path("isolated"))
    items = [{"files": [{"name": "Квитанция", "url": "//example.invalid/api/appealsHistory/getFile?fileId=1"},
                        {"name": "Протокол проверки подписи", "url": "/api/appealsHistory/getFile?fileId=123"},
                        {"name": "Сопроводительный документ", "url": GOOD}]}]
    gas._save_files(None, {"number": "TEST-1", "date": "01.01.2026"}, None, items)
    assert len(seen) == 1 and seen[0][0] == GOOD
    assert seen[0][1].parent == Path("isolated/TEST-1")
