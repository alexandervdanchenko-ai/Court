import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject, DictionaryObject, NameObject,
)

from courtmon.casefiles import (
    PdfPageText, PdfPageExtractionError, extract_pdf_pages,
    render_pdf_pages_markdown,
)


def text_page(writer, value):
    page = writer.add_blank_page(width=200, height=200)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 14 Tf 10 100 Td (" + value + b") Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)


class PdfPagesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "fixture.pdf"
        writer = PdfWriter()
        text_page(writer, b"Document 123.45")
        writer.add_blank_page(width=200, height=200)
        text_page(writer, b"Document 67890")
        writer.write(self.path)

    def test_exact_page_order_and_blank_without_ocr(self):
        before = self.path.read_bytes()
        pages = extract_pdf_pages(self.path)
        self.assertEqual([(p.page, p.status) for p in pages],
                         [(1, "text_layer"), (2, "needs_ocr"), (3, "text_layer")])
        self.assertIn("123.45", pages[0].text)
        self.assertEqual(pages[1].text, "")
        self.assertIn("67890", pages[2].text)
        self.assertEqual(self.path.read_bytes(), before)

    def test_page_exception_keeps_other_pages(self):
        from pypdf import PageObject
        original = PageObject.extract_text

        def fail_second(page, *args, **kwargs):
            if page.get("/Contents") is None:
                raise RuntimeError("private_document_identifier")
            return original(page, *args, **kwargs)

        with patch.object(PageObject, "extract_text", fail_second):
            pages = extract_pdf_pages(self.path)
        self.assertEqual(pages[1], PdfPageText(2, "extraction_error"))
        self.assertEqual(pages[2].status, "text_layer")
        self.assertNotIn("private_document_identifier", repr(pages))

    def test_limits_fail_without_partial_result(self):
        with self.assertRaises(PdfPageExtractionError):
            extract_pdf_pages(self.path, max_pages=2)
        with self.assertRaises(PdfPageExtractionError):
            extract_pdf_pages(self.path, max_bytes=1)
        for val in (0, -1, True, 1.5):
            with self.subTest(val=val):
                with self.assertRaises(ValueError):
                    extract_pdf_pages(self.path, max_pages=val)

    def test_invalid_or_encrypted_document(self):
        unknown = Path(self.temp.name) / "missing.pdf"
        with self.assertRaises(PdfPageExtractionError) as caught:
            extract_pdf_pages(unknown)
        self.assertNotIn(str(unknown), str(caught.exception))
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.encrypt("synthetic")
        writer.write(self.path)
        with self.assertRaisesRegex(PdfPageExtractionError, "паролем"):
            extract_pdf_pages(self.path)

    def test_markdown_preserves_page_identity_and_literal_text(self):
        pages = (PdfPageText(1, "text_layer", "123.45\n~~~~~\n# Original"),
                 PdfPageText(2, "needs_ocr"), PdfPageText(3, "extraction_error"))
        md = render_pdf_pages_markdown(pages)
        self.assertIn("~~~~~~text\n123.45\n~~~~~\n# Original\n~~~~~~", md)
        self.assertIn("### Страница 2", md)
        self.assertIn("требуется проверка/OCR", md)
        self.assertIn("### Страница 3", md)
        self.assertIn("Ошибка извлечения", md)


if __name__ == "__main__":
    unittest.main()
