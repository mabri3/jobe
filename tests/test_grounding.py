"""Offline checks that only confirmed source text is presented as evidence. No model calls.

Every provision here is invented, so nothing can pass because a model or a test already
knows the law. Most tests run the whole pipeline with scripted models and look at what
each later stage was shown.
"""

import contextlib
import hashlib
import io
import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from unittest.mock import patch

from scripts import reg_pipeline as pipeline

INVENTORY = "7_cfr_888_inventory"
PERMITS = "8_cfr_888_permits"
STORAGE = "15_usc_storage"
TAG = "[UNVERIFIED — COUNSEL CHECK]"
MISSING = "15 U.S.C. § 9301(b)"
INVENTED = "A keeper may not tell any person other than the owner about a shortage."

COUNTS = "a keeper must not release goods before counting them."
NOTICE = "A keeper must send written notice within 15 days after finding a shortage."
RECORDS = "A keeper must keep each count for three years."
DELIVERY = "A carrier must keep each delivery record for $500,000 of goods."
PERMIT = "An officer must not release goods before checking the permit."
STORE = "A person shall store goods in a dry place."
MARK = "A person shall mark each bin with the owner's name."
NIGHT = "A count made after closing satisfies the rule for the next day."
MANUAL = "A keeper may tell another person about a shortage when the examiner agrees."

FILES = {
    f"primary/{INVENTORY}/part_888.md": f"""# 7 CFR Part 888

### Subpart A—Stores

#### § 888.10 Inventory checks.

(a) *Daily counts.* Except as provided in paragraph (c) of this section, {COUNTS}

(b) *Shortages*—(1) *Timing.* {NOTICE} See 15 U.S.C. 9401(a).

(2) *Content.* The notice must state each of the following:

(i) The goods that are missing; and

(ii) The date of the last count.

(c) *Sealed bins.* A keeper may release a sealed bin without counting it, unless the seal is broken.

#### § 888.10b Count records.

{RECORDS}

#### § 888.10b-2 Delivery records.

{DELIVERY}
""",
    f"primary/{INVENTORY}/supplement_i_to_part_888.md": f"""# Supplement I to Part 888

## 10(a) Daily counts

1. *Night counts.* {NIGHT}
""",
    f"primary/{PERMITS}/part_888.md": f"""# 8 CFR Part 888

#### § 888.10 Permit checks.

(a) {PERMIT}

(b) The date of the last count.
""",
    f"primary/{STORAGE}/15_usc_9201s.md": f"# 15 U.S.C. § 9201s\n\n## §9201s. Storage\n\n## (a) In general\n\n{STORE}\n",
    f"primary/{STORAGE}/15_usc_9201s-3.md": f"# 15 U.S.C. § 9201s-3\n\n## §9201s–3. Marks\n\n{MARK}\n",
    "exam_manuals/storage_manual/shortages.md": f"# Storage Manual\n\n## Page 9301\n\n{MANUAL}\n",
}


