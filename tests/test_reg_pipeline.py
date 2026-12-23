"""Offline retrieval checks against the local RegTest corpus, with no model calls."""

import json
import re
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts import reg_pipeline as pipeline

CORPUS = pipeline.ROOT / "corpus"
REG_F = "12_cfr_1006_reg_f_fdcpa"
REG_CC = "12_cfr_229_reg_cc_funds_avail"
FDIC = "12_cfr_328_fdic_signage_advertising"
ESIGN = "15_usc_esign"


class SectionRetrievalTest(unittest.TestCase):
    def test_toc_and_expansions_match_original_markdown(self):
        """Use source files, independent of the SQLite chunks and their line ranges."""
        docs = [d for d in (CORPUS / "primary").glob("*_cfr_*") if d.is_dir()]
        self.assertTrue(docs)
        for doc in docs:
            toc = pipeline.section_toc(CORPUS, [doc.name])
            expected = {}
            for path in doc.glob("*.md"):
                if re.search("appendix|supplement", path.name, re.IGNORECASE):
                    continue
                lines = path.read_text().splitlines()
                starts = [
                    i for i, line in enumerate(lines) if re.match(r"^#+\s+§", line)
                ]
                for start, end in zip(starts, starts[1:] + [len(lines)]):
                    if "[reserved]" in lines[start].lower():
                        continue
                    number = lines[start].split("§", 1)[1].split()[0]
                    key = doc.name.split("_")[0] + ":" + number
                    self.assertNotIn(key, expected)
                    expected[key] = (path, start, end, lines[start:end])
            self.assertEqual(set(toc), set(expected), doc.name)
            for key, (path, start, end, lines) in expected.items():
                with self.subTest(section=key):
                    text, (source, _, lo, hi) = pipeline.expand_chunk_text(
                        CORPUS, toc[key], True
                    )
                    self.assertEqual(pipeline.ROOT / source, path)
                    self.assertEqual(lo, start + 1)
                    self.assertLessEqual(hi, end)
                    label, _, body = text.partition("\n")
                    self.assertLessEqual(len(body), 22000)
                    if "[SECTION WINDOW]" in label:
                        self.assertGreater(len("\n".join(lines)), 22000)
                        lines = lines[: hi - start]
                    else:
                        self.assertIn("[FULL SECTION]", label)
                    self.assertEqual(
                        [line for line in body.splitlines() if line.strip()],
                        [line for line in lines if line.strip()],
                    )

    def test_unrelated_parts_with_the_same_number(self):
        """Neither the title nor exceptions can be inferred from a familiar slug."""
        with TemporaryDirectory() as tmp:
            corpus = Path(tmp)
            docs = ["7_cfr_888_inventory", "8_cfr_888_permits"]
            index = "## Primary Regulations\n" + "".join(f"- `{d}`\n" for d in docs)
            plan = {"primary_docs": docs, "tracks": [{"queries": []}] * 4}
            tracks, slugs, _ = pipeline._parse_plan_json(
                json.dumps(plan), "test", index
            )
            rows = [
                (
                    "primary",
                    docs[0],
                    "inventory.md",
                    "§ 888.10b-2 Scope",
                    "Applies to bins.",
                ),
                ("primary", docs[0], "inventory.md", "Figure 1", "Except sealed bins."),
                (
                    "primary",
                    docs[0],
                    "inventory.md",
                    "§ 888.11 [Reserved]",
                    "Reserved.",
                ),
                (
                    "primary",
                    docs[1],
                    "permit.md",
                    "§ 888.10b-2 Delivery",
                    "Deliver permits by post.",
                ),
                (
                    "primary",
                    docs[1],
                    "Appendix_E.md",
                    "§ 888.12 Examples",
                    "Example only.",
                ),
                (
                    "primary",
                    docs[0],
                    "Supplement.md",
                    "§ 888.13 Comments",
                    "Comment only.",
                ),
                (
                    "exam_manuals",
                    docs[1],
                    "manual.md",
                    "§ 888.14 Advice",
                    "Manual only.",
                ),
            ]
            with sqlite3.connect(corpus / ".corpus_index.sqlite") as db:
                db.execute(
                    "CREATE TABLE chunks (id INTEGER PRIMARY KEY, bucket, doc, path, heading, body, start_line, end_line)"
                )
                db.executemany(
                    "INSERT INTO chunks VALUES (NULL, ?, ?, ?, ?, ?, 1, 1)", rows
                )
            db.close()
            toc = pipeline.section_toc(corpus, slugs)
            self.assertEqual(list(toc), ["7:888.10b-2", "8:888.10b-2"])
            pool = Mock()
            pool.chat.return_value = (
                '{"track_1":["7:888.10b-2"],"track_2":["8:888.10b-2"]}',
                {},
            )
            hits, _ = pipeline.select_sections(pool, "test", toc, 8192)
            raw, _ = pipeline.retrieve_tracks(corpus, tracks, hits)
            self.assertIn("Applies to bins.\n\nExcept sealed bins.", raw[0])
            self.assertNotIn("Reserved", raw[0])
            self.assertNotIn("permits", raw[0])
            self.assertIn("Deliver permits by post.", raw[1])
            self.assertEqual(raw[2:], ["", ""])

    def test_scope_hierarchy_and_definition_continuation(self):
        with TemporaryDirectory() as tmp:
            corpus = Path(tmp)
            doc = "7_cfr_888_inventory"
            index = f"## Primary Regulations\n- `{doc}`\n"
            rows = [
                (doc, "items.md", "Subpart A—Stores", "Subpart A—Stores"),
                (doc, "items.md", "§ 888.1 Definitions.", "A container means a crate."),
                (doc, "items.md", "§ 888.1 Definitions.", "x" * 21980),
                (doc, "items.md", "Subpart B—Transport", "Subpart B—Transport"),
                (doc, "items.md", "§ 888.2 Handling.", "For this subpart only, a sack is a crate."),
                (doc, "supplement.md", "Bulk parcel transport", "A sack may be carried."),
                ("7_cfr_444_other", "supplement2.md", "Bulk parcel transport", "Unrelated example."),
            ]
            with sqlite3.connect(corpus / ".corpus_index.sqlite") as db:
                db.execute("CREATE TABLE chunks (id INTEGER PRIMARY KEY, bucket, doc, path, heading, body, start_line, end_line)")
                db.executemany("INSERT INTO chunks VALUES (NULL, 'primary', ?, ?, ?, ?, ?, ?)",
                               [(*row, i, i) for i, row in enumerate(rows, start=1)])
            db.close()
            toc = pipeline.section_toc(corpus, [doc])
            hits = [{**hit, "section": key, "track": i}
                    for i, (key, hit) in enumerate(toc.items(), start=1)]
            matches = pipeline.matching_interpretations(corpus, (doc,), "What is bulk parcel transport?")
            self.assertEqual([r["id"] for r in matches], [6])
            self.assertFalse(pipeline.matching_interpretations(corpus, (doc,), "What is parcel transport?"))
            raw, spans = pipeline.retrieve_tracks(corpus, [{"queries": []}] * 4, hits, interpretations=matches)
            self.assertEqual(spans[0]["continuation"], {"start_line": 3, "end_line": 3})
            self.assertIn("x" * 21980, raw[0])
            self.assertIn("A sack may be carried.", raw[0])
            self.assertNotIn("For this subpart only", raw[0])
            self.assertNotIn("Unrelated example", raw[0])
            self.assertNotIn("Subpart A", raw[1])
            headings = pipeline.citation_headings(spans)
            self.assertIn("7 CFR Subpart A—Stores | § 888.1", headings)
            self.assertIn("7 CFR Subpart B—Transport | § 888.2", headings)
            self.assertNotIn("a sack is a crate", headings)
            self.assertEqual(pipeline.catalog_previews(corpus, index), "")

    def test_complete_purpose_limited_lists_only_from_unambiguous_sources(self):
        span = {"section": "7:888.10", "path": "inventory.md", "start_line": 7, "end_line": 24,
                "heading": "§ 888.10 Inventory", "window": False}
        raw = """=== inventory.md:7-24 | § 888.10 Inventory [FULL SECTION] ===
(a) Forms
(3) For purposes of paragraph (a)(1), acceptable evidence consists of:
(i) A letter; or
(ii) A seal.
(4) A different rule.
(b) Another rule.
(3) For purposes of paragraph (b)(1), use:
(i) A tag.
"""
        quote = "7 CFR § 888.10(a)(3)(i): A letter."
        actual, restored = pipeline.complete_qualified_lists(raw, [span], quote)
        self.assertEqual(restored, ["7 CFR § 888.10(a)(3)"])
        self.assertIn("For purposes of paragraph (a)(1)", actual)
        self.assertIn("(ii) A seal.", actual)
        self.assertNotIn("(4) A different rule", actual)
        self.assertNotIn("A tag.", actual)
        self.assertEqual(pipeline.complete_qualified_lists(raw, [span], actual), (actual, []))
        for source, spans, cite in [
            (raw, [dict(span, window=True)], quote),
            (raw, [dict(span, path="different.md")], quote),
            (raw, [span], quote.replace("7 CFR", "8 CFR")),
            (raw, [span], quote.replace("(a)", "(i)")),
            (raw, [span, dict(span, section="8:888.10")], quote[6:]),
            (raw + raw, [span], quote),
            (raw.replace("For purposes of", "See"), [span], quote),
        ]:
            self.assertEqual(pipeline.complete_qualified_lists(source, spans, cite), (cite, []))

    def test_packing_preserves_source_blocks_and_late_sections(self):
        headings = "7 CFR Subpart A—Containers"
        late = "§ 888.12 For purposes of this subpart, all sealed bins are exempt."
        filler = [f"§ 888.11({n}) " + "storage " * 12 + "rule." for n in range(20)]
        bodies = [*filler, late]
        packets = ["Rules\n" + "\n\n".join(bodies), "Transport\nCarriers.", "Manual\nModule.", "Other\nRule."]
        spans = [{"track": 1, "section": f"7:888.{n}"} for n in (11, 12)]
        packed = pipeline.pack_evidence("Exempt bins?", headings, packets, spans, 750)
        self.assertEqual(packed, pipeline.pack_evidence("Exempt bins?", headings, packets, spans, 750))
        self.assertLessEqual(len("\n\n".join([headings, *packed])), 750)
        self.assertIn(late, packed[0])
        self.assertIn(filler[0], packed[0])
        self.assertEqual(packed[1:], packets[1:])
        kept = packed[0].partition("\n")[2].split("\n\n")
        self.assertEqual(kept, [item for item in bodies if item in kept])
        self.assertEqual(pipeline.pack_evidence("Anything", headings, packets, spans, 10000), packets)

    def test_packing_prioritizes_the_actual_test_over_repeated_topic_words(self):
        conditions = [
            "§ 888.12(b) A cycle means the period between inspections.",
            "§ 888.12(c) A handler is presumed compliant for no more than two deliveries within a cycle.",
            "§ 888.12(d) Report: (i) quantity, (ii) date, (iii) consignee.",
        ]
        filler = [f"§ 888.12(f) Example {n}: freight crates at storage depots." for n in range(20)]
        packets = ["Freight\n" + "\n\n".join([*filler, *conditions]),
                   "Other\nCheck manifests.", "Manual\nReport.", "Cross\nShipping."]
        packed = pipeline.pack_evidence(
            "Freight crates at storage depots", "Subpart G", packets,
            [{"track": 1, "section": "7:888.12"}], 560,
        )
        self.assertLess(len(packed[0]), len(packets[0]))
        for clause in conditions:
            self.assertIn(clause, packed[0])

    def test_catalog_and_toc(self):
        plan = {
            "primary_docs": [
                "1006",
                "cfpb_supervision_exam_manual",
                REG_F,
                REG_F,
                REG_CC,
                FDIC,
                ESIGN,
                "47_cfr_64_1200",
            ],
            "tracks": [{"queries": []}] * 4,
        }
        _, docs, fallback = pipeline._parse_plan_json(
            json.dumps(plan), "test", (CORPUS / "INDEX.md").read_text()
        )
        self.assertFalse(fallback)
        self.assertEqual(docs, [REG_F, REG_CC, FDIC, ESIGN])
        toc = pipeline.section_toc(CORPUS, docs)
        self.assertEqual(toc["12:1006.100"]["heading"], "§ 1006.100 Record retention.")
        self.assertIn("12:229.17", toc)
        for hit in toc.values():
            self.assertIn(hit["doc"], (REG_F, REG_CC, FDIC))
            self.assertNotRegex(hit["path"].lower(), "appendix|supplement")

    def test_rejects_unlisted_ids_and_truncated_output(self):
        toc = pipeline.section_toc(CORPUS, [REG_F])
        pool = Mock()
        selected, _ = pipeline.select_sections(pool, "test", {}, 8192)
        pool.chat.assert_not_called()
        self.assertFalse(selected)
        for text, reason in [
            ("not JSON", "stop"),
            (json.dumps({"track_1": list(toc)[:8]}), "length"),
            (
                json.dumps(
                    {
                        "track_1": list(toc)[:7],
                        "track_2": [
                            "12:1006.2",
                            "12:1006.100 | § 1006.2 Definitions.",
                            "31:1006.100",
                        ],
                    }
                ),
                "stop",
            ),
        ]:
            pool.chat.return_value = (text, {"finish_reason": reason})
            selected, meta = pipeline.select_sections(pool, "test", toc, 8192)
            self.assertFalse(selected)
            self.assertTrue(meta["fallback"])

    def test_nested_heading_stops_before_next_rule(self):
        hit = pipeline.section_toc(CORPUS, [FDIC])["12:328.5"]
        text, _ = pipeline.expand_chunk_text(CORPUS, hit, full_section=True)
        self.assertIn("Figure 1 to Paragraph (b)", text)
        self.assertIn("Display of FDIC official digital sign.", text)
        self.assertNotIn("§ 328.6 Official advertising", text)

    @patch.object(pipeline.legal_lint, "append_lint_trace")
    @patch.object(pipeline.search_corpus, "default_embed_url", return_value=None)
    def test_exact_sections_reach_scouts_only(self, _embed, _log):
        tracks = [
            {"queries": [{"query": query, "bucket": bucket, "doc": doc}]}
            for query, bucket, doc in [
                ("new account savings deposit", "primary", REG_CC),
                ("telephone call frequency", "primary", REG_F),
                ("debt collection", "exam_manuals", "cfpb_supervision_exam_manual"),
                ("electronic consumer consent", "primary", ESIGN),
            ]
        ]
        plan = {"primary_docs": [REG_F, REG_CC], "tracks": tracks}
        keys = [
            "12:1006." + n for n in ("6", "14", "18", "22", "34", "38", "42", "100")
        ]
        selection = {
            "track_1": ["12:229.2", "12:1006.2 | § 1006.2 Definitions."],
            "track_2": keys + ["12:1006.2", "12:1006.999"],
        }
        messages, quotations = {}, {}
        pool = Mock()
        pool.pick.side_effect = lambda role, idx=None: f"{role}:{idx}"

        def chat(endpoint, system, user, **kwargs):
            key = 'selector' if system == pipeline.SECTION_SYSTEM else endpoint
            self.assertNotIn(key, messages)
            messages[key] = user
            if system == pipeline.PLANNER_SYSTEM:
                return json.dumps(plan), {}
            if system == pipeline.SECTION_SYSTEM:
                return json.dumps(selection), {"finish_reason": "stop"}
            if not endpoint.startswith("scouts:"):
                return "Memo", {}
            source, words = re.search(
                r"(?m)^=== (S\d+): .*\n(?:(?!===).*\n)*?([A-Z(].{40,})$", user
            ).groups()
            quotations[endpoint] = " ".join(words.split())
            return f'[{source}]: "{words}"\nScout quotation', {}

        pool.chat.side_effect = chat
        _, trace = pipeline.run_pipeline("Question", pool)
        self.assertEqual(trace["config"]["scout_max_words"], 1000)
        self.assertEqual(
            [item["section"] for item in trace["selected_sections"]],
            ["12:229.2", "12:1006.2", *keys],
        )
        coverage, rules, manuals, other = (messages[f"scouts:{i}"] for i in range(4))
        self.assertIn("§ 229.2 Definitions. [SECTION WINDOW]", coverage)
        self.assertIn("§ 1006.2 Definitions. [FULL SECTION]", coverage)
        self.assertIn("appendix_e", coverage)
        self.assertIn("*Electronic check* and *electronic returned check*", coverage)
        self.assertIn("automatic telephone dialing system", messages["planner:None"])
        self.assertNotIn("automatic telephone dialing system", messages["selector"])
        self.assertIn("12 CFR Subpart A—General | § 229.2", messages["drafter:None"])
        self.assertIn("12 CFR Subpart A—General | § 229.2", messages["repair:None"])
        self.assertNotIn("*Electronic check* and *electronic returned check*", messages["drafter:None"])
        self.assertGreater(len(rules), 36000)
        for key in keys:
            self.assertEqual(rules.count("| § " + key.split(":")[1] + " "), 1)
        self.assertIn("15 U.S.C. 7001(c)", rules)
        self.assertIn("three years after the date of the call.", rules)
        self.assertIn("supplement_i", rules)
        self.assertIn("cfpb_supervision_exam_manual", manuals)
        self.assertIn("15_usc_7001.md [FULL SECTION]", other)
        self.assertIn("recent_rulemakings_2024_2026.md", other)
        draft_prompt = messages["drafter:None"]
        self.assertEqual(len(quotations), 4)
        self.assertNotIn("Scout quotation", draft_prompt)
        for words in quotations.values():
            self.assertIn(words, draft_prompt)
        self.assertNotIn("primary_docs", draft_prompt)
        self.assertNotIn("12:1006", draft_prompt)
        self.assertNotIn("corpus/", draft_prompt)
        review = messages["repair:None"]
        self.assertIn("Question:\nQuestion", review)
        self.assertIn("Draft Memo to Audit & Fix:\nMemo", review)
        self.assertNotIn("Scout quotation", review)
        for words in quotations.values():
            self.assertIn(words, review)
