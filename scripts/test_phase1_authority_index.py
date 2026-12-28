#!/usr/bin/env python3
"""Expanded Phase 1 acceptance test suite (LOCAL_PIPELINE_SPEC.md v2.0).

Verifies:
  1. All 23 primary collections (21 CFR + 2 USC) and 4 source_type tiers indexed
  2. Title collision disambiguation (12 CFR 1022 vs 31 CFR 1022)
  3. USC statute indexing, en-dash normalization (1681s-3), subsections, and BM25 search
  4. Reg CC Appendix E & Appendix F commentary linkage vs. legitimately absent commentary
  5. Derived definitions metadata (non-.2 defs = 1; non-def .2 = 0)
  6. Multi-letter subsections ((aa)+)
  7. Exact-boundary negative & positive controls (1020.2 vs 1020.200; 1005.1 vs 1005.10)
  8. Zero hardcoded CFR synonyms in search_corpus.py
  9. Hybrid RRF fusion over real stored float16 dense vectors
 10. Multi-section bounded 1-hop expansion + unresolved_dependencies tracking
 11. Atomic temp-DB swap leaves existing DB untouched on validation failure
 12. Query trace privacy (off by default)
"""

from __future__ import annotations

import os
import sqlite3
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import authority_index as ai
import search_corpus as sc

DB_PATH = ROOT / "corpus" / ".corpus_index.sqlite"


