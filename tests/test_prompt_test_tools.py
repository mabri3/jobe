from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import prompt_test_tools as pt  # noqa: E402


def make_ctx(tmpdir):
    db_path = Path(tmpdir) / ".corpus_index.sqlite"
    db_path.touch()
    return {"corpus_dir": Path(tmpdir) / "corpus", "db_path": db_path}


class TestRegistry(unittest.TestCase):
    def test_schemas(self):
        self.assertEqual(
            set(pt.TOOL_REGISTRY),
            {
                "search_corpus",
                "list_part_sections",
                "expand_one_hop",
                "get_authority_outline",
                "load_authority_bundle",
                "get_appendix",
                "check_authority_status",
                "lint_text",
                "calculate_reg_timeline",
                "apply_memo_patches",
            },
        )
        search = pt.TOOL_REGISTRY["search_corpus"]
        self.assertEqual(search["input_schema"]["type"], "object")
        self.assertEqual(search["input_schema"]["required"], ["query"])
        self.assertEqual(search["input_schema"]["properties"]["top"]["maximum"], 20)
        self.assertEqual(
            pt.TOOL_REGISTRY["load_authority_bundle"]["input_schema"]["required"],
            ["authority_id"],
        )
        self.assertIn(
            "subsection",
            pt.TOOL_REGISTRY["load_authority_bundle"]["input_schema"]["properties"],
        )
        lint = pt.TOOL_REGISTRY["lint_text"]
        self.assertEqual(lint["input_schema"]["required"], ["text"])
        self.assertEqual(
            lint["input_schema"]["properties"]["target_label"]["default"], "prompt_test"
        )
        for entry in pt.TOOL_REGISTRY.values():
            self.assertTrue(callable(entry["executor"]))

    def test_get_tool_definitions_order_and_unknown_skip(self):
        defs = pt.get_tool_definitions(["lint_text", "nope", "search_corpus"])
        self.assertEqual([d["name"] for d in defs], ["lint_text", "search_corpus"])
        self.assertNotIn("executor", defs[0])
        self.assertEqual(pt.get_tool_definitions([]), [])


