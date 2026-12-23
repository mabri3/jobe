"""Offline checks that a Scout picks passages by address and Python copies the words. No model calls.

Every provision in the small corpus is invented, so nothing can pass because a model or a
test already knows the law. Most tests run the whole pipeline with scripted models, from
the request each Scout is sent to the evidence the Drafter is shown.
"""

import contextlib
import io
import json
import re
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import reg_pipeline as pipeline

grounding = pipeline.grounding
CORPUS = pipeline.ROOT / "corpus"
RULES, PERMITS, ACT = "7_cfr_777_storage", "8_cfr_777_permits", "15_usc_storage"
QUESTION = "What must a keeper do about a shortage?"
MISSING = "15 U.S.C. § 9601(b)"
INVENTED = "A keeper may not tell any person other than the owner about a shortage."

NOTICE = "A keeper must send written notice within 15 days after finding a shortage."
POST = "An officer must post each permit notice at the gate."
LOG = "A keeper must log each refusal in ink."
FILES = {
    f"primary/{RULES}/part_777.md": f"""# 7 CFR Part 777

### Subpart A—Stores

#### § 777.5 Shortage notices.

(a) *Duty.* {NOTICE}

(b) *Exceptions.* Paragraph (a) of this section does not apply if:

(1) The owner waives notice in writing; or

(2) The keeper—

(i) Replaces the goods within 5 days; and

(ii) Tells the owner before doing so.

(c) *Records.* A keeper must keep each notice for three years.

(1) Paper copies are enough.

#### § 777.6 Definitions.

For purposes of this part:

(a) *Bin* means a closed container that—

(1) Holds goods; and

(2) Bears a seal.

(b) *Keeper* means a person who stores goods for another.

#### § 777.7 Proof.

(a) *Tallies.* A keeper must prove each count.

(1) For purposes of paragraph (a) of this section, proof means:

(i) A signed tally; or

(ii) A sealed log.

#### § 777.9 Crates.

(a) *Sizes.* These sizes apply:

"""
    + "\n\n".join(f"({n}) Crate size {n} is {n} feet long, {n} feet wide and {n} feet high." for n in range(1, 500))
    + f"\n\n(b) *Refusals*—(1) *Late crates.* A keeper must refuse any late crate.\n\n(2) *Log.* {LOG}\n",
    f"primary/{RULES}/supplement_i_to_part_777.md": """# Supplement I to Part 777

## 5(a) Duty

1. *Timing.* The 15 days run from the day the keeper learns of the shortage. For example:

i. A keeper who counts the goods learns of a shortage on the day of the count.

ii. A keeper told of a shortage by a carrier learns of it that day.

2. *Form.* An email is a written notice.
""",
    f"primary/{PERMITS}/part_777.md": f"# 8 CFR Part 777\n\n#### § 777.5 Permit notices.\n\n(a) *Duty.* {POST}\n",
    f"primary/{ACT}/15_usc_9501.md": """# 15 U.S.C. § 9501

> Source: Official Code — https://example.invalid/9501

## §9501. Storage

## (a) In general

A person may store goods for another if—

(1) the person holds a permit; and

(2) the goods are insured.
""",
    "exam_manuals/storage_manual/notices.md": """# Storage Manual

## Page 4

Examiners should determine whether the keeper's
shortage notices:

• Reach the owner in time.

• Describe the missing
goods.
""",
}


