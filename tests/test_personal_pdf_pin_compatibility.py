"""Synthetic PDFs exercise the personal version's three existing parser paths."""
from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from courtmon import casefiles, mcp_server, mosforms


def test_text_extraction_and_page_count(tmp_path):
    pdf = tmp_path / "fixture.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
        })
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 100 Td (Synthetic court fixture) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_blank_page(width=200, height=200)
    with pdf.open("wb") as handle:
        writer.write(handle)
    original = pdf.read_bytes()
    assert casefiles.extract(pdf) == "Synthetic court fixture"
    assert mcp_server._text_of(pdf).strip() == "Synthetic court fixture"
    assert mosforms.pages_of(pdf) == 2
    copies = mosforms.with_pages([str(pdf)], tmp_path / "copies")
    assert len(copies) == 1 and Path(copies[0]).read_bytes() == original
    assert pdf.read_bytes() == original


def test_malformed_pdf_does_not_report_page_count_or_fake_text(tmp_path):
    pdf = tmp_path / "invalid.pdf"
    original = b"%PDF-1.7\ntruncated synthetic test input"
    pdf.write_bytes(original)
    assert mosforms.pages_of(pdf) is None
    assert casefiles.extract(pdf).startswith("[")
    with pytest.raises(Exception):
        mcp_server._text_of(pdf)
    assert pdf.read_bytes() == original