class TestSearchExecutor(unittest.TestCase):
    def test_success(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_ctx(td)
            calls = {}

            def hybrid_search(
                conn,
                query,
                bucket=None,
                doc=None,
                top=6,
                embed_url=None,
                embed_model="nomic-embed-text",
                query_vector=None,
                no_expand=True,
            ):
                calls.update(
                    query=query,
                    bucket=bucket,
                    doc=doc,
                    top=top,
                    embed_url=embed_url,
                    embed_model=embed_model,
                    no_expand=no_expand,
                )
                return {
                    "mode": "bm25",
                    "expansions": [],
                    "hits": [{"id": 1, "snippet": "x"}],
                }

            stub = types.SimpleNamespace(hybrid_search=hybrid_search)
            with mock.patch.dict(sys.modules, {"search_corpus": stub}):
                out = pt.execute_tool(
                    "search_corpus", {"query": "Reg E", "top": 3}, ctx
                )
            self.assertEqual(out["status"], "ok")
            self.assertFalse(out["truncated"])
            self.assertIsInstance(out["elapsed_ms"], float)
            self.assertEqual(
                json.loads(out["payload"]),
                {"mode": "bm25", "hits": [{"id": 1, "snippet": "x"}]},
            )
            self.assertEqual(calls["query"], "Reg E")
            self.assertEqual(calls["top"], 3)
            self.assertIsNone(calls["embed_url"])
            self.assertTrue(calls["no_expand"])

    def test_missing_db(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = {"corpus_dir": Path(td), "db_path": Path(td) / "missing.sqlite"}
            stub = types.SimpleNamespace(
                hybrid_search=lambda *a, **k: (_ for _ in ()).throw(
                    AssertionError("must not call")
                )
            )
            with mock.patch.dict(sys.modules, {"search_corpus": stub}):
                out = pt.execute_tool("search_corpus", {"query": "x"}, ctx)
            self.assertEqual(out["status"], "ok")
            self.assertIn("corpus index not built", json.loads(out["payload"])["error"])

    def test_exception_becomes_error_payload(self):
        with tempfile.TemporaryDirectory() as td:

            def boom(*a, **k):
                raise ValueError("db exploded")

            stub = types.SimpleNamespace(hybrid_search=boom)
            with mock.patch.dict(sys.modules, {"search_corpus": stub}):
                out = pt.execute_tool("search_corpus", {"query": "x"}, make_ctx(td))
            self.assertEqual(out["status"], "error")
            self.assertEqual(
                json.loads(out["payload"]), {"error": "ValueError: db exploded"}
            )

    def test_truncation_only_above_64k(self):
        with tempfile.TemporaryDirectory() as td:

            def hybrid_search(*a, **k):
                return {"mode": "bm25", "hits": [{"id": 1, "snippet": "y" * 70000}]}

            stub = types.SimpleNamespace(hybrid_search=hybrid_search)
            with mock.patch.dict(sys.modules, {"search_corpus": stub}):
                out = pt.execute_tool("search_corpus", {"query": "x"}, make_ctx(td))
            self.assertTrue(out["truncated"])
            self.assertTrue(out["payload"].endswith("\n…[truncated]"))
            self.assertEqual(
                len(out["payload"]) - len("\n…[truncated]"), pt._MAX_PAYLOAD_CHARS
            )

    def test_unknown_tool_never_raises(self):
        with tempfile.TemporaryDirectory() as td:
            out = pt.execute_tool("not_a_tool", {}, make_ctx(td))
            self.assertEqual(out["status"], "error")
            self.assertIn("KeyError", json.loads(out["payload"])["error"])


class TestAuthorityExecutor(unittest.TestCase):
    def test_normal_bundle_not_truncated(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = {
                "primary": {"authority_id": "12cfr:1005.6", "body": "P" * 12000},
                "interpretations": [{"body": "I" * 8000}, {"body": "short"}],
                "has_commentary": True,
            }
            stub = types.SimpleNamespace(load_authority_bundle=lambda conn, aid: bundle)
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle",
                    {"authority_id": "12cfr:1005.6"},
                    make_ctx(td),
                )
            self.assertEqual(out["status"], "ok")
            self.assertFalse(out["truncated"])
            parsed = json.loads(out["payload"])
            self.assertEqual(len(parsed["primary"]["body"]), 12000)
            self.assertEqual(len(parsed["interpretations"][0]["body"]), 8000)
            self.assertEqual(parsed["interpretations"][1]["body"], "short")

    def test_oversized_bundle_adds_size_notice_and_does_not_mutate(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = {
                "primary": {"authority_id": "12cfr:1005.18", "body": "P" * 60000},
                "interpretations": [{"body": "I" * 30000}],
                "has_commentary": True,
            }
            stub = types.SimpleNamespace(load_authority_bundle=lambda conn, aid: bundle)
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle",
                    {"authority_id": "12cfr:1005.18"},
                    make_ctx(td),
                )
            self.assertEqual(out["status"], "ok")
            # Original stub fixture must not be mutated.
            self.assertEqual(len(bundle["primary"]["body"]), 60000)
            self.assertIn("size_notice", out["payload"])

    def test_subsection_slicing_and_commentary_filter(self):
        with tempfile.TemporaryDirectory() as td:
            body_b = "(b) Pre-acquisition.\n(1) Timing.\nGeneral timing.\n(2) Short form.\nMonthly fee details.\n(3) Variable fees.\nHighest amount."
            interp = (
                "#### 18(b)(1) Timing\nTiming note.\n\n"
                "#### 18(b)(2) Short Form\nShort form note.\n\n"
                "#### 18(b)(3) Variable\nVariable note."
            )
            bundle = {
                "primary": {"authority_id": "12cfr:1005.18(b)", "body": body_b},
                "interpretations": [{"body": interp}],
            }
            stub = types.SimpleNamespace(load_authority_bundle=lambda conn, aid: bundle)
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle",
                    {"authority_id": "12cfr:1005.18", "subsection": "(b)(2)"},
                    make_ctx(td),
                )
            parsed = json.loads(out["payload"])
            self.assertIn("Monthly fee details", parsed["primary"]["body"])
            self.assertNotIn("Highest amount", parsed["primary"]["body"])
            self.assertEqual(len(parsed["interpretations"]), 1)
            self.assertIn("Short form note", parsed["interpretations"][0]["body"])
            self.assertNotIn("Variable note", parsed["interpretations"][0]["body"])

    def test_none_is_error_payload_but_ok_status(self):
        with tempfile.TemporaryDirectory() as td:
            stub = types.SimpleNamespace(load_authority_bundle=lambda conn, aid: None)
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle", {"authority_id": "missing"}, make_ctx(td)
                )
            self.assertEqual(out["status"], "ok")
            self.assertEqual(
                json.loads(out["payload"]), {"error": "authority_id not found: missing"}
            )

    def test_missing_db(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = {"corpus_dir": Path(td), "db_path": Path(td) / "nope.sqlite"}
            stub = types.SimpleNamespace(
                load_authority_bundle=lambda *a, **k: (_ for _ in ()).throw(
                    AssertionError("must not call")
                )
            )
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle", {"authority_id": "x"}, ctx
                )
            self.assertEqual(
                json.loads(out["payload"])["error"],
                "corpus index not built: corpus/.corpus_index.sqlite missing",
            )