def write_corpus(folder):
    corpus = Path(folder) / "corpus"
    for name, text in FILES.items():
        (corpus / name).parent.mkdir(parents=True, exist_ok=True)
        (corpus / name).write_text(text, encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        pipeline.search_corpus.build_index(corpus, corpus / ".corpus_index.sqlite", None, "none")
    return corpus


def make_plan():
    """Track 4 is told to look for a statute that the corpus does not have."""
    queries = [
        ("bin keeper", "primary", RULES),
        ("shortage notice timing", "primary", RULES),
        ("shortage notices", "exam_manuals", "storage_manual"),
        ("store goods for another", "primary", ACT),
    ]
    return {
        "primary_docs": [RULES, PERMITS],
        "required_authorities": [{"citation": MISSING, "track": 4}, {"citation": "7 CFR § 777.9(b)(2)", "track": 1}],
        "tracks": [
            {"name": f"Track {n}", "focus": "rules on telling others", "queries": [{"query": q, "bucket": b, "doc": d}]}
            for n, (q, b, d) in enumerate(queries, start=1)
        ],
    }


def address(shown, words):
    """The address printed on the passage that holds these words."""
    return re.search(rf"(?m)^[ \t]*\[(S\d+\.\d+)\] [^\n]*{re.escape(words)}", shown)[1]


def choose(*words, missing=()):
    """A Scout that picks the passages with these words, by the addresses it was shown."""
    return lambda user: json.dumps({"passages": [address(user, w) for w in words], "missing": list(missing)})


class ScriptedPool:
    """Plays every model. A Scout's script is its output, or a function of the request it was sent."""

    def __init__(self, scouts):
        self.scouts, self.shown = scouts, {}

    def pick(self, role, idx=None):
        return role if idx is None else f"{role}:{idx}"

    def chat(self, endpoint, system, user, **kwargs):
        if system == pipeline.PLANNER_SYSTEM:
            return json.dumps(make_plan()), {}
        if system == pipeline.SECTION_SYSTEM:
            tracks = {"track_1": ["7:777.6", "7:777.9"], "track_2": ["7:777.5", "7:777.7", "8:777.5"]}
            return json.dumps(tracks), {}
        self.shown[endpoint] = (system, user)
        if not endpoint.startswith("scouts"):
            return "Memo", {}
        script = self.scouts.get(int(endpoint[-1]) + 1, '{"passages": [], "missing": []}')
        return (script(user) if callable(script) else script), {}


class SelectionTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.corpus = write_corpus(folder.name)

    def ask(self, scouts, **options):
        """Run the pipeline. `scouts` maps a track number to that Scout's script."""
        pool = ScriptedPool(scouts)
        _, trace = pipeline.run_pipeline(QUESTION, pool, corpus_dir=self.corpus, **options)
        evidence = pool.shown["drafter"][1].partition("Evidence Packets:\n")[2]
        return evidence, trace["stages"]["scouts"]["calls"], pool.shown, trace

    def test_words_and_citations_come_from_the_chosen_passages(self):
        def scout(user):
            answer = json.loads(choose(NOTICE, POST, "An email is")(user))
            return json.dumps({**answer, "note": INVENTED, INVENTED: 1})

        evidence, calls, shown, _ = self.ask({2: scout})
        system, user = shown["scouts:1"]
        self.assertIn(f"[S1.1] (a) *Duty.* {NOTICE}\n\n[S1.2] (b) *Exceptions.*", user)
        self.assertNotRegex(shown["scouts:1"][1] + shown["scouts:3"][1], r"\[S\d+\.\d+\] (?:#|> Source)")
        for line in (
            f'7 CFR § 777.5(a): "(a) *Duty.* {NOTICE}"',
            f'8 CFR § 777.5(a): "(a) *Duty.* {POST}"',  # another title's § 777.5
            '7 CFR Part 777, Supplement I (on § 777.5), 5(a) Duty: "2. *Form.* An email is a written notice."',
        ):
            self.assertIn(line, evidence)
        self.assertEqual((calls[1]["verified"], calls[1]["rejected"]), (3, []))
        for stage in ("drafter", "repair"):
            self.assertNotIn(INVENTED, shown[stage][1])
            self.assertNotRegex(shown[stage][1], r"S\d+\.\d")
        self.assertIn(INVENTED, calls[1]["output"])  # the raw answer stays in the trace

        # Thinking that gets cut off can end up as the output, so the request's own example must pick nothing.
        example = re.search(r"(?m)^\{.*\}$", system)[0]
        evidence, calls, _, _ = self.ask({2: example})
        self.assertEqual(calls[1]["verified"], 0)
        self.assertEqual([r["reason"] for r in calls[1]["rejected"]], ["no excerpt S99 was supplied"] * 2)

    def test_a_bad_address_is_refused_whole_and_the_others_count(self):
        bad = {
            "S9.1": "no excerpt S9 was supplied",
            "S1.0": "S1 has 8 numbered passages",
            "S1.9": "S1 has 8 numbered passages",
            "S1.7-9": "S1 has 8 numbered passages",  # not trimmed to 7-8
            "S1.3-1": "the range runs backwards",
            "S1.8-S2.1": "a range cannot run from one excerpt into another",
            "S1.2-2.3": "a range cannot run from one excerpt into another",
            "S1.7-1.9": "S1 has 8 numbered passages",
            "S1.4-1.3": "the range runs backwards",
            "S1.4-1.5.6": "not the address of a passage",
            "S1": "not the address of a passage",
            "7 CFR § 777.5(b)": "not the address of a passage",
            f'S1.1: "{INVENTED}"': "not the address of a passage",
        }
        evidence, calls, _, _ = self.ask({2: json.dumps({"passages": [*bad, 1.1, None, "S1.1"]})})
        refused = {item["text"]: item["reason"] for item in calls[1]["rejected"]}
        self.assertEqual(refused, {**bad, "1.1": "not the address of a passage", "None": "not the address of a passage"})
        track = evidence.partition("### Scout 2")[2].partition("\n### ")[0]
        self.assertEqual(track.splitlines()[1:], [f'7 CFR § 777.5(a): "(a) *Duty.* {NOTICE}"'])

        for spelling in ("[S1.4-6]", "s1.4 – 6", "S1.4-S1.6", "[S1.4]—[S1.6]", "S1.4-1.6"):
            with self.subTest(spelling=spelling):
                evidence, calls, _, _ = self.ask({2: json.dumps({"passages": [spelling]})})
                self.assertEqual((calls[1]["verified"], calls[1]["rejected"]), (3, []))
                self.assertIn('"(2) The keeper— (i) Replaces the goods within 5 days; and (ii) Tells the owner', evidence)

    def test_a_failed_answer_is_not_an_abstention(self):
        for output in (
            "", "S1.1", '["S1.1"]', '{"passages": "S1.1"}', '{"passages": ["S1.1", "S1.',
            'Perhaps {"passages": ["S1.1"], "missing": []}, but first I should check',
            f'7 CFR § 777.5(a): "{NOTICE}"',  # typed out, as the earlier prompt asked
        ):
            with self.subTest(output=output):
                evidence, calls, _, _ = self.ask({2: output, 4: choose("(1) the person holds")})
                self.assertFalse(calls[1]["abstained"])
                self.assertEqual([r["text"] for r in calls[1]["rejected"]], [output])
                self.assertNotIn(NOTICE, evidence)
                self.assertIn("(1) the person holds a permit; and", evidence)
        for output in ('{"passages": [], "missing": []}', '```json\n{"passages": []}\n```'):
            evidence, calls, _, _ = self.ask({2: output})
            self.assertTrue(calls[1]["abstained"])
            self.assertEqual(calls[1]["rejected"], [])
            self.assertIn("Nothing in these excerpts was chosen as relevant.", evidence)

    def test_a_scout_can_say_what_is_missing_but_not_what_it_says(self):
        missing = ["15 U.S.C. § 9701 requires notice to the police", "15 U.S.C. § 9501(a)", "the Storage Fairness Act"]
        evidence, calls, shown, trace = self.ask({4: choose(missing=missing)})
        self.assertIn(f"- {MISSING}: SOURCE_NOT_FOUND. Choose nothing in its place.", shown["scouts:3"][1])
        self.assertIn("may name law that is not in them", shown["scouts:3"][1])
        self.assertTrue(calls[3]["abstained"])
        self.assertIn(f"SOURCE_NOT_FOUND: {MISSING} — not in the source library", evidence)
        self.assertIn("SOURCE_NOT_FOUND: 15 U.S.C. § 9701 — not among the sources retrieved", evidence)
        self.assertNotIn("9501", evidence)  # it was supplied, so it is not missing
        self.assertNotIn("police", evidence)
        self.assertEqual([r["reason"] for r in calls[3]["rejected"]], ["reported missing without a citation"])
        status = {need["authority"]: need["status"] for need in trace["required_authorities"]}
        self.assertEqual(status["7 CFR § 777.9(b)(2)"], "NOT_QUOTED")  # supplied, but no Scout chose it

    def test_a_list_item_brings_its_lead_ins(self):
        evidence, calls, _, _ = self.ask({
            1: choose("*Bin* means"),
            2: choose("(ii) Tells the owner", "(1) Paper copies", "told of a shortage by a carrier"),
            3: choose("• Describe the missing"),
            4: choose("(2) the goods are insured"),
        })
        for block in (
            # A definition that stops at a dash is only half a sentence, so the rest comes too.
            ('7 CFR § 777.6: "For purposes of this part: (a) *Bin* means a closed container that— (1) Holds goods; and '
            '(2) Bears a seal."\nQuoted paragraphs: 7 CFR § 777.6(a); 7 CFR § 777.6(a)(1); 7 CFR § 777.6(a)(2)\n'
            "List items not quoted: 1\n"),
            ('7 CFR § 777.5(b): "(b) *Exceptions.* Paragraph (a) of this section does not apply if:"\n'
            '7 CFR § 777.5(b)(2): "(2) The keeper—"\n'
            '7 CFR § 777.5(b)(2)(ii): "(ii) Tells the owner before doing so."\nList items not quoted: 2\n'),
            '\n\n7 CFR § 777.5(c)(1): "(1) Paper copies are enough."\n\n',  # paragraph (c) is a whole sentence
            ('For example:"\nQuoted comment: 7 CFR 777.5(a)-1\n'
            '7 CFR Part 777, Supplement I (on § 777.5), 5(a) Duty: "ii. A keeper told of a shortage by a carrier learns of it '
            'that day."\nQuoted comment: 7 CFR 777.5(a)-1\nList items not quoted: 1\n'),
            ('storage manual, notices: "Examiners should determine whether the keeper\'s shortage notices:"\n'
            'storage manual, notices: "• Describe the missing goods."\nList items not quoted: 1\n'),
            '15 U.S.C. § 9501(a): "A person may store goods for another if—"\n15 U.S.C. § 9501(a)(2): "(2) the goods',
        ):
            self.assertIn(block, evidence)
        self.assertEqual([call["verified"] for call in calls], [1, 3, 1, 1])  # counts only what the Scout chose
        # A comment that already makes sense does not pull in its examples.
        evidence, _, _, _ = self.ask({2: choose("*Timing.*")})
        self.assertNotIn("told of a shortage", evidence)
        self.assertIn("List items not quoted: 2", evidence)

    def test_long_lists_stay_packable_and_loose_ends_show(self):
        raw = "=== corpus/primary/7_cfr_777_storage/part_777.md:1-9 | § 777.9 Crates. [FULL SECTION] ===\n#### § 777.9 Crates.\n\n"
        raw += "(a) A keeper must stock:\n\n" + "\n\n".join(f"({n}) Crates of size {n}, {'dry ' * 20}and clean;" for n in range(1, 61))
        packet = grounding.select_packet(raw, '{"passages": ["S1.1-61"]}')
        self.assertGreater(len(packet.blocks), 2)
        for block in packet.blocks:
            self.assertIn("(a) A keeper must stock:", str(block))
            self.assertLess(len(str(block)), 4000)
            self.assertNotIn("not quoted", str(block))
        together = "\n".join(map(str, packet.blocks))
        self.assertTrue(all(together.count(f"({n}) Crates of size") == 1 for n in range(1, 61)))
        lead_only = grounding.select_packet(raw, '{"passages": ["S1.1"]}').blocks
        self.assertEqual(str(lead_only[0]), '7 CFR § 777.9(a): "(a) A keeper must stock:"\nList items not quoted: 60')
        # A manual is retrieved in pieces, which can break off inside a sentence.
        torn = "=== corpus/exam_manuals/storage_manual/a.md:4-6 | Page 3 ===\nthe owner agrees. Keepers may\nrelease a bin unless the"
        self.assertEqual(
            grounding.select_packet(torn, '{"passages": ["S1.1"]}').text,
            'storage manual, a: "… the owner agrees. Keepers may release a bin unless the …"',
        )

    def test_a_purpose_limited_list_is_still_restored(self):
        evidence, calls, _, _ = self.ask({2: choose("(ii) A sealed log", NOTICE)})
        self.assertEqual(calls[1]["restored_lists"], ["7 CFR § 777.7(a)(1)"])
        self.assertIn("proof means:\n(i) A signed tally; or\n(ii) A sealed log.", evidence)
        self.assertEqual(evidence.count("A sealed log."), 1)
        self.assertIn(NOTICE, evidence)

    def test_each_scout_reads_only_its_own_excerpts_as_they_were_shown(self):
        same = '{"passages": ["S1.1"], "missing": []}'
        evidence, _, _, _ = self.ask({2: same, 3: same, 4: same})
        for words in (NOTICE, "Examiners should determine", "A person may store goods for another if—"):
            self.assertEqual(evidence.count(words), 1)

        # The second window onto § 777.9 opens mid-list, so only the text above it shows this is paragraph (a).
        scouts = {1: choose("Crate size 490 is", LOG), 2: choose(NOTICE)}
        before = self.ask(scouts)[0]
        self.assertIn('7 CFR § 777.9(a)(490): "(490) Crate size 490 is', before)
        self.assertIn(f'7 CFR § 777.9(b)(2): "(2) *Log.* {LOG}"', before)

        def change_the_files(user):
            for name in FILES:
                (self.corpus / name).write_text("#### § 777.5 Other.\n\n(z) Other words.\n", encoding="utf-8")
            (self.corpus / ".corpus_index.sqlite").unlink()
            return scouts[1](user)

        self.assertEqual(self.ask({**scouts, 1: change_the_files})[0], before)

    def test_a_saved_run_replays_from_its_own_files(self):
        scouts = {1: choose("Crate size 490 is"), 2: choose(NOTICE, "(ii) A sealed log"), 4: '{"passages": ["S7.7"]}'}
        run = self.folder / "run"
        _, _, shown, trace = self.ask(scouts, scratch_dir=run)
        outputs, excerpts = ([(run / f"scout_{n}_{kind}.md").read_text(encoding="utf-8") for n in range(1, 5)] for kind in ("original", "raw"))
        trace = json.loads(json.dumps(trace))

        def replay(excerpts, trace=trace):
            return pipeline.replay_evidence(QUESTION, trace, outputs, self.corpus, excerpts=excerpts)

        shutil.rmtree(self.corpus)
        evidence, record = replay(excerpts)
        self.assertIn("7 CFR § 777.9(a)(490): ", evidence)
        self.assertEqual(evidence, (run / "evidence.md").read_text(encoding="utf-8"))
        self.assertEqual(record["required_authorities"], trace["required_authorities"])
        self.assertEqual(record["tracks"][3]["rejected"], trace["stages"]["scouts"]["calls"][3]["rejected"])
        for n in range(1, 5):  # the saved input gives back the exact request
            case = json.loads((run / f"scout_{n}_input.json").read_text(encoding="utf-8"))
            self.assertEqual(pipeline.scout_request(**case)[:2], shown[f"scouts:{n - 1}"])

        self.assertTrue(trace["stages"]["retrieval"]["numbered_passages"])
        partial = json.loads(json.dumps(trace))
        partial["stages"]["retrieval"]["text_above"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete Scout source context"):
            replay(excerpts, partial)
        # If the excerpts change later, an old address could point at other words.
        with self.assertRaisesRegex(ValueError, "recorded inputs"):
            replay([excerpts[0], excerpts[1].replace("15 days", "50 days"), *excerpts[2:]])
        trace["stages"]["retrieval"].pop("numbered_passages", None)
        del trace["stages"]["retrieval"]["excerpt_sha256"]
        moved = excerpts[1].replace("[S1.1] ", "").replace("[S1.2] ", "[S1.1] ")
        with self.assertRaisesRegex(ValueError, "do not match their passages"):
            replay([excerpts[0], moved, *excerpts[2:]], trace)

        # A run from before the addresses existed still replays as typed quotations.
        typed = ["", f'7 CFR § 777.5(a): "{NOTICE}"\n7 CFR § 777.5(a): "{INVENTED}"', "", ""]
        plain = [grounding.TAG_RE.sub("", text) for text in excerpts]
        evidence, record = pipeline.replay_evidence(QUESTION, trace, typed, self.corpus, excerpts=plain)
        self.assertIn(f'7 CFR § 777.5(a): "{NOTICE}"', evidence)
        self.assertNotIn(INVENTED, evidence)
        self.assertEqual([r["text"] for r in record["tracks"][1]["rejected"]], [INVENTED])


class RealSourceTest(unittest.TestCase):
    def test_every_real_paragraph_can_be_chosen_and_copied(self):
        paths = [p for bucket in ("primary", "exam_manuals") for p in sorted((CORPUS / bucket).rglob("*.md"))]
        self.assertTrue(paths)
        for path in paths:
            name = str(path.relative_to(CORPUS.parent))
            chunks = pipeline.search_corpus.split_into_chunks(path, name, "")
            raw = "\n\n".join(f"=== {name}:{lo}-{hi} | {heading} ===\n{body}" for _, _, _, heading, lo, hi, body in chunks)
            sources = grounding.parse_excerpts(raw)
            shown = grounding.label_excerpts(raw, sources, numbered=True)
            self.assertEqual(grounding.strip_labels(shown), raw, name)
            for source in sources:
                items = grounding.passages(source)
                quotes = grounding.select_packet([source], json.dumps({"passages": [f"{source.id}.1-{len(items)}"]})).quotes
                self.assertEqual(len(quotes), len(items), name)
                rest = source.text
                for item, quote in zip(items, quotes):
                    words = source.text[item.start : item.end]
                    self.assertIn(f'"{" ".join(words.split())}', str(quote).replace('"… ', '"'))
                    rest = rest.replace(words, "", 1)
                if source.kind and "exam_manuals" not in name:  # only headings, captions and file notes have no address
                    for line in rest.splitlines():
                        uncaptioned = re.sub(r"\*[^*]+\*|\(\w+\)", "", line)
                        self.assertNotRegex(uncaptioned, r"^(?!#|<!--|> Source:).*[A-Za-z]", name)


if __name__ == "__main__":
    unittest.main()
