"""Unit tests for scripts/legal_lint.py (including Official Interpretation comment checks)."""

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import legal_lint  # noqa: E402


class TestLegalLintComments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus_dir = REPO / "corpus"

    def test_valid_official_interpretation_comments_pass(self):
        sample = (
            "Under 12 CFR § 1026.52(b) and comment 52(b)-5, historical examples used $25/$35. "
            "See also comment 52(b)(1)(ii)-2 and comment 52(b)(2)(i)-1. "
            "Under 12 CFR § 1005.11(c), see comment 11(c)-2. "
            "Under 12 CFR § 1030.11(c), see comment 11(c)-3."
        )
        report = legal_lint.lint_text(sample, "test_valid_comments", self.corpus_dir, "general")
        self.assertEqual(report["status"], "PASS", report)

    def test_fabricated_official_interpretation_comment_fails(self):
        sample = (
            "Under 12 CFR § 1026.52(b) and comment 52(b)-99, the issuer must pay a bonus."
        )
        report = legal_lint.lint_text(sample, "test_bad_comment", self.corpus_dir, "general")
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(
            any("52(b)-99" in u["citation"] for u in report["unverified_citations"]),
            report["unverified_citations"],
        )

    def test_unverified_tagged_comment_is_allowed(self):
        sample = (
            "Under 12 CFR § 1026.52(b) and comment 52(b)-99 [UNVERIFIED — COUNSEL CHECK], check federal register."
        )
        report = legal_lint.lint_text(sample, "test_tagged_comment", self.corpus_dir, "general")
        self.assertEqual(report["status"], "PASS", report)

    def test_slash_and_comma_comment_lists_catch_fabricated_trailing_numbers(self):
        bad_slash = "Under 12 CFR § 1026.51(b), see comment 51(b)(1)(i)-1/-99."
        report_slash = legal_lint.lint_text(bad_slash, "test_bad_slash", self.corpus_dir, "general")
        self.assertEqual(report_slash["status"], "FAIL")
        self.assertTrue(
            any("51(b)(1)(i)-99" in u["citation"] for u in report_slash["unverified_citations"]),
            report_slash["unverified_citations"],
        )

        bad_comma = "Under 12 CFR § 1026.51(b), see comments 51(b)(1)(i)-1, -99."
        report_comma = legal_lint.lint_text(bad_comma, "test_bad_comma", self.corpus_dir, "general")
        self.assertEqual(report_comma["status"], "FAIL")
        self.assertTrue(
            any("51(b)(1)(i)-99" in u["citation"] for u in report_comma["unverified_citations"]),
            report_comma["unverified_citations"],
        )

        good_para = (
            "Under 12 CFR § 1026.51(b)(1)(i), see comment 51(b)(1)(i)-1.iii, "
            "comment 51(b)(1)(i)-2.i, and comment 51(b)(1)(i)-3."
        )
        report_para = legal_lint.lint_text(good_para, "test_good_para", self.corpus_dir, "general")
        self.assertEqual(report_para["status"], "PASS", report_para)

        good_list = "Under 12 CFR § 1005.11(c), see comments 11(c)-1, -2 and -3."
        report_good = legal_lint.lint_text(good_list, "test_good_list", self.corpus_dir, "general")
        self.assertEqual(report_good["status"], "PASS", report_good)

    def test_part_1030_italic_subheadings_and_malformed_comments(self):
        good_1030 = (
            "Under 12 CFR § 1030.8, see comment 8(a)-3.iii, comment 8(a)-5, "
            "comment 8(a)-10.v, comment 8(c)-1, and comment 8(d)-1."
        )
        report_good = legal_lint.lint_text(good_1030, "test_1030_good", self.corpus_dir, "general")
        self.assertEqual(report_good["status"], "PASS", report_good)

        bad_no_hyphen = (
            "Under 12 CFR § 1030.8, see Comment 8(a)(3)(iii), Comment 8(c)(9), "
            "and Comment 8(e)(1)(1)."
        )
        report_bad = legal_lint.lint_text(bad_no_hyphen, "test_1030_bad", self.corpus_dir, "general")
        self.assertEqual(report_bad["status"], "FAIL")
        bad_cites = [u["citation"] for u in report_bad["unverified_citations"]]
        for expected in ("Comment 8(a)(3)(iii)", "Comment 8(c)(9)", "Comment 8(e)(1)(1)"):
            self.assertIn(expected, bad_cites, report_bad["unverified_citations"])

    def test_pipeline_leakage_detection_and_refusal_tag_safety(self):
        leaky = (
            "Under 12 CFR § 337.7, live FDIC rates are not in this corpus.\n"
            "Summary: 28 verified citations. Final — analysis stage complete.\n"
            "Checked via legal_lint and run_python."
        )
        report_bad = legal_lint.lint_text(leaky, "test_leaky", self.corpus_dir, "general")
        self.assertEqual(report_bad["status"], "FAIL")
        tokens = [entry["token"].lower() for entry in report_bad["pipeline_leakage"]]
        self.assertTrue(any("not in this corpus" in t for t in tokens), tokens)
        self.assertTrue(any("28 verified citations" in t for t in tokens), tokens)
        self.assertTrue(any("analysis stage complete" in t for t in tokens), tokens)
        self.assertTrue(any("legal_lint" in t for t in tokens), tokens)
        self.assertTrue(any("run_python" in t for t in tokens), tokens)

        clean_refusal = (
            "Under 12 CFR § 1016.10, opt-out notice is required. "
            "New York state usury law is [OUT-OF-CORPUS / BLOCKED] and requires state-law counsel review."
        )
        report_ok = legal_lint.lint_text(clean_refusal, "test_clean_refusal", self.corpus_dir, "general")
        self.assertEqual(report_ok["status"], "PASS", report_ok)
        self.assertEqual(report_ok["pipeline_leakage"], [])

    def test_comment_did_you_mean_suggestions(self):
        sample = (
            "Under 12 CFR § 1030.8, see Comment 8(c)(2)(1), Comment 8(c)(5)(1), "
            "Comment 8(e)(1)(1), Comment 8(a)(3)(iii), and comment 8(e)(1)-1."
        )
        report = legal_lint.lint_text(sample, "test_did_you_mean", self.corpus_dir, "general")
        self.assertEqual(report["status"], "FAIL")
        by_cite = {u["citation"]: u.get("did_you_mean", []) for u in report["unverified_citations"]}
        self.assertIn("comment 8(c)(2)-1", by_cite.get("Comment 8(c)(2)(1)", []), by_cite)
        self.assertIn("comment 8(c)(5)-1", by_cite.get("Comment 8(c)(5)(1)", []), by_cite)
        self.assertIn("comment 8(e)(1)(i)-1", by_cite.get("Comment 8(e)(1)(1)", []), by_cite)
        self.assertIn("comment 8(a)-3.iii", by_cite.get("Comment 8(a)(3)(iii)", []), by_cite)
        self.assertIn("comment 8(e)(1)(i)-1", by_cite.get("comment 8(e)(1)-1", []), by_cite)

    def test_consolidated_unverified_block_covers_inline_mentions(self):
        sample = (
            "## Brokered Deposit Waiver\n"
            "Prairie State Bank must apply under 12 CFR § 303.243 and 12 U.S.C. § 1831f. "
            "The filing under § 303.243(b) is distinct from the rate cap in 12 CFR § 337.7.\n\n"
            "## Unverified Authorities Requiring Counsel Check\n"
            "- 12 CFR § 303.243 [UNVERIFIED — COUNSEL CHECK]\n"
            "- 12 U.S.C. § 1831f [UNVERIFIED — COUNSEL CHECK]\n"
        )
        report = legal_lint.lint_text(sample, "test_consolidated_tags", self.corpus_dir, "general")
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["unverified_citations"], [])
        self.assertGreaterEqual(report["unverified_tagged_count"], 5)


if __name__ == "__main__":
    unittest.main()
