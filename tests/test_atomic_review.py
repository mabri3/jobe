"""No live models; synthetic rulings cannot leak benchmark answers."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import reg_pipeline as p
from test_scout_selection import ScriptedPool, write_corpus, choose, NOTICE, QUESTION

ar = p.atomic_review


class AtomicPool(ScriptedPool):
    def __init__(self, reject=False):
        super().__init__({2: choose(NOTICE)})
        self.calls = []
        self.reject = reject

    def chat(self, endpoint, system, user, **kwargs):
        if not system.endswith(ar.RULES):
            return super().chat(endpoint, system, user, **kwargs)
        data = json.loads(user)
        self.calls.append((system, data, len(system)+len(user)))
        if system.startswith(ar.PARTNER):
            answer = dict(tasks=[dict(question=q, sources=["E1"]) for q in ("Who acts?", "How?")])
        elif system.startswith(ar.RESEARCH):
            answer = dict(requests=[dict(citation="7 CFR § 777.5(a)", question="Which duty?")])
        elif system.startswith(ar.SOLVE):
            text = "The keeper acts." if data["question"] == "Who acts?" else "Call the owner."
            answer = dict(status="resolved", answer=text, sources=["E1"])
        elif system.startswith(ar.ACTION):
            key, = [k for k, line in data["lines"].items() if line == "Call the owner."]
            answer = dict(findings=[dict(kind="error", quote="Call the owner.", problem="Use written notice.", line=key, sources=["E1"])])
        elif system.startswith(ar.COVER):
            answer = dict(findings=[])
        elif system.startswith(ar.EDIT):
            answer = dict(id=data["target"], text=NOTICE, sources=["E1"])
        elif system.startswith(ar.VERIFY):
            answer = dict(id="P1" if self.reject else data["edit"]["id"], ok=True, reason="Checked.")
        else:
            raise AssertionError(system)
        return json.dumps(answer), {"finish_reason": "stop"}


class TestAtomic(unittest.TestCase):
    def run_case(self, reject=False):
        with TemporaryDirectory() as td:
            pool = AtomicPool(reject)
            folder = Path(td)/"scratch"
            memo, trace = p.run_pipeline(QUESTION, pool, corpus_dir=write_corpus(td),
                                         scratch_dir=folder, review_mode="atomic")
            original = (folder/"draft_before_review.md").read_text()
            self.assertIn("Call the owner.", original)
            self.assertEqual(trace["stages"]["drafter"]["mode"], "atomic")
            self.assertIn("The keeper acts.", memo)
            self.assertTrue(all(n <= ar.MAX_INPUT for _, _, n in pool.calls))
            queries = [d for s, d, _ in pool.calls if s.startswith(ar.SOLVE)]
            self.assertEqual([d["question"] for d in queries], ["Who acts?", "How?"])
            self.assertTrue(all(set(d) == {"facts", "question", "evidence"} for d in queries))
            self.assertNotIn("The keeper acts.", str(queries[1]))
            return memo, trace["stages"]["reviewer"]

    def test_live_path_with_scripted_models(self):
        memo, log = self.run_case()
        self.assertEqual(log["status"], "accepted")
        self.assertIn(NOTICE, memo)
        self.assertNotIn("Call the owner.", memo)
        self.assertTrue(log["lookups"]["7 CFR § 777.5(a)"])

    def test_later_wrong_target_rolls_back(self):
        memo, log = self.run_case(True)
        self.assertEqual(log["status"], "rolled_back")
        self.assertIn("Call the owner.", memo)
        self.assertIn("Open review questions", memo)

    def test_wrong_title_and_unknown_pin(self):
        with TemporaryDirectory() as td:
            lookup = ar.exact_lookup(p, write_corpus(td))
            self.assertIn(NOTICE, str(lookup("7 CFR § 777.5(a)", QUESTION)))
            for bad in ("§ 777.5(a)", "9 CFR § 777.5(a)", "7 CFR § 777.5(zzz)",
                        "7 CFR § 777.5(a) and 8 CFR § 777.5(a)"):
                self.assertEqual(lookup(bad, QUESTION), [])

    def test_one_invalid_answer_preserves_neighbor(self):
        def ask(stage, system, user):
            return json.dumps(dict(answer="Scoped", status="resolved",
                                   sources=["E1" if stage=="issue1" else "E9"])), {}
        r = ar.Research("Q", 'Rule: "A"', ask)
        r.trace.update(tasks=[dict(question=x, sources=[]) for x in ("A", "B")], requests=[])
        first, second = r.solve()
        self.assertEqual(first["status"], "resolved")
        self.assertEqual(second["status"], "open")
        self.assertEqual(list(r.trace["failures"]), ["issue2"])

    def test_coverage_never_sees_hypothesis_and_rejects_wrong_quote(self):
        def ask(stage, system, user):
            data = json.loads(user)
            self.assertNotIn("Invented answer", user)
            if stage.startswith("coverage"):
                self.assertEqual(data["question"], "What is required?")
                return json.dumps(dict(findings=[dict(kind="error", quote="Invented answer",
                    line="P1", sources=["E1"], problem="Incorrect claim")])), {}
            return '{"findings":[]}', {}
        r = ar.Research("Q", 'Rule: "A"', ask)
        r.trace.update(answers=[dict(question="What is required?", answer="Invented answer",
                                     sources=["E1"])], requests=[])
        self.assertEqual(r.diagnose("Actual advice."), [])
        self.assertIn("coverage1", r.trace["failures"])

    def test_fragment_omission_cannot_authorize_a_patch(self):
        memo = "Actual advice.\n" + "A" * 3500 + "\n" + "B" * 3500
        def ask(stage, system, user):
            self.assertTrue(stage.startswith("action"))
            if stage == "action1":
                return json.dumps(dict(findings=[dict(kind="omission", line="P1", sources=["E1"],
                                                    problem="Check the qualification.")])), {}
            return '{"findings":[]}', {}
        r = ar.Research("Q", 'Rule: "A"', ask)
        r.trace.update(answers=[], requests=[], lookups={})
        r.diagnose(memo)
        self.assertTrue(r.trace["findings"][0]["partial"])
        self.assertEqual(ar.correct(r, memo, lambda _: True), memo)
        self.assertEqual(r.trace["edits"], [])

    def test_no_dispatch_on_oversize(self):
        r = ar.Research("x"*ar.MAX_INPUT, "", lambda *_: self.fail("oversize request"))
        self.assertFalse(r.plan()["tasks"])
        self.assertIn("partner", r.trace["failures"])

    def test_each_action_line_once(self):
        lines = ar.numbered("\n".join(["A"*70]*100))
        slices = list(ar.windows(lines, 300))
        self.assertEqual([k for s in slices for k in s], list(lines))
        self.assertTrue(all(len(ar.serialize(s)) <= 300 for s in slices))

    def test_no_unapproved_change(self):
        r = ar.Research("Facts", "", None)
        r.trace.update(snapshot=ar.patches.digest("old"), findings=[])
        with self.assertRaises(ValueError):
            ar.correct(r, "different", lambda _: True)