class TestNewOpenCodeTools(unittest.TestCase):
    def test_get_appendix_and_check_status(self):
        with tempfile.TemporaryDirectory() as td:
            corpus = Path(td) / "corpus"
            app_dir = corpus / "primary" / "12_cfr_1005_reg_e_efta"
            app_dir.mkdir(parents=True)
            (app_dir / "03_appendix_a_to_part_1005.md").write_text(
                "A-3—Model Forms\nA-3 text.\n\nA-7—Model Clauses\nA-7(b) error resolution text.\n\nA-8—Other\nOther.",
                encoding="utf-8",
            )
            (corpus / "authority_status.json").write_text(
                json.dumps([{"authority_id": "12cfr:1026.52", "status": "VACATED"}]),
                encoding="utf-8",
            )
            ctx = {"corpus_dir": corpus, "db_path": Path(td) / "db.sqlite"}

            app_out = pt.execute_tool("get_appendix", {"part": "1005", "form": "A-7"}, ctx)
            app_parsed = json.loads(app_out["payload"])
            self.assertIn("A-7(b) error resolution text", app_parsed["body"])
            self.assertNotIn("A-8—Other", app_parsed["body"])

            st_hit = pt.execute_tool(
                "check_authority_status", {"authority_ids": ["12cfr:1026.52(b)"]}, ctx
            )
            st_parsed = json.loads(st_hit["payload"])
            self.assertFalse(st_parsed["all_clear"])
            self.assertEqual(len(st_parsed["matches"]), 1)

            st_clear = pt.execute_tool(
                "check_authority_status", {"authority_ids": ["12cfr:1005.18"]}, ctx
            )
            self.assertTrue(json.loads(st_clear["payload"])["all_clear"])

    def test_calculate_reg_timeline_tool_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_ctx(td)
            out = pt.execute_tool(
                "calculate_reg_timeline",
                {
                    "operation": "reg_e_liability",
                    "discovery_date": "2026-05-12",
                    "notice_date": "2026-05-16",
                    "transfers": [{"date": "2026-05-11", "amount": 800}],
                },
                ctx,
            )
            self.assertEqual(out["status"], "ok")
            parsed = json.loads(out["payload"])
            self.assertEqual(parsed["max_liability"], 50.0)
            self.assertEqual(parsed["post_2bd_total"], 0.0)

    def test_apply_memo_patches_tool_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_ctx(td)
            out = pt.execute_tool(
                "apply_memo_patches",
                {
                    "draft_text": "## 1. Summary\nOriginal claim.\n",
                    "patches": [
                        {
                            "id": "P1",
                            "find": "Original claim.",
                            "replace": "Conditional claim.",
                        }
                    ],
                },
                ctx,
            )
            self.assertEqual(out["status"], "ok")
            parsed = json.loads(out["payload"])
            self.assertEqual(parsed["summary"]["fixed"], 1)
            self.assertIn("Conditional claim.", parsed["patched_text"])


