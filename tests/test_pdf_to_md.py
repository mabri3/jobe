"""Exercise both PDF entry points against the same tracked public manual."""

import re
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import fetch_ecfr, pdf_to_md


@unittest.skipUnless(sys.platform == "darwin", "Requires macOS PDFKit")
class PDFTest(unittest.TestCase):
    def test_manual_page_order_and_chunk_boundaries(self):
        source = Path(__file__).resolve().parents[1] / "corpus/exam_manuals/_raw_pdfs/ffiec_bsa_cip.pdf"
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            single, = pdf_to_md.convert_pdf(source, out, chunk_pages=0)
            text = single.read_text()
            self.assertIn("CUSTOMER IDENTIFICATION PROGRAM", text)
            self.assertEqual(re.findall(r"^## Page (\d+)$", text, re.MULTILINE), list("123456789"))
            chunks = fetch_ecfr.write_pdf_markdown(
                source.read_bytes(), out, "test", "https://example.org/manual", 4
            )
            self.assertEqual([p.name for p in chunks], [
                "pages_0001_0004.md", "pages_0005_0008.md", "pages_0009_0009.md",
            ])
            parts = [part.read_text() for part in chunks]
            for part in parts:
                self.assertIn("<!-- URL: https://example.org/manual -->", part)
            self.assertEqual(
                [re.findall(r"^## Page (\d+)$", part, re.MULTILINE) for part in parts],
                [list("1234"), list("5678"), ["9"]],
            )

    def test_bad_input_is_rejected_before_writing(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            with self.assertRaises(ValueError):
                fetch_ecfr.write_pdf_markdown(b"invalid data", out, "test", "https://example.org", 2)
            self.assertEqual(list(out.iterdir()), [])
