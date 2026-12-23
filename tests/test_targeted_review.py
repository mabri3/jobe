"""Offline tests for required-source spillover and bounded review."""
import json
import unittest
from unittest.mock import patch, Mock

from scripts import reg_pipeline as p

target = p.targeted_review
CORPUS = p.ROOT / "corpus"


class Packing(unittest.TestCase):
    def test_spillover_keeps_assigned_text_and_checklist(self):
        needs = [dict(track=2, authority="15 U.S.C. § " + section, in_corpus=True)
                 for section in ("1681m(a)", "1681g", "1681g")]
        log = []
        initial = ["", "", "", ""]
        raw = p.supply_required(CORPUS, needs, initial, log)
        self.assertEqual(initial, [""] * 4)
        self.assertEqual([row["track"] for row in log], [2, 1])
        self.assertIn("range of possible credit scores", raw[0])
        self.assertIn("section 1681g(f)(1)", raw[1])
        self.assertTrue(all(len(s) <= p.REQUIRED_TEXT_CHARS for s in raw))
        sources = [p.grounding.parse_excerpts(s, CORPUS.parent) for s in raw]
        self.assertIn((needs[1]["authority"], ["S1"]), p.scout_checklist(0, needs, sources))
        self.assertNotIn((needs[1]["authority"], []), p.scout_checklist(1, needs, sources))

    def test_partial_window_must_retain_the_pin(self):
        authority = "15 U.S.C. § 1681g(f)(1)"
        with patch.object(p, "REQUIRED_TEXT_CHARS", 5000):
            raw, = p.supply_required(CORPUS, [dict(track=1, authority=authority, in_corpus=True)], [""])
        self.assertLessEqual(len(raw), 5000)
        self.assertIn("[SECTION WINDOW]", raw)
        self.assertIn("range of possible credit scores", raw)
        source, = p.grounding.parse_excerpts(raw, CORPUS.parent)
        self.assertTrue(p.grounding.supplies(authority, source))

    def test_exhaustion_is_visible(self):
        log = []
        with patch.object(p, "REQUIRED_TEXT_CHARS", 15):
            raw = p.supply_required(CORPUS, [dict(track=1, authority="15 U.S.C. § 1681g(f)(1)",
                                                  in_corpus=True)], [""], log)
        self.assertEqual(raw, [""])
        self.assertEqual(log[0]["status"], "budget")


class Editing(unittest.TestCase):
    draft = "Correct condition.\r\n\r\nOld channel.\r\nOther conclusion."
    packet = 'CFR citation headings (scope):\nSection\n\n### Scout\nSource: "Mail required."'

    def setUp(self):
        self.defect = dict(id="P3", problem="channel", evidence=["E1"])
        self.edit = dict(id="P3", text="Use mail.")
        self.check = dict(id="P3", ok=True, reason="supported")
        self.calls = []
        self.lint = True

    def run_review(self, mode="split"):
        def ask(stage, system, payload):
            self.calls.append(stage)
            self.assertEqual(payload["evidence"], {"E1": 'Source: "Mail required."'})
            if stage == "review":
                result = dict(defects=[self.defect])
            elif stage == "edit":
                result = dict(edits=[self.edit])
            else:
                result = dict(checks=[self.check])
            return json.dumps(result), {}
        return target.review(mode, "Q", self.draft, self.packet, {}, ask, lambda x: self.lint)

    def test_auto_scope_and_byte_preservation(self):
        for mode in ("split", "patch"):
            self.calls.clear()
            if mode == "patch":
                self.defect.update(self.edit)
            memo, audit = self.run_review(mode)
            self.assertEqual(memo, self.draft.replace("Old channel.", "Use mail."))
            self.assertEqual(audit["status"], "accepted")
            self.assertEqual(self.calls, ["review", "edit", "verify"] if mode == "split" else ["review", "verify"])

    def test_rollback_wrong_later_target_or_refusal(self):
        for key, value in (("id", "P1"), ("ok", False), ("ok", "true")):
            self.setUp()
            self.check[key] = value
            self.assertEqual(self.run_review()[0], self.draft)
            self.assertEqual(self.calls[-1], "verify")

    def test_wrong_edit_bad_line_and_bad_evidence(self):
        for edit in (dict(id="P1", text="changed"), dict(id="P3", text="a\nb")):
            self.edit = edit
            self.assertEqual(self.run_review()[0], self.draft)
        self.defect["evidence"] = ["E2"]
        self.calls.clear()
        self.assertEqual(self.run_review()[0], self.draft)
        self.assertEqual(self.calls, ["review"])

    def test_lint_prevents_commit(self):
        self.lint = False
        self.assertEqual(self.run_review()[0], self.draft)
        self.assertNotIn("verify", self.calls)

    def test_stale_and_duplicate(self):
        for draft, edits in ((self.draft + "!", [self.edit]), (self.draft, [self.edit]*2)):
            with self.assertRaises(ValueError):
                target.apply(draft, target.digest(self.draft), {"P3": (2, "Old channel.\r\n")}, edits)

    def test_transport_failure_is_visible(self):
        def fail(*args):
            raise RuntimeError("endpoint unavailable")

        answer, audit = target.review("split", "Q", self.draft, self.packet, {}, fail, lambda x: True)
        self.assertEqual(answer, self.draft)
        self.assertEqual(audit["failed_stage"], "review")
        self.assertEqual(audit["status"], "rolled_back")

    def test_no_unrestricted_repair_on_rejection(self):
        pool = Mock()
        pool.chat.return_value = ('{"defects":[],"defects":[]}', {})
        report = dict(status="FAIL", unverified_citations=[], placeholders=["missing"], verified_citations_count=0)
        trace = {"stages": {}}
        with patch.object(p, "check_memo", return_value=report), patch.object(p.legal_lint, "append_lint_trace"):
            answer = p.review_and_lint("Q", self.draft, self.packet, pool, trace, CORPUS, None, 2200, 4000, "patch")
        self.assertEqual(pool.chat.call_count, 1)
        self.assertEqual(trace["stages"]["reviewer"]["status"], "rolled_back")
        self.assertEqual(answer, self.draft)