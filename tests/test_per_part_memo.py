from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import run_per_part_memo as rpm  # noqa: E402


class TestPerPartMemo(unittest.TestCase):
    def test_split_lettered_parts_extracts_all_five_u02_parts(self):
        q = (ROOT / "drafts" / "unseen_regf_fdcpa_q.txt").read_text(encoding="utf-8")
        preamble, parts = rpm.split_lettered_parts(q)
        self.assertIn("Cedarcrest Financial Services", preamble)
        self.assertEqual([p["letter"] for p in parts], ["a", "b", "c", "d", "e"])
        self.assertEqual(parts[0]["title"], "Coverage")
        self.assertEqual(parts[3]["title"], "Credit Bureau Furnishing & Validation Notice")
        self.assertEqual(parts[4]["title"], "Record Retention")

    def test_split_unlettered_falls_back_to_single_part(self):
        preamble, parts = rpm.split_lettered_parts("Just one single question.")
        self.assertEqual(preamble, "")
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["letter"], "all")

    def test_parse_and_assemble_memo_deduplicates_counsel_items(self):
        raw_a = (
            "### PART_1_PLAN\n| A | B | C | D |\n|---|---|---|---|\n| f1 | r1 | t1 | v1 |\n\n"
            "### BOTTOM_LINE_BULLETS\n- Activity 1: COVERED.\n\n"
            "### MEMO_SECTION\n**Short Answer:** Covered.\n\nAnalysis A.\n\n**Recommended Fix:** Fix A.\n\n"
            "### ITEMS_FOR_COUNSEL_REVIEW\n- Confirm account origination date.\n"
        )
        raw_b = (
            "### PART_1_PLAN\n| A | B | C | D |\n|---|---|---|---|\n| f2 | r2 | t2 | v2 |\n\n"
            "### BOTTOM_LINE_BULLETS\n- Practice 2: NON-COMPLIANT.\n\n"
            "### MEMO_SECTION\n**Short Answer:** Non-compliant.\n\nAnalysis B.\n\n**Recommended Fix:** Fix B.\n\n"
            "### ITEMS_FOR_COUNSEL_REVIEW\n- Confirm account origination date.\n- Confirm dialer vendor.\n"
        )
        parts = [
            {"letter": "a", "title": "Coverage", "text": "(a) Coverage: ..."},
            {"letter": "b", "title": "Call Frequency", "text": "(b) Call Frequency: ..."},
        ]
        parsed = [rpm.parse_part_response(raw_a), rpm.parse_part_response(raw_b)]
        memo, plan = rpm.assemble_memo(parts, parsed, to_line="Cedarcrest", re_line="Reg F Memo")
        self.assertIn("**MEMORANDUM**", memo)
        self.assertIn("## BOTTOM LINE", memo)
        self.assertIn("## 1. Coverage", memo)
        self.assertIn("## 2. Call Frequency", memo)
        self.assertEqual(memo.count("Confirm account origination date."), 1)
        self.assertIn("Confirm dialer vendor.", memo)
        self.assertIn("### Part (a) — Coverage", plan)
        self.assertIn("### Part (b) — Call Frequency", plan)

    def test_practice_notes_attach_only_to_matching_authorities(self):
        import sqlite3

        conn = sqlite3.connect(ROOT / "corpus" / ".corpus_index.sqlite")
        try:
            # 12cfr:1006.42 gets the E-SIGN Partner Practice Note
            pkt_on, _ = rpm.build_packet_from_slices(
                conn, [("12cfr:1006.42", "")], include_practice_notes=True
            )
            self.assertIn("Partner Practice Notes (12cfr:1006.42)", pkt_on)
            self.assertIn("1006.34(a)(1)(i)(A)", pkt_on)

            # Cold baseline flag cleanly omits all Partner Practice Notes
            pkt_off, _ = rpm.build_packet_from_slices(
                conn, [("12cfr:1006.42", "")], include_practice_notes=False
            )
            self.assertNotIn("Partner Practice Notes", pkt_off)

            # Unrelated regulation gets zero Reg F notes
            pkt_other, _ = rpm.build_packet_from_slices(
                conn, [("12cfr:1005.6", "")], include_practice_notes=True
            )
            self.assertNotIn("1006.34(a)(1)(i)(A)", pkt_other)

            # Trigger keywords suppress injection when part facts don't mention the topic
            pkt_paper, _ = rpm.build_packet_from_slices(
                conn,
                [("12cfr:1006.42", "")],
                include_practice_notes=True,
                fact_text="Mailed paper validation letter on Day 1 via USPS.",
            )
            self.assertNotIn("Partner Practice Notes", pkt_paper)

            pkt_email, _ = rpm.build_packet_from_slices(
                conn,
                [("12cfr:1006.42", "")],
                include_practice_notes=True,
                fact_text="Sent a clickable hyperlink inside an email on Day 1.",
            )
            self.assertIn("Partner Practice Notes (12cfr:1006.42)", pkt_email)
            self.assertIn("- **Check:**", pkt_email)
            self.assertIn("- **Rule:**", pkt_email)
            self.assertIn("- **Output:**", pkt_email)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