class TestPhase1AuthorityIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert DB_PATH.exists(), f"Missing DB: {DB_PATH}"
        cls.conn = sqlite3.connect(DB_PATH)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_01_all_23_primary_collections_and_tiers(self) -> None:
        errors = ai.validate_authority_db(self.conn, expected_primary_collections=24)
        self.assertEqual(errors, [], f"Validation errors: {errors}")

        collections = {
            r[0].split("/")[2]
            for r in self.conn.execute(
                "SELECT DISTINCT document_path FROM authorities WHERE document_path LIKE 'corpus/primary/%'"
            ).fetchall()
        }
        self.assertGreaterEqual(len(collections), 24)

        tiers = {
            r[0]: r[1]
            for r in self.conn.execute(
                "SELECT source_type, COUNT(*) FROM authorities GROUP BY source_type"
            ).fetchall()
        }
        self.assertGreaterEqual(tiers.get("statute", 0), 7)
        self.assertGreaterEqual(tiers.get("regulation", 0), 500)
        self.assertGreaterEqual(tiers.get("official_interpretation", 0), 100)
        self.assertGreaterEqual(tiers.get("exam_manual", 0), 40)

    def test_02_title_collision_1022(self) -> None:
        cfr12 = self.conn.execute(
            "SELECT authority_id FROM authorities WHERE title='12' AND part='1022' AND paragraph_path=''"
        ).fetchall()
        cfr31 = self.conn.execute(
            "SELECT authority_id FROM authorities WHERE title='31' AND part='1022' AND paragraph_path=''"
        ).fetchall()
        self.assertTrue(cfr12, "12 CFR Part 1022 missing")
        self.assertTrue(cfr31, "31 CFR Part 1022 missing")
        self.assertTrue(all(r[0].startswith("12cfr:") for r in cfr12))
        self.assertTrue(all(r[0].startswith("31cfr:") for r in cfr31))

    def test_03_usc_retrieval_and_subsections(self) -> None:
        for sec in ("7001", "1681a", "1681b", "1681g", "1681m", "1681s-3", "1681t"):
            hits = ai.resolve_authority(self.conn, sec, title="15", source_type="statute")
            self.assertEqual(len(hits), 1, f"Expected 1 hit for 15 USC {sec}, got {hits}")
            self.assertEqual(hits[0]["authority_id"], f"15usc:{sec}")

        # Subsection lookup
        esign_c = ai.resolve_authority(self.conn, "7001", title="15", paragraph_path="(c)", source_type="statute")
        self.assertEqual(len(esign_c), 1)
        self.assertIn("Consumer disclosures", esign_c[0]["body"])

        # Plain-English BM25 finds USC statutes
        res_esign = sc.hybrid_search(
            self.conn, "E-SIGN consumer consent electronic records hardware software requirements",
            bucket="primary", top=5, embed_url="",
        )
        self.assertTrue(
            any("15_usc_esign" in h["doc"] for h in res_esign["hits"]),
            f"Expected 15_usc_esign in top 5, got {[h['doc'] for h in res_esign['hits']]}",
        )

        res_fcra = sc.hybrid_search(
            self.conn, "FCRA adverse action duties of users consumer report credit score",
            bucket="primary", top=5, embed_url="",
        )
        self.assertTrue(
            any("15_usc_fcra" in h["doc"] for h in res_fcra["hits"]),
            f"Expected 15_usc_fcra in top 5, got {[h['doc'] for h in res_fcra['hits']]}",
        )

    def test_04_reg_cc_appendix_e_f_and_absent_commentary(self) -> None:
        b229 = ai.load_authority_bundle(self.conn, "12cfr:229.13")
        self.assertIsNotNone(b229)
        assert b229 is not None
        self.assertTrue(b229["has_commentary"])
        interp_ids = [i["authority_id"] for i in b229["interpretations"]]
        self.assertIn("12cfr:229.13#appendix-e", interp_ids)
        self.assertIn("12cfr:229#appendix-f", interp_ids)
        app_e = next(i for i in b229["interpretations"] if i["authority_id"] == "12cfr:229.13#appendix-e")
        self.assertGreater(len(app_e["body"]), 5000)

        # Authority that legitimately has NO linked official interpretation
        b328 = ai.load_authority_bundle(self.conn, "12cfr:328.2")
        self.assertIsNotNone(b328)
        assert b328 is not None
        self.assertFalse(b328["has_commentary"])
        self.assertEqual(b328["interpretations"], [])
        self.assertGreater(len(b328["primary"]["body"]), 500)

    def test_05_derived_definitions_not_hardcoded_dot2(self) -> None:
        b1016 = ai.load_authority_bundle(self.conn, "12cfr:1016.8")
        self.assertIsNotNone(b1016)
        assert b1016 is not None
        def_ids = [d["authority_id"] for d in b1016["local_definitions"]]
        self.assertTrue(any(d.startswith("12cfr:1016.3") for d in def_ids), f"Expected 12cfr:1016.3* in {def_ids}")

        b328 = ai.load_authority_bundle(self.conn, "12cfr:328.2")
        self.assertIsNotNone(b328)
        assert b328 is not None
        def_ids_328 = [d["authority_id"] for d in b328["local_definitions"]]
        self.assertTrue(any(d.startswith("12cfr:328.1") for d in def_ids_328), f"Expected 12cfr:328.1* in {def_ids_328}")
        self.assertFalse(any(d.startswith("12cfr:328.2") for d in def_ids_328))

    def test_06_multi_letter_subsections_and_roman_boundary(self) -> None:
        for sec, title in (("229.2", "12"), ("1002.2", "12"), ("1010.100", "31")):
            hits = ai.resolve_authority(self.conn, sec, title=title, paragraph_path="(aa)")
            self.assertEqual(len(hits), 1, f"Missing (aa) for {title} CFR {sec}")

        # Defect #3 regression: 12cfr:1005.17(b) must span the full subsection (not stop at (ii)/(iv))
        sub_b = ai.resolve_authority(self.conn, "1005.17", title="12", paragraph_path="(b)")
        self.assertEqual(len(sub_b), 1)
        body_b = sub_b[0]["body"]
        self.assertGreaterEqual(len(body_b), 1800, f"12cfr:1005.17(b) truncated: {len(body_b)} chars")
        self.assertIn("affirmative consent", body_b.lower())
        self.assertIn("same account terms", body_b.lower())

        # Roman numerals (ii)/(iv) must NEVER be indexed as top-level subsections
        for roman in ("(ii)", "(iv)", "(vi)"):
            self.assertEqual(
                ai.resolve_authority(self.conn, "1005.17", title="12", paragraph_path=roman),
                [],
                f"Roman numeral {roman} leaked as top-level subsection of 1005.17",
            )

        # P0 regression: § 1026.13(g), (h), (i) exact boundaries (must not promote (g)(4)(i))
        for path, exp_start, exp_end in (("(g)", 841, 856), ("(h)", 857, 858), ("(i)", 859, 864)):
            hits = ai.resolve_authority(self.conn, "1026.13", title="12", paragraph_path=path)
            self.assertEqual(len(hits), 1, f"Missing 12cfr:1026.13{path}")
            self.assertEqual((hits[0]["start_line"], hits[0]["end_line"]), (exp_start, exp_end))

        # P0 regression: § 1026.23(h) exact boundaries (must not promote (h)(2)(i) across (A)/(B))
        h23 = ai.resolve_authority(self.conn, "1026.23", title="12", paragraph_path="(h)")
        self.assertEqual(len(h23), 1)
        self.assertEqual((h23[0]["start_line"], h23[0]["end_line"]), (795, 814))
        self.assertEqual(ai.resolve_authority(self.conn, "1026.23", title="12", paragraph_path="(i)"), [])

        # Corpus-wide check: zero sections with (i) without (h), (v) without (u), or (x) without (w)
        parents = [r[0] for r in self.conn.execute("SELECT DISTINCT parent_id FROM authorities WHERE parent_id IS NOT NULL")]
        for p in parents:
            subs = {r[0].strip("()") for r in self.conn.execute("SELECT paragraph_path FROM authorities WHERE parent_id=?", (p,))}
            self.assertFalse("i" in subs and "h" not in subs, f"Roman (i) leak in {p}: {sorted(subs)}")
            self.assertFalse("v" in subs and "u" not in subs, f"Roman (v) leak in {p}: {sorted(subs)}")
            self.assertFalse("x" in subs and "w" not in subs, f"Roman (x) leak in {p}: {sorted(subs)}")

    def test_07_exact_boundary_controls(self) -> None:
        self.assertEqual(ai.resolve_authority(self.conn, "1020.2"), [])
        self.assertEqual(len(ai.resolve_authority(self.conn, "1020.200", title="31")), 1)
        b1005_10 = ai.load_authority_bundle(self.conn, "12cfr:1005.10")
        self.assertIsNotNone(b1005_10)
        assert b1005_10 is not None
        self.assertTrue(b1005_10["has_commentary"])

    def test_08_zero_hardcoded_cfr_synonyms(self) -> None:
        self.assertEqual(sc.SYNONYMS, [])
        q, extra = sc.build_fts_query("overdraft fee opt-out notice", expand=True)
        self.assertEqual(extra, [])
        self.assertNotIn("1016", q)
        self.assertNotIn("1005", q)

    def test_09_hybrid_rrf_with_real_stored_vectors(self) -> None:
        vec_count = self.conn.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0]
        self.assertGreaterEqual(vec_count, 9740, "Dense vectors must be preserved across atomic rebuild")

        # Pull a real vector for a § 1005.17 chunk and run hybrid_search with it
        row = self.conn.execute(
            """
            SELECT c.id, v.dim, v.vec
            FROM chunks c
            JOIN chunk_vectors v ON v.chunk_id = c.id
            WHERE c.heading LIKE '%1005.17%'
            LIMIT 1
            """
        ).fetchone()
        self.assertIsNotNone(row)
        cid, dim, blob = row
        qvec = list(struct.unpack(f"<{dim}e", blob))
        res = sc.hybrid_search(
            self.conn,
            "ATM and one-time debit card overdraft fee opt-in notice",
            bucket="primary",
            top=5,
            query_vector=qvec,
        )
        self.assertEqual(res["mode"], "hybrid-rrf")
        self.assertTrue(any(h["vec_rank"] is not None for h in res["hits"]))
        self.assertTrue(any(h["bm25_rank"] is not None for h in res["hits"]))
        self.assertTrue(any(h["id"] == cid for h in res["hits"]))

    def test_10_multi_section_one_hop_expansion(self) -> None:
        # Select TWO controlling sections from different parts and verify expansion runs on BOTH
        exp = ai.expand_one_hop_multi(self.conn, ["12cfr:1005.8", "12cfr:1026.13"], max_per_source=2)
        self.assertEqual(exp["selected"], ["12cfr:1005.8", "12cfr:1026.13"])
        hop_added = exp["hop_added"]
        self.assertTrue(any(a.startswith("12cfr:1005.") for a in hop_added), f"Expected 1005 hop in {hop_added}")
        self.assertTrue(any(a.startswith("12cfr:1026.") for a in hop_added), f"Expected 1026 hop in {hop_added}")
        self.assertEqual(len(hop_added), len(set(hop_added)), "No duplicate hop additions")
        self.assertLessEqual(len(hop_added), 4)

    def test_11_atomic_swap_preserves_db_on_validation_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td)
            corpus_dir = tpath / "corpus"
            (corpus_dir / "primary" / "12_cfr_999_dummy").mkdir(parents=True)
            (corpus_dir / "primary" / "12_cfr_999_dummy" / "part_999.md").write_text(
                "## § 999.1 Dummy\n(a) Test text.\n", encoding="utf-8"
            )
            db_path = corpus_dir / ".corpus_index.sqlite"
            db_path.write_bytes(b"ORIGINAL_DB_SENTINEL")

            with self.assertRaises(RuntimeError):
                sc.build_index(corpus_dir, db_path, embed_url=None, embed_model="none", validate=True)

            # Active DB must remain completely untouched and .sqlite.tmp must be cleaned up
            self.assertEqual(db_path.read_bytes(), b"ORIGINAL_DB_SENTINEL")
            self.assertFalse(db_path.with_suffix(".sqlite.tmp").exists())

    def test_12_trace_privacy_off_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            old_env = os.environ.pop("CORPUS_TRACE", None)
            try:
                sc.log_trace(cdir, {"action": "search", "query": "confidential client matter"})
                self.assertFalse((cdir / ".search_trace.jsonl").exists())
                sc.log_trace(cdir, {"action": "search", "query": "opt-in trace"}, enabled=True)
                self.assertTrue((cdir / ".search_trace.jsonl").exists())
            finally:
                if old_env is not None:
                    os.environ["CORPUS_TRACE"] = old_env

    def test_13_independent_commentary_expectation_catches_broken_link(self) -> None:
        mem = sqlite3.connect(":memory:")
        self.conn.backup(mem)
        try:
            mem.execute("UPDATE authorities SET interpretation_of_id = NULL WHERE section = '1005.17'")
            mem.commit()
            b = ai.load_authority_bundle(mem, "12cfr:1005.17")
            self.assertIsNotNone(b)
            assert b is not None
            self.assertTrue(b["commentary_expected"], "Expected commentary must be detected independently of interpretation_of_id")
            self.assertEqual(b["interpretations"], [])
        finally:
            mem.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
