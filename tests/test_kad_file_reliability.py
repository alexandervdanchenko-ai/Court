"""Synthetic personal KAD file-identity regressions. No browser or actual court."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory

from courtmon import kad


CASE = "12345678-1234-1234-1234-123456789abc"
DOC1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
DOC2 = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
PDF = b"%PDF-1.4\nsynthetic fixture\n%%EOF\n"
PARTIAL = b"%PDF-1.4\nsynthetic interrupted update\n"


def _act(doc=DOC1, name="Определение", date="23.12.2026", url=None):
    return kad.ArbAct(ext_id=doc, name=name, date=date,
                      url=url or f"https://kad.arbitr.ru/Kad/PdfDocument/{CASE}/{doc}/act.pdf")


def test_public_document_identity_is_stable_and_distinct():
    with TemporaryDirectory() as work:
        folder = Path(work)
        a = _act()
        b = _act(DOC2)
        direct = _act(url=f"https://kad.arbitr.ru/Document/Pdf/{CASE.upper()}/{DOC1.upper()}/act.pdf?isAddStamp=True#view")
        dest = kad.act_destination(folder, a)
        assert dest == kad.act_destination(folder, a)
        assert dest == kad.act_destination(folder, direct)
        assert dest != kad.act_destination(folder, b)
        different_case = _act(url=f"https://kad.arbitr.ru/Document/Pdf/{DOC2}/{DOC1}/act.pdf")
        assert dest != kad.act_destination(folder, different_case)
        assert dest != kad.act_destination(folder, _act(DOC2, date="24.12.2026"))
        hostile = _act(name="..\\/CON\0\n" + "x"*300)
        safe = kad.act_destination(folder, hostile)
        assert safe.parent == folder and safe.suffix == ".pdf"
        assert len(safe.name) <= 124
        assert "/" not in safe.name and "\\" not in safe.name and "\0" not in safe.name
        for url in (
            "https://evil.invalid/Document/Pdf/c/d/act.pdf",
            "http://kad.arbitr.ru/Document/Pdf/c/d/act.pdf",
            "https://name@kad.arbitr.ru/Document/Pdf/c/d/act.pdf",
            "https://kad.arbitr.ru:443/Document/Pdf/c/d/act.pdf",
            "https://kad.arbitr.ru/Document/Pdf/../d/act.pdf",
            "https://kad.arbitr.ru/Document/Pdf/c/d/..%2fother.pdf",
            "https://kad.arbitr.ru/other/path",
        ):
            try:
                kad.act_destination(folder, _act(url=url))
            except kad.KadError as exc:
                assert "публичный адрес" in str(exc)
                assert url not in str(exc)
            else:
                raise AssertionError("unapproved public document reference accepted")


def test_cached_complete_pdf_reused_partial_never_overwritten():
    with TemporaryDirectory() as work:
        folder = Path(work)
        act = _act()
        dest = kad.act_destination(folder, act)
        dest.write_bytes(PARTIAL)
        cached, spare = kad._cached_act_or_free(dest)
        assert cached is None and spare != dest and dest.read_bytes() == PARTIAL
        spare.write_bytes(PDF)
        # Existing complete file is reused without browser or network.
        assert kad.download_act(None, act, folder, None) == spare
        assert dest.read_bytes() == PARTIAL
        # A previous EOF followed by an interrupted revision isn't a completed PDF.
        spare.write_bytes(PDF + b"unfinished incremental revision")
        cached, free = kad._cached_act_or_free(dest)
        assert cached is None and free not in (dest, spare)
        assert spare.read_bytes() == PDF + b"unfinished incremental revision"
        # Separate act cannot reuse the first document.
        assert kad.act_destination(folder, _act(DOC2)) not in (dest, spare, free)


class _SyntheticTab:
    def __init__(self, data, advertised=None):
        self.data = data
        self.advertised = len(data) if advertised is None else advertised
        self.sent = False
        self.dropped = 0

    def eval(self, script, timeout=None):
        if script.startswith(kad.FETCH_KEEP_JS):
            return {"head": base64.b64encode(self.data[:200]).decode(), "size": self.advertised,
                    "type": "application/pdf", "url": _act().url, "redirected": False}
        if script.startswith(kad.CHUNK_JS):
            if self.sent:
                return ""
            self.sent = True
            return base64.b64encode(self.data).decode()
        if script.startswith(kad.DROP_JS):
            self.dropped += 1
            return True
        raise AssertionError("unexpected synthetic browser action")


def test_incomplete_staged_pdf_never_replaces_trusted_file():
    with TemporaryDirectory() as work:
        folder = Path(work)
        dest = folder / "existing.pdf"
        dest.write_bytes(PDF)
        tab = _SyntheticTab(PARTIAL)
        result, reason = kad._fetch_pdf_to(tab, _act().url, dest)
        assert result is None and "PDF не завершён" in reason
        assert dest.read_bytes() == PDF and tab.dropped == 1
        assert list(folder.iterdir()) == [dest]
        short = _SyntheticTab(PDF, advertised=len(PDF)+10)
        result, reason = kad._fetch_pdf_to(short, _act().url, dest)
        assert result is None and "не полностью" in reason and dest.read_bytes() == PDF
        assert short.dropped == 1
        good = _SyntheticTab(PDF)
        new = folder / "new.pdf"
        result, reason = kad._fetch_pdf_to(good, _act().url, new)
        assert result == new and not reason and new.read_bytes() == PDF
        assert good.dropped == 1
        assert set(folder.iterdir()) == {dest, new}
