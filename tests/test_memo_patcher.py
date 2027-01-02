"""Unit tests for scripts/memo_patcher.py."""

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import memo_patcher  # noqa: E402


SAMPLE_MEMO = """# Legal Compliance Memorandum

**Status:** Final
**Lint:** PASS

## 1. Executive Summary
Prairie State Bank therefore cannot accept VeloCash deposits because VeloCash is a deposit broker under 12 CFR § 337.6.

| Requirement | Citation | Status |
|---|---|---|
| Misrepresentation | 12 CFR § 328.102(b)(5)(iv) | Violated |
| Waiver filing | 12 CFR § 303.243 | Required |

## 2. Pass-Through Insurance
Under 12 CFR § 330.5(b)(1), pass-through insurance fails.

## 3. Brokered Deposits
Under 12 CFR § 337.6(a)(5), Prairie therefore cannot accept deposits without a waiver under 12 CFR § 303.243.

## 4. Regulation DD
Under 12 CFR § 1030.8, see comment 8(a)-3.
"""


class TestMemoPatcher(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus_dir = REPO / "corpus"

    def test_exact_patch_preserves_table_and_tracks_section_coverage(self):
        patches = [
            {
                "id": "P1",
                "section": "## 2. Pass-Through Insurance",
                "find": "Under 12 CFR § 330.5(b)(1), pass-through insurance fails.",
                "replace": "Under 12 CFR § 330.5(b)(1), pass-through insurance is conditional on account title and recordkeeping.",
                "reason": "Condition pass-through conclusion on missing title facts.",
                "provision": "330.5(b)(1)",
            }
        ]
        res = memo_patcher.apply_memo_patches(SAMPLE_MEMO, patches, corpus_dir=self.corpus_dir)
        self.assertEqual(res["summary"]["fixed"], 1)
        self.assertEqual(res["summary"]["not_found"], 0)
        self.assertIn("| Misrepresentation | 12 CFR § 328.102(b)(5)(iv) | Violated |", res["patched_text"])
        self.assertIn("| Waiver filing | 12 CFR § 303.243 | Required |", res["patched_text"])
        by_sec = {row["heading"]: row["status"] for row in res["section_coverage"]}
        self.assertEqual(by_sec["## 2. Pass-Through Insurance"], "CHANGED")
        self.assertEqual(by_sec["## 1. Executive Summary"], "UNCHANGED (not patched)")
        self.assertEqual(by_sec["## 3. Brokered Deposits"], "UNCHANGED (not patched)")
        self.assertEqual(by_sec["## 4. Regulation DD"], "UNCHANGED (not patched)")
        self.assertTrue(res["provision_occurrences"]["330.5(b)(1)"])

    def test_stale_terms_downgrades_to_partly_fixed_when_claim_survives(self):
        patches = [
            {
                "id": "P1",
                "section": "## 1. Executive Summary",
                "find": "Prairie State Bank therefore cannot accept VeloCash deposits",
                "replace": "Prairie State Bank may be restricted from accepting VeloCash deposits",
                "stale_terms": ["therefore cannot accept"],
            }
        ]
        res = memo_patcher.apply_memo_patches(SAMPLE_MEMO, patches, corpus_dir=self.corpus_dir)
        self.assertEqual(res["summary"]["partly_fixed"], 1)
        self.assertEqual(res["patch_results"][0]["status"], "PARTLY_FIXED")
        self.assertEqual(len(res["stale_term_warnings"]), 1)
        hits = res["stale_term_warnings"][0]["surviving"][0]["hits"]
        self.assertTrue(any("337.6" in h["excerpt"] for h in hits), hits)

    def test_not_found_and_ambiguous_reported_cleanly(self):
        patches = [
            {"id": "P1", "find": "nonexistent text", "replace": "replacement"},
            {"id": "P2", "find": "12 CFR § 303.243", "replace": "12 CFR § 303.243 [UNVERIFIED — COUNSEL CHECK]"},
        ]
        res = memo_patcher.apply_memo_patches(SAMPLE_MEMO, patches, corpus_dir=self.corpus_dir)
        self.assertEqual(res["summary"]["not_found"], 1)
        self.assertEqual(res["summary"]["ambiguous"], 1)
        self.assertEqual(res["patch_results"][0]["status"], "NOT_FOUND")
        self.assertEqual(res["patch_results"][1]["status"], "AMBIGUOUS")
        self.assertEqual(res["patch_results"][1]["match_count"], 2)

    def test_citation_diff_catches_dropped_cite_and_header_status_normalizes(self):
        patches = [
            {
                "id": "P1",
                "find": "12 CFR § 303.243",
                "replace": "12 CFR § 303.243 [UNVERIFIED — COUNSEL CHECK]",
                "replace_all": True,
            },
            {
                "id": "P2",
                "find": "see comment 8(a)-3.",
                "replace": "see comment 8(a)-5.",
            },
        ]
        res = memo_patcher.apply_memo_patches(SAMPLE_MEMO, patches, corpus_dir=self.corpus_dir)
        self.assertIn("comment 8(a)-3", res["citation_diff"]["removed"])
        self.assertIn("comment 8(a)-5", res["citation_diff"]["added"])
        self.assertIn("**Status:** Draft — Pending Counsel Verification", res["patched_text"])
        self.assertTrue(res["header_updates"])
        self.assertEqual(res["lint"]["status"], "PASS", res["lint"])

    def test_plain_numbered_headings_table_status_bare_cite_diff_and_orphans(self):
        plain_memo = (
            "| Field | Value |\n"
            "|---|---|\n"
            "| **Status** | Final |\n\n"
            "0. BOTTOM LINE\n"
            "Waiver required under § 303.243(b).\n\n"
            "2.2 FDIC Misrepresentation\n"
            "Applies under 12 CFR § 328.102(b)(5).\n\n"
            "4.3 Rate Cap\n"
            "Applies under 12 CFR § 337.7.\n"
        )
        patches = [
            {
                "id": "P1",
                "find": "Waiver required under § 303.243(b).",
                "replace": "Waiver required under 12 CFR § 303.243(b).",
            },
            {
                "id": "P2",
                "find": "Applies under 12 CFR § 337.7.",
                "replace": (
                    "Applies under 12 CFR § 337.7.\n\n"
                    "## Unverified Authorities Requiring Counsel Check\n"
                    "- 12 CFR § 303.243(b) [UNVERIFIED — COUNSEL CHECK]\n"
                    "- 15 U.S.C. § 77j [UNVERIFIED — COUNSEL CHECK]\n"
                ),
            },
        ]
        res = memo_patcher.apply_memo_patches(plain_memo, patches, corpus_dir=self.corpus_dir)
        by_sec = {row["heading"]: row["status"] for row in res["section_coverage"]}
        self.assertEqual(by_sec["0. BOTTOM LINE"], "CHANGED", by_sec)
        self.assertEqual(by_sec["2.2 FDIC Misrepresentation"], "UNCHANGED (not patched)", by_sec)
        self.assertEqual(by_sec["4.3 Rate Cap"], "CHANGED", by_sec)
        # Table status cell must normalize to Draft — Pending Counsel Verification
        self.assertIn("| **Status** | Draft — Pending Counsel Verification |", res["patched_text"])
        # § 303.243(b) -> 12 CFR § 303.243(b) must NOT appear as a false "added" citation
        self.assertFalse(any("303.243(b)" in c for c in res["citation_diff"]["added"]), res["citation_diff"])
        # 15 U.S.C. § 77j only appears in the closing block, so it must be flagged as orphaned
        self.assertIn("15 U.S.C. § 77j", res["orphaned_unverified_citations"])
        self.assertFalse(any("303.243" in c for c in res["orphaned_unverified_citations"]))

    def test_skip_lint_omits_lint_report(self):
        patches = [{"id": "P1", "find": "pass-through insurance fails.", "replace": "pass-through insurance is conditional."}]
        res = memo_patcher.apply_memo_patches(
            SAMPLE_MEMO, patches, corpus_dir=self.corpus_dir, skip_lint=True
        )
        self.assertEqual(res["summary"]["fixed"], 1)
        self.assertNotIn("lint", res)

    def test_midline_status_final_header_normalizes(self):
        collapsed_memo = (
            "Prepared for: Compliance & Legal Review Subject: VeloCash Review Status: Final\n\n"
            "## 1. Summary\n"
            "Under 12 CFR § 303.243, a waiver may be needed.\n"
        )
        patches = [
            {
                "id": "P1",
                "find": "12 CFR § 303.243",
                "replace": "12 CFR § 303.243 [UNVERIFIED — COUNSEL CHECK]",
            }
        ]
        res = memo_patcher.apply_memo_patches(collapsed_memo, patches, corpus_dir=self.corpus_dir)
        self.assertIn("Status: Draft — Pending Counsel Verification", res["patched_text"])
        self.assertNotIn("Status: Final", res["patched_text"])
        self.assertTrue(res["header_updates"])


if __name__ == "__main__":
    unittest.main()