def write_corpus(folder, files):
    corpus = Path(folder) / "corpus"
    for name, text in files.items():
        (corpus / name).parent.mkdir(parents=True, exist_ok=True)
        (corpus / name).write_text(text, encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        pipeline.search_corpus.build_index(corpus, corpus / ".corpus_index.sqlite", None, "none")
    return corpus


def make_plan(**changes):
    """Track 4 asks for a statute that the corpus does not have, so search returns other text."""
    queries = [
        ("count goods", "primary", INVENTORY),
        ("shortage notice", "primary", INVENTORY),
        ("shortage", "exam_manuals", ""),
        ("tell another person about a shortage", "primary", "15_usc_9301"),
    ]
    tracks = [
        {"name": f"Track {n}", "focus": "", "queries": [{"query": q, "bucket": b, "doc": d}]}
        for n, (q, b, d) in enumerate(queries, start=1)
    ]
    plan = {
        "primary_docs": [INVENTORY, PERMITS],
        "required_authorities": [{"citation": MISSING, "track": 4}],
        "tracks": tracks,
    }
    return {**plan, **changes}


class ScriptedPool:
    """Plays every model from a script and keeps what each one was shown."""

    def __init__(self, plan, scouts, draft="Memo", repair=""):
        self.plan, self.scouts, self.draft, self.repair = plan, scouts, draft, repair
        self.shown = {}

    def pick(self, role, idx=None):
        return role if idx is None else f"{role}:{idx}"

    def chat(self, endpoint, system, user, **kwargs):
        if system == pipeline.PLANNER_SYSTEM:
            return json.dumps(self.plan), {}
        if system == pipeline.SECTION_SYSTEM:
            keys = re.findall(r"(?m)^(\d+:\S+) \|", user)
            return json.dumps({"track_1": keys[:1], "track_2": keys[1:]}), {}
        fixing = system == pipeline.REPAIR_SYSTEM
        self.shown["fix" if fixing else endpoint] = user
        if endpoint.startswith("scouts"):
            return self.scouts.get(int(endpoint[-1]) + 1, ""), {}
        return self.repair if fixing else self.draft, {}


class PipelineCase(unittest.TestCase):
    files = FILES

    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.corpus = write_corpus(folder.name, cls.files)

    def ask(self, scouts, plan=None, question="What must a keeper do about a shortage?", **options):
        """Run the pipeline. `scouts` maps a track number to that Scout's output."""
        script = {key: options.pop(key) for key in ("draft", "repair") if key in options}
        pool = ScriptedPool(plan or make_plan(), scouts, **script)
        typed = patch.object(pipeline.grounding, "select_packet", pipeline.grounding.ground_packet)
        with typed:  # these Scouts type out quotations, as in runs made before passages had addresses
            memo, trace = pipeline.run_pipeline(question, pool, corpus_dir=self.corpus, **options)
        return memo, trace, pool.shown

    def evidence(self, output, track=1, **options):
        """The quotations the Drafter was shown after one Scout answered with `output`."""
        return self.ask({track: output}, **options)[2]["drafter"].partition("### Scout 1")[2]


class QuotationTest(PipelineCase):
    def test_words_from_a_later_source_do_not_pass_under_an_earlier_citation(self):
        output = (
            f'7 CFR § 888.10b: "{RECORDS}"\n'
            f'7 CFR § 888.10b: "{PERMIT}"\n'  # verbatim, but from 8 CFR § 888.10
            f'8 CFR § 888.10(a): "{PERMIT}"'
        )
        _, trace, shown = self.ask({2: output})
        self.assertIn(f'7 CFR § 888.10b: "{RECORDS}"', shown["drafter"])
        self.assertIn(f'8 CFR § 888.10(a): "{PERMIT}"', shown["drafter"])
        self.assertEqual(shown["drafter"].count(PERMIT), 1)
        rejected = trace["stages"]["scouts"]["calls"][1]["rejected"]
        self.assertEqual([item["text"] for item in rejected], [PERMIT])
        self.assertIn("8 CFR § 888.10", rejected[0]["reason"])

        # The first Scout really has § 888.10; that does not vouch for the fourth one's words.
        _, trace, shown = self.ask(
            {1: f'7 CFR § 888.10(b)(1): "{NOTICE}"', 4: f'7 CFR § 888.10(b)(1): "{INVENTED}"'}
        )
        self.assertIn(NOTICE, shown["drafter"])
        self.assertNotIn(INVENTED, shown["drafter"])

    def test_invalid_quotations_do_not_take_valid_ones_with_them(self):
        kept = [f'7 CFR § 888.10(b)(1): "{NOTICE}"', f'7 CFR § 888.10(a): "… {COUNTS}"']
        for output in (
            f'7 CFR § 888.10(b)(1): "{NOTICE}"\n{MISSING}: "{INVENTED}"\n7 CFR § 888.10(a): "{COUNTS}"',
            f'7 CFR § 888.10(b)(1): "{NOTICE}" and "{INVENTED}"\n7 CFR § 888.10(a): Keepers count. "{COUNTS}"',
            f'"{NOTICE}" (7 CFR § 888.10(b)(1)). "{INVENTED}" ({MISSING}). "{COUNTS}" (7 CFR § 888.10(a))',
            f'**7 CFR § 888.10(b)(1)**\n- "{NOTICE}"\n- "{INVENTED}"\n\n7 CFR § 888.10(a) {COUNTS}\nCounting is a daily duty.',
        ):
            with self.subTest(output=output):
                shown = self.evidence(output)
                for line in kept:
                    self.assertIn(line, shown)
                self.assertNotIn(INVENTED, shown)
                self.assertNotIn("Keepers count", shown)
                self.assertNotIn("daily duty", shown)

    def test_a_quotation_must_match_as_a_whole(self):
        for citation, words, track in (
            ("7 CFR § 888.10(b)(1)", NOTICE.replace("15", "5"), 1),
            ("7 CFR § 888.10(b)(1)", NOTICE.replace("must", "may"), 1),
            ("7 CFR § 888.10(b)(1)", NOTICE.replace("written notice", "written … notice"), 1),
            ("7 CFR § 888.10(b)(1)", NOTICE.replace("a shortage", "a [large] shortage"), 1),
            ("7 CFR § 888.10(b)(1)", NOTICE[:-1] + " or any loss.", 1),
            ("7 CFR § 888.10(a)", COUNTS.replace("must not", "must"), 1),
            ("7 CFR § 888.10(a)", f"{NOTICE} {COUNTS}", 1),  # two passages joined
            ("7 CFR § 888.10(b)(2)", "The notice must state each of the following: The date of the last count.", 1),
            ("7 CFR § 888.10(c)", "A keeper may release a sealed bin without counting it.", 1),  # hides "unless"
            ("7 CFR § 888.10(a)", f"(a) as provided in paragraph (c) of this section, {COUNTS}", 1),  # drops "Except"
            ("7 CFR § 888.10(a)", f"as provided in paragraph (c) of this section, {COUNTS}", 1),
            ("7 CFR § 888.10(a)", "release goods before counting them.", 1),  # drops "must not"
            ("7 CFR § 888.10b-2", "A carrier must keep each delivery record for $500", 2),
            ("7 CFR § 888.10", "§ 888.10 Inventory checks.", 1),  # a heading states no rule
            ("7 CFR § 888.10(b)(1)", "Timing.", 1),
            ("7 CFR § 888.10(a), comment 1:", "1. Night counts.", 1),
        ):
            with self.subTest(words=words):
                self.assertNotIn(words, self.evidence(f'{citation}: "{words}"', track))
                self.assertNotIn(words, self.evidence(f"{citation} {words}", track))

        for prose in ("Scout quotation", "A keeper has 15 days.", "7 CFR § 888.10(b)(1) gives 15 days."):
            with self.subTest(prose=prose):
                self.assertNotIn(prose, self.evidence(prose))

    def test_a_cut_inside_a_sentence_is_visible(self):
        raw = """=== corpus/primary/7_cfr_888_inventory/part_888.md:1-9 | § 888.30 Calls. [FULL SECTION] ===
#### § 888.30 Calls.

(a) A keeper must not do any of these things—

(1) Call an owner after 9 p.m. local time, unless the owner asks; or

(2) Hide a "call made after hours" from an owner.

(b) Log each call made after hours.

=== corpus/exam_manuals/storage_manual/calls.md:1-4 | Page 3 ===
Keepers are told that they may
call the owner first and
then the carrier. Keepers log each call.

=== corpus/primary/7_cfr_888_inventory/supplement_i_to_part_888.md:1-3 | 30(a) Calls ===
1. *Voice mail.* A message such as ”Call me” is a call.
"""
        comment = "7 CFR Part 888, Supplement I (on § 888.30), 30(a) Calls"
        for output, shown in (
            # The dash shows that a list follows. The period in "9 p.m." does not end the sentence.
            (
                '7 CFR § 888.30(a): "A keeper must not do any of these things"\n(1) Call an owner after 9 p.m.',
                '7 CFR § 888.30(a): "A keeper must not do any of these things— (1) Call an owner after 9 p.m. …"',
            ),
            # Nor does a line break in text converted from a PDF.
            (
                'Storage Manual: "call the owner first and then the carrier."',
                'storage manual, calls: "… call the owner first and then the carrier."',
            ),
            ('Storage Manual: "Keepers log each call."', 'storage manual, calls: "Keepers log each call."'),
            # Quote marks inside a source, even misprinted ones, do not end the quotation.
            (
                f'[S3] {comment}: "A message such as ”Call me” is a call."',
                f'{comment}: "A message such as ”Call me” is a call."',
            ),
            # A changed passage does not leave behind the phrase it had in quote marks.
            ('7 CFR § 888.30(a)(2): "Show a "call made after hours" to an owner."', ""),
        ):
            with self.subTest(output=output):
                self.assertEqual(pipeline.grounding.ground_packet(raw, output).text, shown)

    def test_lookalike_citations_are_told_apart(self):
        plan = make_plan()
        plan["tracks"][3]["queries"] = [{"query": "store goods mark bin", "bucket": "primary", "doc": STORAGE}]
        for right, wrong, words, track in (
            ("8 CFR § 888.10(a)", "7 CFR § 888.10(a)", PERMIT, 2),
            ("7 CFR § 888.10b-2", "7 CFR § 888.10b", DELIVERY, 2),
            ("7 CFR § 888.10b", "7 CFR § 888.10", RECORDS, 2),
            ("15 U.S.C. § 9201s(a)", "15 U.S.C. § 9201s-3(a)", STORE, 4),
            ("15 U.S.C. § 9201s-3", "15 U.S.C. § 9201s", MARK, 4),
            ("15 U.S.C. § 9201s-3", "16 U.S.C. § 9201s-3", MARK, 4),
        ):
            with self.subTest(right=right, wrong=wrong):
                self.assertIn(f'{right}: "{words}"', self.evidence(f'{right}: "{words}"', track, plan=plan))
                self.assertNotIn(words, self.evidence(f'{wrong}: "{words}"', track, plan=plan))

        # An official comment explains the rule. It is not the rule.
        self.assertNotIn(NIGHT, self.evidence(f'7 CFR § 888.10(a): "{NIGHT}"'))
        shown = self.evidence(f'7 CFR § 888.10(a), comment 10(a)-1: "{NIGHT}"')
        self.assertIn(f'7 CFR Part 888, Supplement I (on § 888.10), 10(a) Daily counts: "{NIGHT}"', shown)
        self.assertNotIn(NIGHT, self.evidence(f'7 CFR § 888.10b, comment 1: "{NIGHT}"'))

        # Both titles have a § 888.10 with these words, so a bare number does not say which.
        raw = "\n\n".join(
            f"=== corpus/primary/{doc}/part_888.md:1-3 | § 888.10 Checks. [FULL SECTION] ===\n"
            f"#### § 888.10 Checks.\n\n{RECORDS}" for doc in (INVENTORY, PERMITS)
        )
        ground = pipeline.grounding.ground_packet
        self.assertEqual(ground(raw, f'§ 888.10: "{RECORDS}"').quotes, [])
        self.assertEqual(ground(raw, f'8 CFR § 888.10: "{RECORDS}"').text, f'8 CFR § 888.10: "{RECORDS}"')
        self.assertEqual(ground(raw, f'[S1] § 888.10: "{RECORDS}"').text, f'7 CFR § 888.10: "{RECORDS}"')
        self.assertEqual(ground(raw, f'[S1] 8 CFR § 888.10: "{RECORDS}"').quotes, [])

        # A cross-reference inside the rule is not a new source, unless it stands alone.
        rule = "A keeper covered by 8 CFR § 888.10 (permits) must post a list."
        raw = raw.replace(RECORDS, f"{rule}\n\nEach list lasts a year.", 1)
        cited = ground(raw, f"7 CFR § 888.10\n{rule}\nEach list lasts a year.\n8 CFR § 888.10\n{RECORDS}\n7 CFR § 888.10 ___")
        self.assertEqual(cited.text, f'7 CFR § 888.10: "{rule} Each list lasts a year."\n\n8 CFR § 888.10: "{RECORDS}"')

        # Nor does a label decide: the heading in the text has to agree with it.
        self.assertEqual(ground(raw.replace("#### § 888.10 ", "#### § 888.11 "), f'8 CFR § 888.10: "{RECORDS}"').quotes, [])

    def test_genuine_neighbors_are_all_kept(self):
        content = "The notice must state each of the following:"
        output = f"""7 CFR § 888.10(a): "Except as provided in paragraph (c) of this section, {COUNTS}"
[S1] 7 CFR § 888.10(b)(1): "(b)(1) {NOTICE}"
7 C.F.R. § 888.10(b)(2)
(2) {content}
(i) The goods that are missing; and
(ii) The date of the last count.
7 CFR § 888.10(b)(1): "A keeper may release a sealed bin without counting it …"
"""
        shown = self.evidence(output)
        for line in (
            f'7 CFR § 888.10(a): "Except as provided in paragraph (c) of this section, {COUNTS}"',
            f'7 CFR § 888.10(b)(1): "{NOTICE}"',
            # A list stays with its lead-in.
            f'7 CFR § 888.10(b)(2): "{content} (i) The goods that are missing; and (ii) The date of the last count."',
            # The words are in paragraph (c), so the wrong paragraph is not repeated.
            '7 CFR § 888.10: "A keeper may release a sealed bin without counting it …"',
        ):
            self.assertIn(line, shown)

        shown = self.evidence(f'7 CFR § 888.10b: "{RECORDS}"\n7 CFR § 888.10b-2: "{DELIVERY}"\n8 CFR § 888.10(a): "{PERMIT}"', 2)
        for words in (RECORDS, DELIVERY, PERMIT):
            self.assertEqual(shown.count(words), 1)
        self.assertIn(f'storage manual, shortages: "{MANUAL}"', self.evidence(f'Storage Manual: "{MANUAL}"', 3))

    def test_a_restored_list_is_checked_like_any_quotation(self):
        scouts = {1: f'7 CFR § 888.10(b)(1): "{NOTICE}"'}
        genuine = "(2) *Content.* The notice must state each of the following:\n(i) The goods that are missing; and"
        for pin, passage, accepted in (
            ("7 CFR § 888.10(b)(2)", genuine, True),
            ("7 CFR § 888.10(b)(2)", genuine.replace("missing", "damaged"), False),
            ("7 CFR § 888.10(a)(2)", genuine, False),
            ("8 CFR § 888.10(b)(2)", genuine, False),
        ):
            def restore(raw, spans, packet, pin=pin, passage=passage):
                return (f"{pin}\n{passage}\n\n{packet}", [pin]) if NOTICE in packet else (packet, [])

            with self.subTest(pin=pin, passage=passage), patch.object(pipeline, "complete_qualified_lists", restore):
                _, trace, shown = self.ask(scouts)
                self.assertEqual(passage in shown["drafter"], accepted)
                self.assertIn(NOTICE, shown["drafter"])
                call = trace["stages"]["scouts"]["calls"][0]
                self.assertEqual(call["restored_lists"], [pin] if accepted else [])


class CoverageTest(PipelineCase):
    def test_a_missing_authority_is_reported_to_every_stage(self):
        """The planner needs a statute the corpus lacks, and the Scout makes one up."""
        scouts = {
            1: f'7 CFR § 888.10(b)(1): "{NOTICE}"',
            4: f'{MISSING}: "{INVENTED}"\n{MISSING}: "{NOTICE}"',  # invented, then borrowed
        }
        claim = f"Under {MISSING}, a keeper may not tell a neighbor."
        for parallel in (False, True):
            with self.subTest(parallel=parallel):
                memo, trace, shown = self.ask(scouts, draft=claim, repair=claim, parallel_draft=parallel)
                self.assertIn(f"{MISSING}: SOURCE_NOT_FOUND", shown["scouts:3"])
                self.assertNotIn(MISSING, shown["scouts:0"])
                stages = ["parallel_drafters:0", "parallel_drafters:1"] if parallel else ["drafter"]
                for stage in [*stages, "repair", "fix"]:
                    self.assertIn(f"SOURCE_NOT_FOUND: {MISSING} — not in the source library", shown[stage], stage)
                    self.assertNotIn(INVENTED, shown[stage], stage)
                    self.assertEqual(shown[stage].count(NOTICE), 1, stage)
                # Both models kept the claim, so the program labels it.
                self.assertIn(f"{MISSING} {TAG}", memo)
                self.assertEqual(len(re.findall(re.escape(MISSING), memo)), memo.count(f"{MISSING} {TAG}"))
                self.assertEqual(trace["stages"]["lint"]["status"], "FAIL")
                self.assertEqual(trace["stages"]["lint"]["verified_citations"], 0)
        needs = {need["authority"]: need for need in trace["required_authorities"]}
        self.assertEqual(list(needs), [MISSING])
        self.assertEqual(
            {key: needs[MISSING][key] for key in ("track", "in_corpus", "supplied", "status")},
            {"track": 4, "in_corpus": False, "supplied": False, "status": "SOURCE_NOT_FOUND"},
        )
        json.dumps(trace)

    def test_a_memo_that_omits_a_gap_has_it_added(self):
        scouts = {1: f'7 CFR § 888.10(b)(1): "{NOTICE}"'}
        silent = "Send the notice within 15 days. 7 CFR § 888.10(b)(1)."
        memo, trace, shown = self.ask(scouts, draft=silent)
        self.assertNotIn("fix", shown)
        self.assertTrue(memo.startswith(silent))
        self.assertIn(f"- {MISSING} {TAG}: not in the source library.", memo)
        self.assertEqual(trace["stages"]["lint"]["status"], "PASS")
        self.assertEqual(trace["stages"]["lint"]["disclosed_gaps"], [MISSING])
        candid = f"{silent} Whether {MISSING} {TAG} limits what a keeper may say is open."
        self.assertEqual(self.ask(scouts, draft=candid)[0], candid + "\n")

    def test_scouts_can_report_a_missing_source(self):
        output = (
            f'7 CFR § 888.10(b)(1): "{NOTICE}"\n'
            "SOURCE_NOT_FOUND: 15 U.S.C. § 9401(a) — it requires notice to the owner\n"
            "SOURCE_NOT_FOUND: 7 CFR § 888.10(c)\n"  # wrong: this Scout has it
            "SOURCE_NOT_FOUND: 7 CFR § 888.10(z)\n"
            "SOURCE_NOT_FOUND: Storage Act section 4"
        )
        _, trace, shown = self.ask({1: output})
        shown = shown["drafter"]
        self.assertIn("SOURCE_NOT_FOUND: 15 U.S.C. § 9401(a) — not among the sources retrieved", shown)
        self.assertNotIn("notice to the owner", shown)
        self.assertNotIn("SOURCE_NOT_FOUND: 7 CFR § 888.10(c)", shown)
        self.assertIn("SOURCE_NOT_FOUND: 7 CFR § 888.10(z)", shown)
        self.assertNotIn("Storage Act section 4", shown)
        reasons = [item["reason"] for item in trace["stages"]["scouts"]["calls"][0]["rejected"]]
        self.assertEqual(reasons, ["reported missing without a citation"])

    def test_the_corpus_having_a_source_does_not_mean_it_was_quoted(self):
        needs = [{"citation": c, "track": 2} for c in ("7 CFR § 888.10(b)(2)", "7 CFR § 888.10(b)(1)")]
        _, trace, shown = self.ask({1: f'7 CFR § 888.10(b)(1): "{NOTICE}"'}, make_plan(required_authorities=needs))
        self.assertIn("NOT_QUOTED: 7 CFR § 888.10(b)(2) — retrieved, but", shown["drafter"])
        status = {need["authority"]: need["status"] for need in trace["required_authorities"]}
        self.assertEqual(status["7 CFR § 888.10(b)(1)"], "QUOTED")

    def test_packing_cannot_drop_the_gaps(self):
        plan = make_plan(required_authorities=[MISSING, "7 CFR § 888.10(c)"])
        sealed = "A keeper may release a sealed bin without counting it, unless the seal is broken."
        scouts = {1: f'7 CFR § 888.10(b)(1): "{NOTICE}"\n7 CFR § 888.10(c): "{sealed}"'}
        dropped = 0
        for words in range(16, 36):
            shown = self.ask(scouts, plan, scout_max_words=words)[2]["drafter"]
            self.assertIn(f"SOURCE_NOT_FOUND: {MISSING}", shown)
            # A quotation that packing leaves out no longer counts as quoted.
            self.assertEqual("NOT_QUOTED: 7 CFR § 888.10(c)" in shown, sealed not in shown, words)
            dropped += sealed not in shown
        self.assertTrue(0 < dropped < 20)

    def test_plans_name_authorities_in_many_ways(self):
        def required(plan, question=""):
            needs = pipeline.required_authorities(plan, plan.get("tracks", []), question, self.corpus)
            return {need["authority"]: (need["track"], need["in_corpus"]) for need in needs}

        listed = [
            {"citation": "15 USC 9301(b)", "track": 3}, "15 U.S.C. § 9301", {"citation": "8 C.F.R. 888.10(a)", "track": "2"},
            {"citation": "7 CFR § 888.10(z)", "track": 1}, {"citation": "7 CFR Part 888, Supplement I", "track": 2},
            {"citation": "7 CFR Part 888, Appendix B", "track": 2}, {"citation": "Storage Manual", "track": 3},
            {"citation": "Transport Handbook", "track": 3}, {"citation": None}, {"track": 1}, 7, ["x"],
        ]
        self.assertEqual(required({"required_authorities": listed}), {
            MISSING: (3, False), "8 CFR § 888.10(a)": (4, True), "7 CFR § 888.10(z)": (1, False),
            "7 CFR Part 888, Supplement I": (2, True), "7 CFR Part 888, Appendix B": (2, False),
            "Storage Manual": (3, True), "Transport Handbook": (3, False),
        })
        # Plans without the list still show what they need in their queries and document names.
        older = make_plan()
        del older["required_authorities"]
        older["tracks"][0]["queries"][0]["query"] = "notice § 888.10b-2"
        self.assertEqual(required(older, "Does 16 CFR 700.1 apply?"), {
            "7 CFR § 888.10b-2": (1, True), "15 U.S.C. § 9301": (4, False), "16 CFR § 700.1": (4, False),
        })
        self.assertEqual(required({"required_authorities": "none"}), {})
        # A statute's name must not match the regulation that carries it in its slug.
        reg = pipeline.grounding.identify("corpus/primary/7_cfr_888_reg_q_storact/part_888.md", "§ 888.1 Scope.")
        self.assertFalse(pipeline.grounding.is_source("STORACT", reg))
        self.assertTrue(pipeline.grounding.is_source("Regulation Q", reg))


class WindowTest(PipelineCase):
    """A section too long to send whole: only the part that was sent can be quoted."""

    LATE = "A keeper must refuse any crate that arrives after sunset."
    LAST = "A keeper must log each refusal in ink."
    files: ClassVar[dict[str, str]] = {
        f"primary/{INVENTORY}/part_888.md": "# 7 CFR Part 888\n\n#### § 888.20 Crates.\n\n(a) *Sizes.* These sizes apply:\n\n"
        + "\n\n".join(f"({n}) Crate size {n} is {n} feet long, {n} feet wide and {n} feet high." for n in range(1, 700))
        + f"\n\n(b) *Arrivals*—(1) *Late crates.* {LATE}\n\n(2) *Log.* {LAST}\n",
    }

    def test_only_supplied_text_counts(self):
        scouts = {1: f'7 CFR § 888.20(b)(1): "{self.LATE}"\n7 CFR § 888.20(a)(3): "Crate size 3 is 3 feet long, 3 feet wide and 3 feet high."'}
        plan = make_plan(primary_docs=[INVENTORY], required_authorities=[])
        for track in plan["tracks"]:
            track["queries"] = []
        _, trace, shown = self.ask(scouts, plan)
        self.assertTrue(trace["selected_sections"][0]["window"])
        self.assertNotIn(self.LATE, shown["scouts:0"])
        self.assertNotIn(self.LATE, shown["drafter"])  # true, in the corpus, but never supplied
        self.assertIn("7 CFR § 888.20(a)(3): ", shown["drafter"])

        # Requiring the paragraph brings its own window, placed correctly in the outline.
        plan["required_authorities"] = [{"citation": "7 CFR § 888.20(b)(2)", "track": 1}]
        scouts[1] += f'\n7 CFR § 888.20(b)(2): "{self.LAST}"'
        _, trace, shown = self.ask(scouts, plan)
        self.assertEqual([s["section"] for s in trace["selected_sections"]], ["7:888.20"])
        self.assertIn("7 CFR § 888.20(b)(2): in S2", shown["scouts:0"])
        self.assertIn(f'7 CFR § 888.20(b)(1): "{self.LATE}"', shown["drafter"])
        self.assertIn(f'7 CFR § 888.20(b)(2): "{self.LAST}"', shown["drafter"])
        self.assertEqual(trace["required_authorities"][0]["status"], "QUOTED")


class MemoTest(PipelineCase):
    def test_a_memo_may_cite_only_what_it_was_shown(self):
        _, _, shown = self.ask({1: f'7 CFR § 888.10(b)(1): "{NOTICE} See 15 U.S.C. 9401(a)."'})
        evidence = shown["drafter"].partition("Evidence Packets:\n")[2]

        def problems(memo):
            return [item["citation"] for item in pipeline.check_memo(memo, evidence, self.corpus)["unverified_citations"]]

        for memo in (
            "7 CFR § 888.10(b)(1)", "7 CFR § 888.10", "7 CFR Part 888",
            f"{MISSING} {TAG}", f"15 U.S.C. §§ 9301(b) and 9402 {TAG}",
        ):
            self.assertEqual(problems(f"See {memo}."), [], memo)
        for memo in (
            "7 CFR § 888.10b",  # real, and named in the headings, but no words were shown
            "7 CFR § 888.10(a)", "8 CFR § 888.10(a)", "15 U.S.C. § 9401(a)", "15 U.S.C. § 9201s", MISSING, "Storage Act § 9301(b)",
        ):
            self.assertEqual(len(problems(f"See {memo}.")), 1, memo)
        supported = pipeline.grounding.unsupported_citations
        self.assertEqual(len(supported("See 15 U.S.C. § 9401(a).", evidence)), 1)
        self.assertEqual(supported("See § 888.10(b)(1).", evidence), [])  # the title is clear here
        self.assertEqual(len(supported("See § 888.10(c).", evidence)), 1)
        # A broad citation cannot verify an unseen child paragraph.
        broad = evidence.replace("888.10(b)(1):", "888.10(b):")
        self.assertEqual(len(supported("See § 888.10(b)(2).", broad)), 1)
        # A tag covers its own citation, not every other one in the paragraph.
        self.assertEqual(problems(f"See {MISSING} {TAG} and 7 CFR § 888.10b."), ["7 CFR § 888.10b"])

    def test_only_quoted_list_items_and_comments_pass(self):
        pin = "7 CFR § 888.10(b)(2)"
        evidence = self.evidence(f'{pin}: "The notice must state each of the following: (i) The goods that are missing; and"')
        check = pipeline.grounding.unsupported_citations
        self.assertFalse(check(pin + "(i)", evidence))
        self.assertTrue(check(pin + "(ii)", evidence))
        comment = "7 CFR § 888.10(a), Comment 10(a)-1"
        evidence = self.evidence(f'{comment}: "{NIGHT}"')
        self.assertFalse(check(comment, evidence))
        self.assertTrue(check(comment[:-1] + "2", evidence))
        self.assertTrue(check("7 CFR § 888.10(a)", evidence))

    def test_warning_scope(self):
        memo = f"See 7 CFR § 888.10 and {MISSING} {TAG}. Also 7 CFR Part 888, Supplement I {TAG}."
        gaps = ["7 CFR § 888.10(c)", "7 CFR Part 888, Appendix B"]
        evidence = "\n".join(f"NOT_QUOTED: {name} — absent" for name in [*gaps, MISSING])
        self.assertEqual(pipeline.grounding.disclose_gaps(memo, evidence)[1], gaps)
        mixed = f"See {MISSING} {TAG} and 7 CFR § 888.10(z)."
        report = pipeline.legal_lint.lint_text(mixed, "test", self.corpus, "general")
        self.assertEqual([x["citation"] for x in report["unverified_citations"]], ["7 CFR § 888.10(z)"])

    def test_split_sections_and_named_statute_files(self):
        files = {
            f"primary/{INVENTORY}/part.md": "#### § 888.40 Goods.\n(a) First.\n#### Figure 1\n(b) Second.",
            f"primary/{STORAGE}/storage.md": f"## §9202. Stores\n{STORE}\n## §9203. Marks\n{MARK}",
            f"primary/{INVENTORY}/appendix_e_commentary.md": "# Appendix E\nText.",
        }
        with TemporaryDirectory() as folder:
            corpus = write_corpus(folder, files)
            catalog = pipeline.source_catalog(corpus)
            self.assertIn("Figure 1", [row["heading"] for _, row in catalog])

            def get(cite):
                return pipeline.authority_text(corpus, catalog, cite)

            self.assertIn("Second.", get("7 CFR § 888.40(b)"))
            self.assertIn(MARK, get("15 U.S.C. § 9203"))
            self.assertNotIn(STORE, get("15 U.S.C. § 9203"))
            self.assertEqual(get("7 CFR Part 888, Appendix E"), "")

    def test_repair_is_told_the_reason_and_cannot_hide_the_problem(self):
        scouts = {1: f'7 CFR § 888.10(b)(1): "{NOTICE}"'}
        draft = "Keep counts for three years. 7 CFR § 888.10b. Send notice. 7 CFR § 888.10(b)(1)."
        clean = f"Send notice. 7 CFR § 888.10(b)(1). The effect of {MISSING} {TAG} is open."
        memo, trace, shown = self.ask(scouts, draft=draft, repair=clean)
        self.assertIn("not in the supplied evidence", shown["fix"])
        self.assertEqual(memo, clean + "\n")
        self.assertEqual(trace["stages"]["lint"]["status"], "PASS")
        self.assertEqual(trace["stages"]["lint"]["marked_unverified"], [])

        worse = f"Store goods. 15 U.S.C. § 9201s(a). {clean}"
        memo, trace, _ = self.ask(scouts, draft=draft, repair=worse)
        self.assertIn(f"15 U.S.C. § 9201s(a) {TAG}", memo)
        self.assertEqual(trace["stages"]["lint"]["status"], "FAIL")
        self.assertEqual(trace["stages"]["lint"]["marked_unverified"], ["15 U.S.C. § 9201s(a)"])
        self.assertEqual(trace["stages"]["lint"]["verified_citations"], 1)

    def test_a_saved_run_replays_without_models(self):
        scouts = {
            1: f'7 CFR § 888.10(b)(1): "{NOTICE}"\n7 CFR § 888.10(a): "{INVENTED}"',
            2: f'7 CFR § 888.10b: "{RECORDS}"', 4: f'{MISSING}: "{INVENTED}"',
        }
        with TemporaryDirectory() as folder:
            _, trace, shown = self.ask(scouts, scratch_dir=Path(folder))
            saved = {path.name: path.read_text(encoding="utf-8") for path in Path(folder).iterdir()}
        outputs = [saved.get(f"scout_{n}_original.md", "") for n in range(1, 5)]
        excerpts = [saved.get(f"scout_{n}_raw.md", "") for n in range(1, 5)]
        self.assertEqual(outputs[0], scouts[1])
        self.assertIn(saved["evidence.md"], shown["drafter"])
        question = "What must a keeper do about a shortage?"
        trace = json.loads(json.dumps(trace))
        trace["stages"]["retrieval"].pop("numbered_passages", None)
        del trace["stages"]["retrieval"]["excerpt_sha256"]
        excerpts = [pipeline.grounding.TAG_RE.sub("", text) for text in excerpts]
        evidence, record = pipeline.replay_evidence(question, trace, outputs, self.corpus, excerpts=excerpts)
        self.assertEqual(evidence, saved["evidence.md"])
        trace["stages"]["retrieval"]["excerpt_sha256"] = [hashlib.sha256(t.encode()).hexdigest() for t in excerpts]
        self.assertEqual(record["required_authorities"], trace["required_authorities"])
        packet = pipeline.grounding.ground_packet(saved["scout_1_raw.md"], outputs[0])
        self.assertEqual(packet.text, saved["scout_1.md"])
        self.assertEqual([item["text"] for item in packet.rejected], [INVENTED])
        with self.assertRaisesRegex(ValueError, "recorded inputs"):
            pipeline.replay_evidence(question, trace, outputs, self.corpus, excerpts=[*excerpts[:-1], "different"])
        with self.assertRaisesRegex(ValueError, "per Scout track"):
            pipeline.replay_evidence(question, trace, outputs[:-1], self.corpus, excerpts=excerpts)
        trace["stages"]["retrieval"].pop("numbered_passages", None)
        del trace["stages"]["retrieval"]["excerpt_sha256"]
        # A trace from before this check existed names the gap through its queries.
        del trace["required_authorities"]
        evidence, _ = pipeline.replay_evidence(question, trace, outputs, self.corpus, excerpts=excerpts)
        self.assertIn("SOURCE_NOT_FOUND: 15 U.S.C. § 9301 ", evidence)
        self.assertNotIn(INVENTED, evidence)


class LintIdentityTest(PipelineCase):
    def lint(self, text):
        return pipeline.legal_lint.lint_text(text, "test", self.corpus, "general")

    def test_a_matching_number_is_not_a_matching_citation(self):
        for memo in (
            "15 U.S.C. § 9301", "15 U.S.C. 9301(b)", "15 USC 9301",  # a page number in the manual
            "16 U.S.C. § 9201s", "15 U.S.C. § 9201", "15 U.S.C. § 9201s-4", "15 U.S.C. § 9201s(b)",
            "8 CFR § 888.10b-2", "8 C.F.R. 888.10b", "7 CFR § 888.10c", "7 CFR 888.999(z)", "7 CFR § 888.10(b)(9)",
            "9 CFR Part 888", "§ 888.10(a)",  # two titles have a § 888.10
            "15 U.S.C. §§ 9201s and 9301", "15 U.S.C. § 9401(b)",
        ):
            with self.subTest(memo=memo):
                report = self.lint(f"See {memo}.")
                self.assertEqual(report["status"], "FAIL")
                self.assertEqual(len(report["unverified_citations"]), 1)

    def test_only_the_cited_source_passes(self):
        memo = (
            "See § 888.10b-2 with 7 CFR § 888.10(b)(2)(ii), 8 C.F.R. 888.10(a), 7 CFR §§ 888.10b and 888.10b-2, "
            "7 CFR Part 888, 15 U.S.C. § 9201s(a), 15 USC 9201s-3, 15 U.S.C. § 9201s et seq."
        )
        report = self.lint(memo)
        self.assertEqual(report["unverified_citations"], [])
        self.assertEqual(report["verified_citations_count"], 9)
        self.assertEqual(self.lint("See 15 U.S.C. § 9401(a).")["status"], "FAIL")
        self.assertEqual(self.lint(f"See 15 U.S.C. § 9301(b) {TAG}.")["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