class TestLintExecutor(unittest.TestCase):
    def test_success_and_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            seen = {}

            def lint_text(text, target_label, corpus_dir, mode):
                seen.update(
                    text=text,
                    target_label=target_label,
                    corpus_dir=corpus_dir,
                    mode=mode,
                )
                return {"status": "PASS"}

            stub = types.SimpleNamespace(lint_text=lint_text)
            with mock.patch.dict(sys.modules, {"legal_lint": stub}):
                out = pt.execute_tool(
                    "lint_text",
                    {"text": "hello"},
                    {"corpus_dir": Path(td), "db_path": Path(td) / "x"},
                )
            self.assertEqual(json.loads(out["payload"]), {"status": "PASS"})
            self.assertEqual(seen["target_label"], "prompt_test")
            self.assertEqual(seen["mode"], "default")
            self.assertEqual(seen["corpus_dir"], Path(td))


class TestCitationResolutionRegression(unittest.TestCase):
    def _make_resolved_ctx(self, td):
        db_path = Path(td) / ".corpus_index.sqlite"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE authorities (authority_id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO authorities VALUES ('12cfr:1016.5')")
        conn.execute("INSERT INTO authorities VALUES ('12cfr:1016.5(e)')")
        conn.execute("INSERT INTO authorities VALUES ('15usc:1681m')")
        conn.execute(
            "CREATE TABLE chunks (id INTEGER PRIMARY KEY, doc TEXT, heading TEXT)"
        )
        conn.execute(
            "INSERT INTO chunks VALUES (1314, '12_cfr_1016_reg_p', '§ 1016.5 Annual privacy notice to customers required.')"
        )
        conn.commit()
        conn.close()
        return {"corpus_dir": Path(td) / "corpus", "db_path": db_path}

    def _make_authority_stub(self):
        def resolve_authority(conn, sec, title=None, source_type=None):
            if source_type == "regulation" and sec == "1016.5":
                return [{"authority_id": "12cfr:1016.5"}]
            if source_type == "statute" and sec == "1681m":
                return [{"authority_id": "15usc:1681m"}]
            return []

        return types.SimpleNamespace(
            resolve_authority=resolve_authority,
            load_authority_bundle=lambda conn, aid: {
                "primary": {"authority_id": aid, "body": f"Body for {aid}"},
                "interpretations": [],
            },
        )

    def test_resolve_authority_id_human_forms_and_chunk_id(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_resolved_ctx(td)
            stub = self._make_authority_stub()
            cases = [
                ("12cfr:1016.5", ("12cfr:1016.5", "")),
                ("12cfr:1016.5(e)", ("12cfr:1016.5", "(e)")),
                ("12 CFR 1016.5", ("12cfr:1016.5", "")),
                ("12 CFR § 1016.5(e)", ("12cfr:1016.5", "(e)")),
                ("12_cfr_1016.5", ("12cfr:1016.5", "")),
                ("1016.5", ("12cfr:1016.5", "")),
                ("§ 1016.5(e)(2)", ("12cfr:1016.5", "(e)(2)")),
                ("1314", ("12cfr:1016.5", "")),
                ("15 U.S.C. § 1681m", ("15usc:1681m", "")),
            ]
            conn = sqlite3.connect(ctx["db_path"])
            try:
                with mock.patch.dict(sys.modules, {"authority_index": stub}):
                    for raw_id, expected in cases:
                        with self.subTest(raw_id=raw_id):
                            self.assertEqual(
                                pt._resolve_authority_id(conn, raw_id), expected
                            )
            finally:
                conn.close()

    def test_search_corpus_enriches_canonical_authority_id(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_resolved_ctx(td)
            auth_stub = self._make_authority_stub()
            search_stub = types.SimpleNamespace(
                hybrid_search=lambda *a, **k: {
                    "mode": "bm25",
                    "hits": [
                        {
                            "id": 1314,
                            "doc": "12_cfr_1016_reg_p",
                            "heading": "§ 1016.5 Annual privacy notice to customers required.",
                            "snippet": "exception text",
                        }
                    ],
                }
            )
            with mock.patch.dict(
                sys.modules,
                {"authority_index": auth_stub, "search_corpus": search_stub},
            ):
                out = pt.execute_tool(
                    "search_corpus", {"query": "annual privacy notice"}, ctx
                )
            self.assertEqual(out["status"], "ok")
            hits = json.loads(out["payload"])["hits"]
            self.assertEqual(hits[0]["authority_id"], "12cfr:1016.5")

    def test_load_authority_bundle_accepts_human_citation(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_resolved_ctx(td)
            seen_ids = []

            def load_bundle(conn, aid):
                seen_ids.append(aid)
                return {
                    "primary": {"authority_id": aid, "body": "Privacy exception text"},
                    "interpretations": [],
                }

            auth_stub = self._make_authority_stub()
            auth_stub.load_authority_bundle = load_bundle
            with mock.patch.dict(sys.modules, {"authority_index": auth_stub}):
                out = pt.execute_tool(
                    "load_authority_bundle",
                    {"authority_id": "12 CFR § 1016.5(e)"},
                    ctx,
                )
            self.assertEqual(out["status"], "ok")
            self.assertEqual(seen_ids, ["12cfr:1016.5(e)"])
            self.assertEqual(
                json.loads(out["payload"])["primary"]["authority_id"],
                "12cfr:1016.5(e)",
            )


class TestLegalCurrencyAutoInjectionRegression(unittest.TestCase):
    def _make_vacatur_ctx(self, td):
        corpus = Path(td) / "corpus"
        corpus.mkdir(parents=True)
        (corpus / "authority_status.json").write_text(
            json.dumps(
                [
                    {
                        "authority_id": "12cfr:1026.52",
                        "subsection": "(b)",
                        "status": "vacated",
                        "order_date": "2025-04-15",
                        "citation": "Chamber of Commerce v. CFPB, No. 4:24-cv-00213-P (N.D. Tex. Apr. 15, 2025)",
                        "summary": "2024 $8 late-fee rule vacated.",
                    }
                ]
            ),
            encoding="utf-8",
        )
        db_path = Path(td) / ".corpus_index.sqlite"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE authorities (authority_id TEXT PRIMARY KEY, heading TEXT, body TEXT)"
        )
        conn.execute(
            "INSERT INTO authorities VALUES ('12cfr:1026.52', '§ 1026.52', 'full')"
        )
        conn.execute(
            "INSERT INTO authorities VALUES ('12cfr:1026.52(a)', '(a) First year', '25% cap')"
        )
        conn.execute(
            "INSERT INTO authorities VALUES ('12cfr:1026.52(b)', '(b) Penalty fees', 'late fees')"
        )
        conn.execute(
            "INSERT INTO authorities VALUES ('12cfr:1016.5', '§ 1016.5', 'privacy')"
        )
        conn.commit()
        conn.close()
        return {"corpus_dir": corpus, "db_path": db_path}

    def test_vacated_section_and_subsection_inject_warning_and_banner(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_vacatur_ctx(td)
            stub = types.SimpleNamespace(
                load_authority_bundle=lambda conn, aid: {
                    "primary": {"authority_id": aid, "body": "Snapshot text."},
                    "interpretations": [],
                }
            )
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                for args in [
                    {"authority_id": "12cfr:1026.52"},
                    {"authority_id": "12cfr:1026.52(b)"},
                    {"authority_id": "12cfr:1026.52", "subsection": "(b)(1)(ii)"},
                ]:
                    with self.subTest(args=args):
                        out = pt.execute_tool("load_authority_bundle", args, ctx)
                        parsed = json.loads(out["payload"])
                        self.assertIn("legal_currency_warnings", parsed)
                        self.assertEqual(
                            parsed["legal_currency_warnings"][0]["status"], "vacated"
                        )
                        self.assertTrue(
                            parsed["primary"]["body"].startswith(
                                "=== [LEGAL CURRENCY WARNING — VACATED — DO NOT APPLY AS OPERATIVE LAW] ==="
                            )
                        )

                outline = pt.execute_tool(
                    "get_authority_outline", {"authority_id": "12cfr:1026.52"}, ctx
                )
                outline_parsed = json.loads(outline["payload"])
                self.assertIn("legal_currency_warnings", outline_parsed)

    def test_unaffected_subsection_and_other_regulation_have_zero_leakage(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._make_vacatur_ctx(td)
            stub = types.SimpleNamespace(
                load_authority_bundle=lambda conn, aid: {
                    "primary": {"authority_id": aid, "body": "Clean operative text."},
                    "interpretations": [],
                }
            )
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                for args in [
                    {"authority_id": "12cfr:1026.52(a)"},
                    {"authority_id": "12cfr:1026.52", "subsection": "(a)"},
                    {"authority_id": "12cfr:1016.5"},
                ]:
                    with self.subTest(args=args):
                        out = pt.execute_tool("load_authority_bundle", args, ctx)
                        parsed = json.loads(out["payload"])
                        self.assertNotIn("legal_currency_warnings", parsed)
                        self.assertEqual(
                            parsed["primary"]["body"], "Clean operative text."
                        )


class TestCarveOutWarning(unittest.TestCase):
    def test_sibling_carve_out_surfaces_warning(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / ".corpus_index.sqlite"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE authorities (authority_id TEXT PRIMARY KEY, heading TEXT, body TEXT)"
            )
            conn.execute(
                "INSERT INTO authorities VALUES ('12cfr:1026.9(c)', '(c) Change in terms', 'text')"
            )
            conn.execute(
                "INSERT INTO authorities VALUES ('12cfr:1026.9(g)', '(g) Increase in rates due to delinquency', 'text')"
            )
            conn.commit()
            conn.close()
            ctx = {"corpus_dir": Path(td) / "corpus", "db_path": db_path}
            stub = types.SimpleNamespace(
                load_authority_bundle=lambda c, aid: {
                    "primary": {
                        "authority_id": aid,
                        "body": "(c)(2)(i)(A) Except as provided in paragraph (g) of this section, 45 days advance notice is required.",
                    },
                    "interpretations": [],
                }
            )
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle",
                    {"authority_id": "12cfr:1026.9(c)"},
                    ctx,
                )
            parsed = json.loads(out["payload"])
            self.assertIn("carve_out_warning", parsed)
            self.assertIn("12cfr:1026.9(g)", parsed["carve_out_warning"])

    def test_apply_memo_patches_not_truncated_above_64kb(self):
        big_draft = "## 1. Analysis\n" + ("A" * 70000) + "\nOLD_PHRASE\n## 2. Tail\nEND_MARKER"
        out = pt.execute_tool(
            "apply_memo_patches",
            {
                "draft_text": big_draft,
                "patches": [
                    {
                        "id": "P1",
                        "section": "1. Analysis",
                        "find": "OLD_PHRASE",
                        "replace": "NEW_PHRASE",
                        "reason": "test oversized payload",
                    }
                ],
                "skip_lint": True,
            },
            {"corpus_dir": None, "db_path": None},
        )
        self.assertEqual(out["status"], "ok")
        self.assertFalse(out["truncated"])
        self.assertGreater(len(out["payload"]), pt._MAX_PAYLOAD_CHARS)
        parsed = json.loads(out["payload"])
        self.assertIn("NEW_PHRASE", parsed["patched_text"])
        self.assertTrue(parsed["patched_text"].endswith("END_MARKER"))


class TestContextBudgetFixes(unittest.TestCase):
    def test_subsection_without_matching_commentary_returns_empty_not_full(self):
        with tempfile.TemporaryDirectory() as td:
            interp = (
                "#### 14(b) Repeated or Continuous Calls\n" + ("B" * 20000)
            )
            bundle = {
                "primary": {"authority_id": "12cfr:1006.14(c)", "body": "(c) Multiple debts."},
                "interpretations": [{"body": interp}],
            }
            stub = types.SimpleNamespace(load_authority_bundle=lambda conn, aid: bundle)
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle",
                    {"authority_id": "12cfr:1006.14", "subsection": "(c)"},
                    make_ctx(td),
                )
            parsed = json.loads(out["payload"])
            self.assertEqual(parsed["interpretations"], [])
            self.assertIn("interpretations_notice", parsed)
            self.assertIn("12cfr:1006.14(c)", parsed["interpretations_notice"])

    def test_full_section_omits_large_commentary_and_schema_hides_escape_hatch(self):
        props = pt.TOOL_REGISTRY["load_authority_bundle"]["input_schema"]["properties"]
        self.assertNotIn("include_interpretations", props)
        with tempfile.TemporaryDirectory() as td:
            interp = "#### 14(b) Calls\n" + ("X" * 15000)
            bundle = {
                "primary": {"authority_id": "12cfr:1006.14", "body": "Short primary."},
                "interpretations": [{"body": interp}],
            }
            stub = types.SimpleNamespace(load_authority_bundle=lambda conn, aid: bundle)
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                out = pt.execute_tool(
                    "load_authority_bundle",
                    {"authority_id": "12cfr:1006.14", "include_interpretations": True},
                    make_ctx(td),
                )
            parsed = json.loads(out["payload"])
            self.assertEqual(parsed["interpretations"], [])
            self.assertIn("interpretations_omitted_notice", parsed)
            self.assertNotIn("include_interpretations=True", parsed["interpretations_omitted_notice"])

    def test_shared_definitions_deduplicated_across_session(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_ctx(td)
            ctx["sent_definition_ids"] = set()
            bundle = {
                "primary": {"authority_id": "12cfr:1006.1(c)", "body": "(c) Scope."},
                "interpretations": [],
                "local_definitions": [{"authority_id": "12cfr:1006.2", "body": "D" * 6000}],
            }
            stub = types.SimpleNamespace(load_authority_bundle=lambda conn, aid: bundle)
            with mock.patch.dict(sys.modules, {"authority_index": stub}):
                first = json.loads(
                    pt.execute_tool("load_authority_bundle", {"authority_id": "12cfr:1006.1(c)"}, ctx)["payload"]
                )
                second = json.loads(
                    pt.execute_tool("load_authority_bundle", {"authority_id": "12cfr:1006.14(c)"}, ctx)["payload"]
                )
            self.assertEqual(len(first["local_definitions"]), 1)
            self.assertNotIn("omitted_duplicate_definitions", first)
            self.assertEqual(second["local_definitions"], [])
            self.assertEqual(second["omitted_duplicate_definitions"], ["12cfr:1006.2"])


if __name__ == "__main__":
    unittest.main()
