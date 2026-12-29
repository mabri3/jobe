#!/usr/bin/env python3
"""Offline Phase 2 unit & integration test suite (LOCAL_PIPELINE_SPEC.md v2.0).

Zero live LLM calls. Tests every fail-closed parser, guarded LINE patcher,
grounded post-repair verification & rollback, Stage 1.5 evidence & budget gate,
Stage 2 slice completeness & budget gate, Stage 5 verifier slice guard,
NEUTRINO_POOL Bearer key parsing, prompt neutrality, and full 6-stage
end-to-end execution against real SQLite.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import local_pipeline as lp
import local_pipeline_parsers as parsers

CORPUS_DIR = ROOT / "corpus"
PROMPTS_DIR = ROOT / "prompts"


class TestPhase2LocalPipeline(unittest.TestCase):
    def test_01_fail_closed_review_parser(self) -> None:
        # VERDICT: NEEDS_FIX with no FINDING blocks MUST NOT return clean
        res = parsers.parse_review_findings("VERDICT: NEEDS_FIX")
        self.assertEqual(res["verdict"], "indeterminate")

        # Truncated reply -> indeterminate
        res_trunc = parsers.parse_review_findings("VERDICT: CLEAN", finish_reason="length")
        self.assertEqual(res_trunc["verdict"], "indeterminate")

        # Contradictory CLEAN with FINDING -> indeterminate
        res_contra = parsers.parse_review_findings(
            "VERDICT: CLEAN\n\nFINDING\nSEVERITY: unsafe\nLINES: 1\nPROBLEM: x\nFIX: y"
        )
        self.assertEqual(res_contra["verdict"], "indeterminate")

        # Conflicting multi-verdict reply (CLEAN + NEEDS_FIX) -> indeterminate
        res_multi = parsers.parse_review_findings(
            "VERDICT: CLEAN\n\nVERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1\nPROBLEM: x\nFIX: y"
        )
        self.assertEqual(res_multi["verdict"], "indeterminate")

        # P1 malformed verdict probes: indented second verdict & compound verdict line -> indeterminate
        self.assertEqual(
            parsers.parse_review_findings("VERDICT: CLEAN\n  VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1\nPROBLEM: x\nFIX: y")["verdict"],
            "indeterminate",
        )
        self.assertEqual(
            parsers.parse_review_findings("VERDICT: CLEAN or NEEDS_FIX")["verdict"],
            "indeterminate",
        )
        # P1 malformed LINES field ('1 (not line 2)') MUST fail closed (never authorize line 2)
        self.assertEqual(
            parsers.parse_review_findings(
                "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1 (not line 2)\nRULE: x\nPROBLEM: p\nFIX: f"
            )["verdict"],
            "indeterminate",
        )

        # Valid CLEAN
        res_ok = parsers.parse_review_findings("VERDICT: CLEAN")
        self.assertEqual(res_ok["verdict"], "clean")

        # Valid NEEDS_FIX with LINES binding
        res_fix = parsers.parse_review_findings(
            "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1, 3-4\nRULE: 12 CFR § 1005.17(b)\n"
            "PROBLEM: Missing affirmative consent prerequisite.\nFIX: State opt-in prerequisite."
        )
        self.assertEqual(res_fix["verdict"], "needs_fix")
        self.assertEqual(len(res_fix["findings"]), 1)
        self.assertEqual(res_fix["findings"][0]["lines"], [1, 3, 4])

    def test_02_fail_closed_verification_and_spotter_parsers(self) -> None:
        # VERDICT: GENUINE missing PROBLEM/FIX MUST NOT return false_alarm
        res = parsers.parse_verification("VERDICT: GENUINE")
        self.assertEqual(res["verdict"], "indeterminate")

        # FALSE_ALARM missing REASON -> indeterminate
        res_no_reason = parsers.parse_verification("VERDICT: FALSE_ALARM")
        self.assertEqual(res_no_reason["verdict"], "indeterminate")

        # Conflicting FALSE_ALARM + GENUINE (including indented second verdict) -> indeterminate
        res_conflict = parsers.parse_verification(
            "VERDICT: FALSE_ALARM\nREASON: Ok.\n\n  VERDICT: GENUINE\nPARAGRAPHS: ¶1\nPROBLEM: Bad.\nFIX: Fix."
        )
        self.assertEqual(res_conflict["verdict"], "indeterminate")

        # Conflicting Stage 5 spotter CLEAN + NEEDS_FIX -> indeterminate
        spot_conflict = parsers.parse_contradiction_candidates(
            "VERDICT: CLEAN\nVERDICT: NEEDS_FIX\n\nFINDING\nCATEGORY: contradiction\nPARAGRAPHS: ¶1\nPROBLEM: x"
        )
        self.assertEqual(spot_conflict["verdict"], "indeterminate")

        # Valid FALSE_ALARM
        res_fa = parsers.parse_verification(
            "VERDICT: FALSE_ALARM\nREASON: Consistent with 12 CFR § 1026.13(a)."
        )
        self.assertEqual(res_fa["verdict"], "false_alarm")

        # Valid GENUINE
        res_gen = parsers.parse_verification(
            "VERDICT: GENUINE\nPARAGRAPHS: ¶10, ¶20\nRULE: 12 CFR § 1002.9(a)(2)\n"
            "PROBLEM: ¶20 contradicts ¶10.\nFIX: Reconcile ¶20 to match ¶10."
        )
        self.assertEqual(res_gen["verdict"], "genuine")
        self.assertEqual(res_gen["paragraphs"], [10, 20])

    def test_03_fail_closed_split_plan_parser(self) -> None:
        outline = {
            "12cfr:1005.17": ["a", "b", "c", "d"],
            "12cfr:229.2": ["a", "b", "aa"],
        }
        # Malformed JSON -> plan_fallback = True
        bad = parsers.parse_split_plan("not json at all", outline)
        self.assertTrue(bad["plan_fallback"])

        # Invalid subsection letter "z" rejected (does NOT widen to whole section)
        invalid_sub = parsers.parse_split_plan(
            json.dumps({
                "issues": [{
                    "title": "Bad sub",
                    "question": "Check z",
                    "sections": {"12cfr:1005.17": ["z"]},
                }]
            }),
            outline,
        )
        self.assertTrue(invalid_sub["plan_fallback"])
        self.assertTrue(invalid_sub["rejected_subsections"])

        # Multi-letter (aa) accepted cleanly
        ok = parsers.parse_split_plan(
            json.dumps({
                "issues": [{
                    "title": "Check AA",
                    "question": "Check multi-letter definition",
                    "sections": {"12cfr:229.2": ["aa"]},
                }]
            }),
            outline,
        )
        self.assertFalse(ok["plan_fallback"])
        self.assertEqual(ok["issues"][0]["sections"], {"12cfr:229.2": ["aa"]})

    def test_04_guarded_line_patch_safeguards(self) -> None:
        draft = "Line one cites 12 CFR § 1005.17(b).\nLine two cites 12 CFR § 1005.17(z).\n"
        draft_hash = hashlib.sha256(draft.encode("utf-8")).hexdigest()

        def fake_lint_keys(txt: str) -> set[tuple[int, str, str]]:
            errs: set[tuple[int, str, str]] = set()
            for idx, ln in enumerate(txt.splitlines(), start=1):
                if "(z)" in ln:
                    errs.add((idx, "1005.17(z)", "bad sub z"))
                if "(q)" in ln:
                    errs.add((idx, "1005.17(q)", "bad sub q"))
            return errs

        # 1. Truncated repair (finish_reason="length") rejected
        trunc = parsers.apply_guarded_line_patch(
            draft, draft_hash, {2}, "LINE 2: Fixed.", fake_lint_keys, finish_reason="length"
        )
        self.assertFalse(trunc["accepted"])
        self.assertIn("truncated", trunc["reason"])

        # 2. Empty authorized_lines rejected
        no_auth = parsers.apply_guarded_line_patch(
            draft, draft_hash, set(), "LINE 2: Fixed.", fake_lint_keys
        )
        self.assertFalse(no_auth["accepted"])

        # 3. Stale hash rejected
        stale = parsers.apply_guarded_line_patch(
            draft, "wronghash", {1, 2}, "LINE 2: Fixed.", fake_lint_keys
        )
        self.assertFalse(stale["accepted"])

        # 4. Unauthorized line rejected
        unauth = parsers.apply_guarded_line_patch(
            draft, draft_hash, {2}, "LINE 1: Unauthorized edit.", fake_lint_keys
        )
        self.assertFalse(unauth["accepted"])

        # 5. Equal lint count (1 -> 1) that introduces a NEW error (q) MUST BE REJECTED
        new_err = parsers.apply_guarded_line_patch(
            draft, draft_hash, {1, 2}, "LINE 2: Line two cites 12 CFR § 1005.17(q).", fake_lint_keys
        )
        self.assertFalse(new_err["accepted"])
        self.assertIn("new lint error", new_err["reason"])

        # 6. Valid repair fixing (z) -> (b) accepted
        good = parsers.apply_guarded_line_patch(
            draft, draft_hash, {1, 2}, "LINE 2: Line two cites 12 CFR § 1005.17(b).", fake_lint_keys
        )
        self.assertTrue(good["accepted"])
        self.assertIn("1005.17(b)", good["draft"].splitlines()[1])

    def test_05_commentary_hyphen_lint(self) -> None:
        bad_hits = parsers.check_commentary_hyphens("See comment 8(a)(3) and comment 17(b)(1)(2).")
        self.assertEqual(len(bad_hits), 2)
        ok_hits = parsers.check_commentary_hyphens("See comment 8(a)-3 and comment 17(b)-7.")
        self.assertEqual(ok_hits, [])

    def test_06_stage1_5_evidence_gate_enforces_all_blocking_conditions(self) -> None:
        # Legitimately absent commentary (has_commentary=False, commentary_expected=False) -> PASS
        b_no_comm = {
            "12cfr:328.2": {
                "primary": {"body": "x" * 500},
                "has_commentary": False,
                "commentary_expected": False,
                "interpretations": [],
                "local_definitions": [],
                "prerequisite_scopes": [],
            }
        }
        gate_ok = lp.run_evidence_sufficiency_gate(b_no_comm, [], [])
        self.assertTrue(gate_ok["passed"])
        self.assertFalse(gate_ok["blocked"])

        # Broken heading-only commentary (has_commentary=True, 23 chars) -> BLOCKED
        b_broken = {
            "12cfr:1005.17": {
                "primary": {"body": "x" * 500},
                "has_commentary": True,
                "interpretations": [{"authority_id": "12cfr:1005.17#supp-i", "body": "Section 1005.17 Heading"}],
            }
        }
        gate_bad = lp.run_evidence_sufficiency_gate(b_broken, [], [])
        self.assertTrue(gate_bad["blocked"])
        self.assertFalse(gate_bad["passed"])
        self.assertTrue(any("heading-only" in i for i in gate_bad["gate_issues"]))

        # Expected commentary but empty interpretations -> BLOCKED
        b_missing_comm = {
            "12cfr:1005.17": {
                "primary": {"body": "x" * 500},
                "has_commentary": True,
                "commentary_expected": True,
                "interpretations": [],
            }
        }
        gate_mc = lp.run_evidence_sufficiency_gate(b_missing_comm, [], [])
        self.assertTrue(gate_mc["blocked"])
        self.assertFalse(gate_mc["passed"])

        # Missing selector authority -> BLOCKED
        gate_missing_auth = lp.run_evidence_sufficiency_gate(b_no_comm, ["12cfr:9999.1"], [])
        self.assertTrue(gate_missing_auth["blocked"])
        self.assertFalse(gate_missing_auth["passed"])

        # Over-budget (including local_definitions) -> BLOCKED
        b_huge = {
            "12cfr:1026.43": {
                "primary": {"body": "x" * 40000},
                "has_commentary": False,
                "interpretations": [],
                "local_definitions": [{"authority_id": "12cfr:1026.2", "body": "d" * 25000}],
                "prerequisite_scopes": [],
            }
        }
        gate_over = lp.run_evidence_sufficiency_gate(b_huge, [], [], max_packet_chars=60000)
        self.assertTrue(gate_over["over_budget"])
        self.assertTrue(gate_over["blocked"])
        self.assertFalse(gate_over["passed"])

    def test_07_stage5_verifier_slice_guard_hardening(self) -> None:
        memo = "¶1 text.\n¶2 text cites 12 CFR § 1005.17(b).\n"
        bundles = {
            "12cfr:1005.17": {
                "primary": {"title": "12", "section": "1005.17", "heading": "§ 1005.17", "body": "x" * 200},
                "interpretations": [],
            }
        }
        # Missing ¶N -> indeterminate
        no_para = parsers.build_verifier_slice(memo, {"paragraphs": [], "problem": "conflict"}, bundles)
        self.assertEqual(no_para["status"], "indeterminate")

        # Partial out-of-range ¶N ([2, 99]) -> indeterminate (must NOT silently drop 99)
        bad_para = parsers.build_verifier_slice(memo, {"paragraphs": [2, 99], "problem": "conflict"}, bundles)
        self.assertEqual(bad_para["status"], "indeterminate")

        # Citation ONLY in candidate["problem"] (not in flagged ¶1) -> indeterminate
        prob_only = parsers.build_verifier_slice(
            memo, {"paragraphs": [1], "problem": "Conflicts with 12 CFR § 1005.17(b)"}, bundles
        )
        self.assertEqual(prob_only["status"], "indeterminate")

        # Multi-title ambiguity (12 CFR 1022.1 vs 31 CFR 1022.1) with untitled § 1022.1 -> indeterminate
        ambig_memo = "¶1 cites § 1022.1.\n"
        ambig_bundles = {
            "12cfr:1022.1": {"primary": {"title": "12", "section": "1022.1", "heading": "12 CFR § 1022.1", "body": "a" * 200}, "interpretations": []},
            "31cfr:1022.1": {"primary": {"title": "31", "section": "1022.1", "heading": "31 CFR § 1022.1", "body": "b" * 200}, "interpretations": []},
        }
        ambig = parsers.build_verifier_slice(ambig_memo, {"paragraphs": [1], "problem": "conflict"}, ambig_bundles)
        self.assertEqual(ambig["status"], "indeterminate")

        # Oversized linked commentary that does not fit max_chars -> indeterminate (no silent drop)
        oversized_bundles = {
            "12cfr:1005.17": {
                "primary": {"title": "12", "section": "1005.17", "heading": "§ 1005.17", "body": "x" * 200},
                "interpretations": [{"authority_id": "12cfr:1005.17#supp-i", "heading": "Supp I", "body": "c" * 5000}],
            }
        }
        over_comm = parsers.build_verifier_slice(
            memo, {"paragraphs": [2], "problem": "conflict"}, oversized_bundles, max_chars=1000
        )
        self.assertEqual(over_comm["status"], "indeterminate")

        # Valid ¶N + citation -> ready
        ok = parsers.build_verifier_slice(memo, {"paragraphs": [2], "problem": "conflict"}, bundles)
        self.assertEqual(ok["status"], "ready")
        self.assertEqual(ok["authority_ids"], ["12cfr:1005.17"])

    def test_08_neutrino_pool_bearer_api_key_parsing(self) -> None:
        host_a = "http://" + "10.0.0.1" + ":8080/v1"
        host_b = "http://" + "10.0.0.2" + ":8080/v1"
        eps = lp.parse_neutrino_pool(f"{host_a}|10|secret-bearer-key,{host_b}|4")
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0]["slots"], 10)
        self.assertEqual(eps[0]["api_key"], "secret-bearer-key")
        self.assertIsNone(eps[1]["api_key"])
        pool = lp.ResilientEndpointPool(eps)
        self.assertEqual(pool._headers(eps[0])["Authorization"], "Bearer secret-bearer-key")
        self.assertNotIn("Authorization", pool._headers(eps[1]))

    def test_09_end_to_end_verified_repair_and_full_provenance(self) -> None:
        def mock_chat(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In Consent",
                        "question": "What prerequisites apply before assessing ATM and one-time debit card overdraft fees?",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return (
                    "Under 12 CFR § 1005.17(b)(1), a financial institution may not assess a fee for ATM or one-time debit card overdrafts without affirmative consent.\n"
                    "The notice must follow 12 CFR § 1005.17(b)(1)(i) and confirm consent under 12 CFR § 1005.17(b)(1)(iv)."
                ), meta
            if stage == "review_issue_1":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 2\n"
                    "RULE: 12 CFR § 1005.17(b)(1)\n"
                    "PROBLEM: Clarify written/electronic confirmation timing.\n"
                    "FIX: Specify that written or electronic confirmation of consent must be provided to the consumer."
                ), meta
            if stage == "repair_issue_1":
                return (
                    "LINE 2: The institution must provide written or electronic confirmation of consent under 12 CFR § 1005.17(b)(1)(iv) after delivering the notice under 12 CFR § 1005.17(b)(1)(i)."
                ), meta
            if stage == "verify_repair_issue_1":
                return "VERDICT: CLEAN", meta
            if stage == "stage5_spotter":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nCATEGORY: contradiction\nSEVERITY: unsafe\n"
                    "PARAGRAPHS: ¶2\nPROBLEM: Potential conflict on consent confirmation.\nFIX: Ignored blind fix."
                ), meta
            if stage.startswith("stage5_verify_"):
                return (
                    "VERDICT: FALSE_ALARM\n"
                    "REASON: 12 CFR § 1005.17(b)(1)(iv) explicitly requires written or electronic confirmation."
                ), meta
            return "VERDICT: CLEAN", meta

        pool = lp.ResilientEndpointPool(chat_fn=mock_chat)
        res = lp.run_local_pipeline(
            "Can we charge overdraft fees on ATM and one-time debit card transactions without opt-in?",
            pool,
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertEqual(res["schema_version"], "2.0")
        self.assertEqual(res["disposition"], "ready_for_counsel")
        self.assertEqual(res["lint_errors"], [])
        self.assertEqual(res["retrieval_diagnostics"]["selected"], ["12cfr:1005.17"])
        # Defect #5 & P0 companion completeness: Full evidence provenance and ZERO omitted required companions
        self.assertTrue(res["issue_provenance"])
        self.assertTrue(all(p["omitted"] == [] for p in res["issue_provenance"]), f"Unexpected omissions: {res['issue_provenance']}")
        ev_types = {e["source_type"] for e in res["evidence"]}
        self.assertIn("regulation", ev_types)
        self.assertIn("official_interpretation", ev_types)
        self.assertTrue(any(e["authority_id"] == "12cfr:1005.17(b)" for e in res["evidence"]))
        self.assertEqual(len(res["repairs"]), 1)
        self.assertTrue(res["repairs"][0]["accepted"])
        self.assertTrue(res["repairs"][0]["verified"])
        self.assertFalse(res["repairs"][0]["rolled_back"])
        self.assertEqual(res["advisory_notes"], [])
        self.assertIn("written or electronic confirmation", res["memo_markdown"])

    def test_10_defect1_unauthorized_line_and_failed_post_repair_verification_rollback(self) -> None:
        """Reproduces Reviewer Defect #1:
        (a) Reviewer flags line 1 as unsafe; repair tries to mutate unrelated line 2 -> REJECTED.
        (b) Repair mutates authorized line 1 and passes lint, but grounded post-repair
            verification fails -> ROLLED BACK and NEVER ready_for_counsel.
        """
        # Case A: unauthorized line 2 mutation when only line 1 was flagged
        def mock_unauth(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In",
                        "question": "Opt-in rules",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return (
                    "Line 1 unsafe statement under 12 CFR § 1005.17(b)(1).\n"
                    "Line 2 benign note on 12 CFR § 1005.17(b)(1)(iv)."
                ), meta
            if stage == "review_issue_1":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1\n"
                    "RULE: 12 CFR § 1005.17(b)(1)\nPROBLEM: Line 1 is unsafe.\nFIX: Fix line 1."
                ), meta
            if stage == "repair_issue_1":
                return "LINE 2: Unrelated unauthorized change on line 2.", meta
            return "VERDICT: CLEAN", meta

        res_a = lp.run_local_pipeline(
            "Overdraft opt-in", lp.ResilientEndpointPool(chat_fn=mock_unauth), corpus_dir=CORPUS_DIR, embed_url=""
        )
        self.assertNotEqual(res_a["disposition"], "ready_for_counsel")
        self.assertEqual(res_a["disposition"], "needs_review")
        self.assertFalse(res_a["repairs"][0]["accepted"])
        self.assertFalse(res_a["repairs"][0]["verified"])
        self.assertNotIn("Unrelated unauthorized change", res_a["memo_markdown"])

        # Case B: authorized line 1 edited & passes lint, but grounded post-repair verifier returns NEEDS_FIX -> ROLLBACK
        def mock_rollback(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In",
                        "question": "Opt-in rules",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return "Original line 1 under 12 CFR § 1005.17(b)(1).", meta
            if stage == "review_issue_1":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1\n"
                    "RULE: 12 CFR § 1005.17(b)(1)\nPROBLEM: Missing opt-in.\nFIX: Add opt-in."
                ), meta
            if stage == "repair_issue_1":
                return "LINE 1: Hallucinated replacement under 12 CFR § 1005.17(b)(1).", meta
            if stage == "verify_repair_issue_1":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1\n"
                    "RULE: 12 CFR § 1005.17(b)(1)\nPROBLEM: Still unsupported.\nFIX: Fix."
                ), meta
            return "VERDICT: CLEAN", meta

        res_b = lp.run_local_pipeline(
            "Overdraft opt-in", lp.ResilientEndpointPool(chat_fn=mock_rollback), corpus_dir=CORPUS_DIR, embed_url=""
        )
        self.assertEqual(res_b["disposition"], "needs_review")
        self.assertFalse(res_b["repairs"][0]["accepted"])
        self.assertFalse(res_b["repairs"][0]["verified"])
        self.assertTrue(res_b["repairs"][0]["rolled_back"])
        self.assertIn("Original line 1", res_b["memo_markdown"])
        self.assertNotIn("Hallucinated replacement", res_b["memo_markdown"])

    def test_11_defect2_stage1_5_and_stage2_budget_blocks_pipeline(self) -> None:
        """Reproduces Reviewer Defect #2: oversized authority (§ 1026.43) or missing selector
        authority MUST halt with disposition == 'evidence_blocked' before drafting."""
        def mock_over_budget(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1026.43"], "missing_authorities": []}), meta
            raise AssertionError(f"Should have blocked at Stage 1.5 before calling {stage}")

        res_over = lp.run_local_pipeline(
            "Ability to repay qualified mortgage rules",
            lp.ResilientEndpointPool(chat_fn=mock_over_budget),
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertEqual(res_over["disposition"], "evidence_blocked")
        gate_cov = next(c for c in res_over["review_coverage"] if c["stage"] == "stage1_5_evidence_gate")
        self.assertTrue(gate_cov["over_budget"])

        def mock_missing_auth(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": ["state:NY-banking"]}), meta
            raise AssertionError(f"Should have blocked at Stage 1.5 before calling {stage}")

        res_miss = lp.run_local_pipeline(
            "NY state overdraft rule",
            lp.ResilientEndpointPool(chat_fn=mock_missing_auth),
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertEqual(res_miss["disposition"], "evidence_blocked")

    def test_12_defect4_truncated_draft_and_spotter_indeterminate_mark_incomplete(self) -> None:
        # Case A: Truncated draft (finish_reason="length") -> incomplete
        def mock_trunc_draft(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In",
                        "question": "Check opt-in.",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return "Under 12 CFR § 1005.17(b)(1), opt-in", {"finish_reason": "length", "model": "mock-local"}
            return "VERDICT: CLEAN", meta

        res_trunc = lp.run_local_pipeline(
            "Overdraft opt-in", lp.ResilientEndpointPool(chat_fn=mock_trunc_draft), corpus_dir=CORPUS_DIR, embed_url=""
        )
        self.assertEqual(res_trunc["disposition"], "incomplete")

        # Case B: Stage 5 spotter returns indeterminate -> disposition == incomplete (never ready_for_counsel)
        def mock_spotter_indet(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In",
                        "question": "Check opt-in.",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return "Under 12 CFR § 1005.17(b)(1), opt-in consent is required.", meta
            if stage == "review_issue_1":
                return "VERDICT: CLEAN", meta
            if stage == "stage5_spotter":
                return "VERDICT: NEEDS_FIX", meta  # malformed -> indeterminate
            return "VERDICT: CLEAN", meta

        res_spot = lp.run_local_pipeline(
            "Overdraft opt-in", lp.ResilientEndpointPool(chat_fn=mock_spotter_indet), corpus_dir=CORPUS_DIR, embed_url=""
        )
        self.assertEqual(res_spot["disposition"], "incomplete")
        spot_cov = next(c for c in res_spot["review_coverage"] if c["stage"] == "stage5_spotter")
        self.assertEqual(spot_cov["status"], "indeterminate")

    def test_13_prompts_contain_zero_hardcoded_regulation_numbers(self) -> None:
        cfr_re = re.compile(r"\b(?:1005|1006|1016|1022|1024|1026|1681|7001|229)\.\d+|\b15usc:\d+|\b12cfr:\d+")
        for name in ("SELECT-AUTHORITIES-1.md", "SPLIT-18.md", "DRAFT-17.md", "REVIEW-21.md", "OMISSION-25.md", "CONTRADICTION-23.md", "VERIFY-24.md"):
            text = (PROMPTS_DIR / name).read_text(encoding="utf-8")
            self.assertIsNone(cfr_re.search(text), f"Hardcoded regulation/statute number found in prompts/{name}")

    def test_14_p1_rejected_selector_id_and_missing_question_citation_block(self) -> None:
        # Case A: Selector returns valid ID alongside nonexistent 12cfr:9999.99 without missing_authorities
        def mock_rej(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17", "12cfr:9999.99"], "missing_authorities": []}), meta
            raise AssertionError(f"Should have blocked at Stage 1.5 before {stage}")

        res_a = lp.run_local_pipeline(
            "Overdraft opt-in fees", lp.ResilientEndpointPool(chat_fn=mock_rej), corpus_dir=CORPUS_DIR, embed_url=""
        )
        self.assertEqual(res_a["disposition"], "evidence_blocked")

        # Case B: Client question explicitly cites nonexistent 12 CFR § 9999.99
        def mock_qcite(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            raise AssertionError(f"Should have blocked at Stage 1.5 before {stage}")

        res_b = lp.run_local_pipeline(
            "How do 12 CFR § 1005.17 and 12 CFR § 9999.99 interact?",
            lp.ResilientEndpointPool(chat_fn=mock_qcite),
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertEqual(res_b["disposition"], "evidence_blocked")

    def test_15_p0_all_10_holdouts_pass_stage1_5_and_eval_harness_skips_blocked_grading(self) -> None:
        import authority_index as ai
        import eval_harness
        import tempfile
        import types

        conn = sqlite3.connect(CORPUS_DIR / ".corpus_index.sqlite")
        try:
            holdouts = {
                "H01": ["12cfr:1005.17"],
                "H02": ["12cfr:1005.11", "12cfr:1005.6"],
                "H03": ["12cfr:1002.9"],
                "H05": ["12cfr:1006.34"],
                "H06": ["12cfr:1026.13"],
                "H09": ["12cfr:1005.7", "12cfr:1005.8"],
                "H10": ["12cfr:1002.12"],
                "H11": ["12cfr:1006.38"],
                "H12": ["12cfr:1026.11"],
                "H13": ["12cfr:1030.8"],
            }
            for cid, sels in holdouts.items():
                hop = ai.expand_one_hop_multi(conn, sels, max_per_source=2, max_packet_chars=60000)
                bundles = {aid: ai.load_authority_bundle(conn, aid) for aid in hop["all_authorities"]}
                gate = lp.run_evidence_sufficiency_gate(bundles, [], [], max_packet_chars=60000)
                self.assertTrue(gate["passed"], f"{cid} unexpectedly blocked: {gate['gate_issues']}")
                self.assertLessEqual(gate["total_chars"], 60000)
        finally:
            conn.close()

        # P1 eval_harness: blocked local run MUST return answer=None (never submit '\n' to grading)
        def mock_block(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            return json.dumps({"selected": ["12cfr:1026.43"], "missing_authorities": []}), {"finish_reason": "stop"}

        fake_args = types.SimpleNamespace(backend="direct", engine="local", grader="sol")
        with tempfile.TemporaryDirectory() as td:
            row, answer = eval_harness.draft_and_lint(
                "test_blocked", "core", "Ability to repay rules", Path(td), fake_args,
                pool=lp.ResilientEndpointPool(chat_fn=mock_block),
            )
            self.assertIsNone(answer)
            self.assertEqual(row.lint, "EVIDENCE_BLOCKED")

    def test_16_h03_italicized_commentary_multi_issue_provenance_empty_body_and_resume_guard(self) -> None:
        import authority_index as ai
        import eval_harness
        import tempfile
        import types

        # 1. P0 H03: italicized *9(a) ...* commentary headings slice cleanly under 25k with general commentary preserved
        conn = sqlite3.connect(CORPUS_DIR / ".corpus_index.sqlite")
        try:
            bundle = ai.load_authority_bundle(conn, "12cfr:1002.9")
            sliced = parsers.slice_issue_packet(
                conn,
                {"12cfr:1002.9": ["a"]},
                {"12cfr:1002.9": bundle},
                max_chars=25000,
            )
            self.assertFalse(sliced["over_budget"], f"H03 slice unexpectedly over budget: {sliced['omitted']}")
            self.assertEqual(sliced["omitted"], [])
            self.assertLessEqual(sliced["chars"], 25000)
            self.assertIn("Use of the term adverse action", sliced["text"])
            self.assertIn("12cfr:1002.9#supp-i:a", sliced["authority_ids"])

            # 2. P1 empty required companion body MUST NOT be silently dropped
            empty_bundle = {
                "12cfr:1005.17": {
                    "primary": {
                        "authority_id": "12cfr:1005.17",
                        "section": "1005.17",
                        "heading": "§ 1005.17",
                        "document_path": "reg_e.md",
                        "start_line": 1,
                        "end_line": 10,
                        "body": "Primary text",
                        "source_type": "regulation",
                    },
                    "interpretations": [{
                        "authority_id": "12cfr:1005.17#supp-i",
                        "heading": "Supp I",
                        "document_path": "reg_e.md",
                        "start_line": 11,
                        "end_line": 12,
                        "body": "   ",
                    }],
                    "local_definitions": [],
                    "prerequisite_scopes": [],
                }
            }
            empty_slice = parsers.slice_issue_packet(conn, {"12cfr:1005.17": ["b"]}, empty_bundle, max_chars=25000)
            self.assertTrue(empty_slice["over_budget"])
            self.assertIn("12cfr:1005.17#supp-i", empty_slice["omitted"])
        finally:
            conn.close()

        # 3. P1 multi-issue H01 preserves BOTH scoped commentary provenance entries without overwriting
        def mock_multi_issue(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [
                        {"title": "Opt-in", "question": "Opt-in consent", "sections": {"12cfr:1005.17": ["b"]}},
                        {"title": "Notice", "question": "Notice content", "sections": {"12cfr:1005.17": ["d"]}},
                    ]
                }), meta
            if stage == "draft_issue_1":
                return "Under 12 CFR § 1005.17(b)(1), opt-in consent is required.", meta
            if stage == "draft_issue_2":
                return "Under 12 CFR § 1005.17(d)(1), the notice must describe the overdraft service.", meta
            return "VERDICT: CLEAN", meta

        res_multi = lp.run_local_pipeline(
            "Overdraft opt-in and notice content",
            lp.ResilientEndpointPool(chat_fn=mock_multi_issue),
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertEqual(res_multi["disposition"], "ready_for_counsel")
        ev_ids = {e["authority_id"] for e in res_multi["evidence"]}
        self.assertIn("12cfr:1005.17#supp-i:b", ev_ids)
        self.assertIn("12cfr:1005.17#supp-i:d", ev_ids)

        # 4. P1 eval_harness resume guard rejects whitespace-only cached draft and cached incomplete .pipeline.json
        fake_args = types.SimpleNamespace(backend="direct", engine="local", grader="sol")
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            (out_dir / "ws_case_draft.md").write_text("   \n\t\n", encoding="utf-8")
            row_ws, ans_ws = eval_harness.draft_and_lint("ws_case", "core", "Q", out_dir, fake_args, resume=True)
            self.assertIsNone(ans_ws)
            self.assertEqual(row_ws.lint, "INCOMPLETE")

            (out_dir / "inc_case_draft.md").write_text("Partial draft text.\n", encoding="utf-8")
            (out_dir / "inc_case.pipeline.json").write_text(json.dumps({"disposition": "incomplete"}), encoding="utf-8")
            row_inc, ans_inc = eval_harness.draft_and_lint("inc_case", "core", "Q", out_dir, fake_args, resume=True)
            self.assertIsNone(ans_inc)
            self.assertEqual(row_inc.lint, "INCOMPLETE")

    def test_17_fixes_a_b_c_d_verifier_budget_currency_hops_and_commentary_pinpoints(self) -> None:
        import authority_index as ai

        # Fix A: DEFAULT_MAX_VERIFIER_CHARS exceeds expanded slice cap so large slices verify cleanly
        self.assertGreaterEqual(lp.DEFAULT_MAX_VERIFIER_CHARS, lp.DEFAULT_EXPANDED_SLICE_CHARS)

        # Fix B: _format_status_note emits strict operative prohibition for vacated/stayed authorities
        vac_note = lp._format_status_note([{
            "status": "vacated",
            "order_date": "2025-04-15",
            "citation": "Test Order",
            "summary": "Rule vacated.",
        }])
        self.assertIn("MANDATORY CURRENCY RULE", vac_note)
        self.assertIn("NOT in effect", vac_note)
        self.assertIn("SEVERITY: unsafe", vac_note)

        # Fix C: question-aware 1-hop expansion attaches relevant companions on large sections
        conn = sqlite3.connect(CORPUS_DIR / ".corpus_index.sqlite")
        try:
            r_prepaid = ai.expand_one_hop_multi(
                conn,
                ["12cfr:1005.18"],
                max_per_source=3,
                max_packet_chars=60000,
                question="Prepaid account fee disclosures, error resolution procedures, and limited liability rules",
                max_hop_delta_chars=150000,
                max_total_packet_chars=440000,
            )
            self.assertIn("12cfr:1005.11", r_prepaid["hop_added"])
            self.assertIn("12cfr:1005.6", r_prepaid["hop_added"])

            r_reprice = ai.expand_one_hop_multi(
                conn,
                ["12cfr:1026.9"],
                max_per_source=3,
                max_packet_chars=60000,
                question="Credit card APR increase advance notice and repricing limitations",
                max_hop_delta_chars=150000,
                max_total_packet_chars=440000,
            )
            self.assertIn("12cfr:1026.55", r_reprice["hop_added"])

            # Fix D: commentary pinpoint hierarchy lint catches Comment 11(a)-3 and Comment 11(b)-1
            row = conn.execute(
                "SELECT authority_id, heading, body FROM authorities WHERE authority_id = '12cfr:1026.11#supp-i'"
            ).fetchone()
            corpus_txt = f"### {row[0]} | {row[1]}\n{row[2]}"
            bad = parsers.check_commentary_hyphens(
                "See Comment 11(a)-3 and Comment 11(b)-1.", known_corpus_text=corpus_txt
            )
            self.assertEqual(len(bad), 2)
            self.assertIn("11(a)(3)-1", bad[0]["reason"])
            self.assertIn("11(b)(1)-1", bad[1]["reason"])

            good = parsers.check_commentary_hyphens(
                "See Comment 11(a)-1, Comment 11(a)(3)-1, and Comment 11(b)(1)-1.",
                known_corpus_text=corpus_txt,
            )
            self.assertEqual(good, [])
        finally:
            conn.close()

    def test_18_fixes_e_f_g_h_hop_wiring_reg_comm_split_review_retry_and_stage5_lookup(self) -> None:
        # 1. Fix E: Stage 2 wires same-part, question-relevant, non-redundant hop_added companions (C24),
        #    while skipping redundant-heading or cross-part hops (C25).
        def mock_c24(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.18"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Prepaid Disclosures",
                        "question": "Short-form and long-form fee disclosures.",
                        "sections": {"12cfr:1005.18": ["b"]},
                    }]
                }), meta
            return "VERDICT: CLEAN", meta

        res_c24 = lp.run_local_pipeline(
            "Prepaid account fee disclosures, unauthorized transfer consumer liability, and error resolution procedures",
            lp.ResilientEndpointPool(chat_fn=mock_c24),
            corpus_dir=CORPUS_DIR,
            embed_url="",
            preflight_only=True,
        )
        c24_prov_aids = {aid for p in res_c24["issue_provenance"] for aid in p["authority_ids"]}
        self.assertTrue(
            any(a.startswith("12cfr:1005.6") for a in c24_prov_aids),
            f"Expected 12cfr:1005.6 wired into C24 provenance, got {sorted(c24_prov_aids)}",
        )
        self.assertTrue(
            any(a.startswith("12cfr:1005.11") for a in c24_prov_aids),
            f"Expected 12cfr:1005.11 wired into C24 provenance, got {sorted(c24_prov_aids)}",
        )

        def mock_c25(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.31", "12cfr:1005.33"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [
                        {"title": "Remittance Disclosures", "question": "Receipt disclosures.", "sections": {"12cfr:1005.31": ["b"]}},
                        {"title": "Remittance Error Resolution", "question": "Error resolution.", "sections": {"12cfr:1005.33": ["c", "d"]}},
                    ]
                }), meta
            return "VERDICT: CLEAN", meta

        res_c25 = lp.run_local_pipeline(
            "Remittance transfer prepayment and receipt disclosures and error resolution procedures",
            lp.ResilientEndpointPool(chat_fn=mock_c25),
            corpus_dir=CORPUS_DIR,
            embed_url="",
            preflight_only=True,
        )
        c25_prov_aids = {aid for p in res_c25["issue_provenance"] for aid in p["authority_ids"]}
        self.assertFalse(any(a.startswith("12cfr:1005.11") for a in c25_prov_aids), "Redundant 1005.11 should not be wired when 1005.33 is selected")
        self.assertFalse(any(a.startswith("12cfr:1026.") for a in c25_prov_aids), "Cross-part 1026.* should not be wired for Part 1005")

        # 2. Fix F: Proactive reg+commentary split separates 12cfr:1026.9(c) primary text from heavy commentary
        def mock_c38(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1026.9"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Change in Terms Notice",
                        "question": "45-day advance notice for credit card APR increases.",
                        "sections": {"12cfr:1026.9": ["c"]},
                    }]
                }), meta
            return "VERDICT: CLEAN", meta

        res_c38 = lp.run_local_pipeline(
            "Credit card change-in-terms advance notice for APR increases",
            lp.ResilientEndpointPool(chat_fn=mock_c38),
            corpus_dir=CORPUS_DIR,
            embed_url="",
            preflight_only=True,
        )
        c38_slices = [p for p in res_c38["issue_provenance"] if p["issue_id"].startswith("issue_1")]
        self.assertGreaterEqual(len(c38_slices), 2, f"Expected proactive reg+commentary split, got {c38_slices}")
        self.assertTrue(all(p["slice_chars"] <= 55000 for p in c38_slices), f"Split slices exceeded 55K: {c38_slices}")
        self.assertEqual(res_c38["unreviewed_sections"], [])

        # 3. Fix G + Fix E (Stage 5 on-demand lookup): Stage 4 retries once on malformed NEEDS_FIX,
        #    and Stage 5 appends cited 12cfr:1005.34 on-demand from SQLite.
        seen_stages: list[str] = []
        stage5_verify_prompts: list[str] = []

        def mock_retry_and_s5(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            seen_stages.append(stage)
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.36"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Scheduled Transfer Cancellation",
                        "question": "Can a consumer cancel a transfer scheduled 5 business days ahead when calling 2 business days before?",
                        "sections": {"12cfr:1005.36": ["c"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return (
                    "Under 12 CFR § 1005.36(c), the cancellation request must be received at least three business days before the scheduled date.\n"
                    "Unlike the 30-minute rule in 12 CFR § 1005.34(a), § 1005.36(c) governs transfers scheduled at least three business days ahead."
                ), meta
            if stage == "review_issue_1":
                return "VERDICT: NEEDS_FIX", meta  # malformed (zero FINDING blocks) -> triggers 1 format retry
            if stage == "review_issue_1_format_retry":
                return "VERDICT: CLEAN", meta
            if stage == "stage5_spotter":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nCATEGORY: contradiction\nSEVERITY: unsafe\n"
                    "PARAGRAPHS: ¶2, ¶3\nPROBLEM: Check whether 12 CFR § 1005.34(a) overrides § 1005.36(c)."
                ), meta
            if stage.startswith("stage5_verify_"):
                stage5_verify_prompts.append(user)
                return "VERDICT: FALSE_ALARM\nREASON: 12 CFR § 1005.34(a) explicitly carves out § 1005.36(c).", meta
            return "VERDICT: CLEAN", meta

        res_g = lp.run_local_pipeline(
            "Scheduled remittance transfer cancellation 2 business days before transfer date",
            lp.ResilientEndpointPool(chat_fn=mock_retry_and_s5),
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertIn("review_issue_1_format_retry", seen_stages)
        self.assertEqual(res_g["disposition"], "ready_for_counsel")
        self.assertTrue(stage5_verify_prompts, "Expected Stage 5 verifier call")
        self.assertIn("### 12cfr:1005.34", stage5_verify_prompts[0])

        # 4. Fix H: _format_status_note distinguishes vacated amendments from pre-existing frameworks
        note = lp._format_status_note([{
            "status": "vacated",
            "order_date": "2025-04-15",
            "citation": "Test Order",
            "summary": "Amendment vacated.",
        }])
        self.assertIn("pre-existing statutory or regulatory mechanisms", note)

    def test_19_hardening_batch_parsers_lint_repairs_currency_and_export(self) -> None:
        import tempfile

        # P0-1: render_export prepends counsel-review header when not ready_for_counsel, leaves ready clean
        exp_ready = lp.render_export({"disposition": "ready_for_counsel", "memo_markdown": "## Clean\nBody."})
        self.assertEqual(exp_ready, "## Clean\nBody.\n")
        exp_warn = lp.render_export({
            "disposition": "needs_review",
            "memo_markdown": "## Draft\nBody.",
            "repairs": [{"accepted": False}],
            "lint_errors": [{"line": 1, "citation": "x", "reason": "y"}],
        })
        self.assertIn("**Disposition:** `needs_review`", exp_warn)
        self.assertIn("Open Review Repairs", exp_warn)
        self.assertIn("Citation Lint Flags", exp_warn)

        # P0-3: strip_think handles unclosed trailing <think>; **FINDING 1:** parses; mixed valid+malformed fails closed
        self.assertEqual(parsers.strip_think("VERDICT: CLEAN\n<think>unclosed reasoning"), "VERDICT: CLEAN")
        colon_inside = parsers.parse_review_findings(
            "VERDICT: NEEDS_FIX\n\n**FINDING 1:**\nSEVERITY: unsafe\nLINES: 2\nRULE: 12 CFR § 1005.17(b)\nPROBLEM: p\nFIX: f"
        )
        self.assertEqual(colon_inside["verdict"], "needs_fix")
        self.assertEqual(len(colon_inside["findings"]), 1)
        mixed_malformed = parsers.parse_review_findings(
            "VERDICT: NEEDS_FIX\n\n"
            "FINDING 1\nSEVERITY: minor\nLINES: 1\nRULE: r\nPROBLEM: p\nFIX: f\n\n"
            "FINDING 2\nSEVERITY: unsafe\nLINES: 2\nRULE: r\nPROBLEM: missing fix line"
        )
        self.assertEqual(mixed_malformed["verdict"], "indeterminate")

        # P0-4: apply_guarded_line_patch preserves indentation, rejects blank & duplicate lines
        indented_draft = "  - Original bullet under 12 CFR § 1005.17(b).\nLine 2."
        dh = hashlib.sha256(indented_draft.encode("utf-8")).hexdigest()
        ok_indent = parsers.apply_guarded_line_patch(
            indented_draft, dh, {1}, "LINE 1: - Fixed bullet under 12 CFR § 1005.17(b).", lambda _t: set()
        )
        self.assertTrue(ok_indent["accepted"])
        self.assertTrue(ok_indent["draft"].splitlines()[0].startswith("  - Fixed bullet"))
        bad_blank = parsers.apply_guarded_line_patch(
            indented_draft, dh, {1}, "LINE 1:   ", lambda _t: set()
        )
        self.assertFalse(bad_blank["accepted"])
        bad_dup = parsers.apply_guarded_line_patch(
            indented_draft, dh, {1}, "LINE 1: A\nLINE 1: B", lambda _t: set()
        )
        self.assertFalse(bad_dup["accepted"])

        # P0-5: Strict CFR paragraph_paths catches C38's nonexistent § 1026.55(c)(3) and § 1026.55(d)(2)(i)
        _, c38_lint = lp._lint_error_keys(
            "Under 12 CFR § 1026.55(c)(3) and 12 CFR § 1026.55(d)(2)(i), credit card rates apply.",
            CORPUS_DIR,
        )
        c38_cites = {e["citation"] for e in c38_lint}
        self.assertIn("12 CFR § 1026.55(c)(3)", c38_cites)
        self.assertIn("12 CFR § 1026.55(d)(2)(i)", c38_cites)

        # P0-5: Part-scoped commentary lint isolates Part 1005 vs Part 1026 section 11
        dual_corpus = (
            "### 12cfr:1005.11#supp-i | Supp I\n#### 11(a) Heading\n1. First.\n2. Second.\n3. Third.\n\n"
            "### 12cfr:1026.11#supp-i | Supp I\n#### 11(a) Heading\n1. Only one.\n"
        )
        part_hits = parsers.check_commentary_hyphens(
            "Under 12 CFR § 1026.11(a), see Comment 11(a)-3.", known_corpus_text=dual_corpus
        )
        self.assertEqual(len(part_hits), 1)

        # P0-5: Parsed-citation suppression does NOT suppress § 160 because § 1601 appears in corpus text
        _, short_sec_errs = lp._lint_error_keys(
            "See 15 U.S.C. § 160.", CORPUS_DIR, known_corpus_text="Reference to 15 U.S.C. § 1601(a)."
        )
        self.assertTrue(any("160" in e["citation"] for e in short_sec_errs))

        # P1-8: _matching_status_warnings respects subsection scoping + corrupt JSON returns error
        entries = [{"authority_id": "12cfr:1026.52", "subsection": "(b)", "status": "vacated", "summary": "x"}]
        self.assertEqual(len(lp._matching_status_warnings(["12cfr:1026.52(b)"], entries)), 1)
        self.assertEqual(len(lp._matching_status_warnings(["12cfr:1026.52#supp-i:b#part1"], entries)), 1)
        self.assertEqual(len(lp._matching_status_warnings(["12cfr:1026.52(a)"], entries)), 0)
        self.assertEqual(len(lp._matching_status_warnings(["12cfr:1026.52#supp-i:a"], entries)), 0)
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "authority_status.json").write_text("{broken json", encoding="utf-8")
            _, err = lp._load_authority_status(Path(td))
            self.assertIsNotNone(err)

        # P0-2 + P1-10: Unbound unsafe finding paired with bound finding still blocks ready_for_counsel,
        # repair prompt receives Client Facts, and Stage 6 banner shifts issue_provenance line offsets.
        repair_prompts: list[str] = []

        def mock_unbound_and_banner(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1026.52"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Penalty Fees",
                        "question": "Late fee safe harbors",
                        "sections": {"12cfr:1026.52": ["b"]},
                    }]
                }), meta
            if stage.startswith("draft_"):
                return "Under 12 CFR § 1026.52(b), pre-existing rules apply.\nLine two discusses fees.", meta
            if stage == "review_issue_1":
                return (
                    "VERDICT: NEEDS_FIX\n\n"
                    "FINDING 1\nSEVERITY: unsafe\nLINES: 1\nRULE: 12 CFR § 1026.52(b)\nPROBLEM: Clarify vacatur.\nFIX: Note vacatur.\n\n"
                    "FINDING 2\nSEVERITY: unsafe\nRULE: 12 CFR § 1026.52(b)\nPROBLEM: Unbound issue.\nFIX: Add discussion."
                ), meta
            if stage == "repair_issue_1":
                repair_prompts.append(user)
                return "LINE 1: Under 12 CFR § 1026.52(b), the 2024 rule was vacated and pre-existing rules apply.", meta
            return "VERDICT: CLEAN", meta

        res_ub = lp.run_local_pipeline(
            "Credit card late fee safe harbor under 12 CFR 1026.52(b)",
            lp.ResilientEndpointPool(chat_fn=mock_unbound_and_banner),
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertEqual(res_ub["disposition"], "needs_review")
        self.assertTrue(repair_prompts and "Client Facts:" in repair_prompts[0])
        self.assertTrue(repair_prompts and "MANDATORY CURRENCY RULE" in repair_prompts[0])
        # Provenance start_line must match the actual `## Penalty Fees` line after the currency banner
        memo_lines = res_ub["memo_markdown"].splitlines()
        prov0 = res_ub["issue_provenance"][0]
        self.assertEqual(memo_lines[prov0["start_line"] - 1], "## Penalty Fees")
        # Both the unbound rejection record and the accepted bound repair must be recorded
        self.assertTrue(any(not r["accepted"] and "LINES" in r["reason"] for r in res_ub["repairs"]))
        self.assertTrue(any(r["accepted"] and r["verified"] for r in res_ub["repairs"]))

    def test_20_pointed_verify_abbrev_hops_loop_retry_and_c38_lint_fixtures(self) -> None:
        import authority_index as ai

        # 1. Abbreviation expansion hash map lets "APR" match § 1026.55 heading (>= 2) and wires it in C38 preflight
        rel_apr = ai.hop_heading_relevance(
            "We want to raise the APR on existing credit card balances.",
            "§ 1026.55 Limitations on increasing annual percentage rates, fees, and charges.",
        )
        self.assertGreaterEqual(rel_apr, 2)

        def mock_c38_apr(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1026.9"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Change-in-Terms Notice",
                        "question": "45-day notice for credit card APR increases.",
                        "sections": {"12cfr:1026.9": ["c"]},
                    }]
                }), meta
            return "VERDICT: CLEAN", meta

        res_c38_pf = lp.run_local_pipeline(
            "Our bank wants to raise the APR on existing credit card balances with 45 days notice.",
            lp.ResilientEndpointPool(chat_fn=mock_c38_apr),
            corpus_dir=CORPUS_DIR,
            embed_url="",
            preflight_only=True,
        )
        c38_aids = {aid for p in res_c38_pf["issue_provenance"] for aid in p["authority_ids"]}
        self.assertTrue(
            any(a.startswith("12cfr:1026.55") for a in c38_aids),
            f"Expected 12cfr:1026.55 wired via APR abbreviation expansion, got {sorted(c38_aids)}",
        )

        # 2. detect_draft_truncation_or_loop catches length, 4+ repeated lines, mid-sentence & mid-citation cutoffs
        self.assertTrue(parsers.detect_draft_truncation_or_loop("Complete sentence.", "length")[0])
        self.assertTrue(parsers.detect_draft_truncation_or_loop("   ", "stop")[0])
        loop_txt = "\n".join(["- Repeated compliance bullet about 12 CFR § 1026.9(c)(2)."] * 4)
        self.assertTrue(parsers.detect_draft_truncation_or_loop(loop_txt, "stop")[0])
        self.assertTrue(parsers.detect_draft_truncation_or_loop("Under 12 CFR § 1005.18(b), fees apply. Outside the", "stop")[0])
        self.assertTrue(parsers.detect_draft_truncation_or_loop("See the notice requirements under 12 CFR § 1026.", "stop")[0])
        self.assertEqual(
            parsers.detect_draft_truncation_or_loop(
                "Under 12 CFR § 1005.17(b)(1), opt-in consent is required before charging ATM or one-time debit overdraft fees.",
                "stop",
            ),
            (False, None),
        )

        # 3. Stage 3 retries ONLY the broken sub-issue AND Stage 4 verify_repair uses pointed VERIFY_REPAIR_SYSTEM (low/2048)
        captured_calls: list[dict[str, Any]] = []

        def mock_retry_and_pointed_verify(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            captured_calls.append({"stage": stage, "system": system, "user": user, **kwargs})
            meta = {"finish_reason": "stop", "model": "mock-local"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In",
                        "question": "Opt-in rules",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return "Under 12 CFR § 1005.17(b)(1), fees apply. Outside the", meta
            if stage == "draft_issue_1_retry":
                return (
                    "Under 12 CFR § 1005.17(b)(1), affirmative consent is required.\n"
                    "Confirmation must be provided under 12 CFR § 1005.17(b)(1)(iv)."
                ), meta
            if stage == "review_issue_1":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 2\n"
                    "RULE: 12 CFR § 1005.17(b)(1)(iv)\nPROBLEM: Specify written/electronic form.\n"
                    "FIX: State written or electronic confirmation."
                ), meta
            if stage == "repair_issue_1":
                return "LINE 2: Written or electronic confirmation of consent must be provided under 12 CFR § 1005.17(b)(1)(iv).", meta
            if stage == "verify_repair_issue_1":
                return "VERDICT: CLEAN", meta
            return "VERDICT: CLEAN", meta

        res_pv = lp.run_local_pipeline(
            "Overdraft opt-in consent",
            lp.ResilientEndpointPool(chat_fn=mock_retry_and_pointed_verify),
            corpus_dir=CORPUS_DIR,
            embed_url="",
        )
        self.assertEqual(res_pv["disposition"], "ready_for_counsel")
        retry_call = next((c for c in captured_calls if c["stage"] == "draft_issue_1_retry"), None)
        self.assertIsNotNone(retry_call, "Expected Stage 3 retry on truncated draft")
        self.assertEqual(retry_call["reasoning_effort"], "low")
        verify_call = next((c for c in captured_calls if c["stage"] == "verify_repair_issue_1"), None)
        self.assertIsNotNone(verify_call, "Expected pointed verify_repair call")
        self.assertEqual(verify_call["system"], lp.VERIFY_REPAIR_SYSTEM)
        self.assertEqual(verify_call["max_tokens"], 4096)
        self.assertEqual(verify_call["reasoning_effort"], "medium")
        self.assertIn("Edited Lines (Before -> After):", verify_call["user"])
        self.assertIn("Targeted Findings:", verify_call["user"])

        # 4. Priority 5 offline strict-lint fixtures (valid vs invalid § 1026.55 pinpoints + Reg T corpus gap)
        _, bad_55 = lp._lint_error_keys(
            "Under 12 CFR § 1026.55(c)(3), 12 CFR § 1026.55(d)(2)(i), and 12 CFR part 220.",
            CORPUS_DIR,
        )
        bad_55_cites = {e["citation"] for e in bad_55}
        self.assertIn("12 CFR § 1026.55(c)(3)", bad_55_cites)
        self.assertIn("12 CFR § 1026.55(d)(2)(i)", bad_55_cites)
        self.assertTrue(any("220" in c for c in bad_55_cites))

        _, good_55 = lp._lint_error_keys(
            "Under 12 CFR § 1026.55(b)(1), 12 CFR § 1026.55(c)(1), and 12 CFR § 1026.55(d)(1), rate limits apply.",
            CORPUS_DIR,
        )
        self.assertEqual(good_55, [])

        # 5. authority_status.json threshold wording fix ("fewer than 1 million", not "<=1 million")
        status_txt = (CORPUS_DIR / "authority_status.json").read_text(encoding="utf-8")
        self.assertIn("fewer than 1 million", status_txt)
        self.assertNotIn("<=1 million", status_txt)

    def test_21_safety_breakthrough_fixes_and_positive_controls(self):
        """Regression suite for the 5-Fix Safety Breakthrough batch + positive controls."""
        # 1. Fix 1: Pointed repair verifier 7-check prompt + AFTER line token parser
        for needle in (
            "Actor and scope",
            "Triggers and prerequisites",
            "Required actions and fields",
            "Deadlines and sequencing",
            "Exceptions and carve-outs",
            "Previously correct qualifications",
            "Legal currency warnings",
            "plain integer line numbers ONLY",
        ):
            self.assertIn(needle, lp.VERIFY_REPAIR_SYSTEM)

        ok_after = parsers.parse_review_findings(
            "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: LINE 9 (AFTER), LINE 12 (AFTER)\n"
            "RULE: 12 CFR § 1026.9(g)\nPROBLEM: Dropped second notice.\nFIX: Restore second notice."
        )
        self.assertEqual(ok_after["verdict"], "needs_fix")
        self.assertEqual(ok_after["findings"][0]["lines"], [9, 12])

        bad_before = parsers.parse_review_findings(
            "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: LINE 9 (BEFORE)\n"
            "RULE: 12 CFR § 1026.9(g)\nPROBLEM: Flagged BEFORE line.\nFIX: N/A."
        )
        self.assertEqual(bad_before["verdict"], "indeterminate")

        bad_prose = parsers.parse_review_findings(
            "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 1 (not line 2)\n"
            "RULE: 12 CFR § 1005.17\nPROBLEM: Malformed.\nFIX: Fix."
        )
        self.assertEqual(bad_prose["verdict"], "indeterminate")

        # 2. Fix 2: Specialized-subpart definition precedence + Subpart A positive control
        conn = sqlite3.connect(CORPUS_DIR / ".corpus_index.sqlite")
        try:
            b_remit = lp.ai.load_authority_bundle(conn, "12cfr:1005.33")
            self.assertIsNotNone(b_remit)
            sl_remit = parsers.slice_issue_packet(
                conn,
                {"12cfr:1005.33": ["c"]},
                {"12cfr:1005.33": b_remit},
                max_chars=40000,
            )
            self.assertIn("Specialized subpart definition", sl_remit["text"])
            self.assertIn("12cfr:1005.30", sl_remit["text"])
            self.assertIn("Business day", sl_remit["text"])
            # Colliding general 1005.2(d) Business day must be excluded when 1005.30(b) governs
            self.assertNotIn("(d) *Business day*", sl_remit["text"])
            self.assertNotIn("(d) Business day", sl_remit["text"])

            # Positive control: Subpart A section keeps general 1005.2 definitions intact
            b_sub_a = lp.ai.load_authority_bundle(conn, "12cfr:1005.17")
            self.assertIsNotNone(b_sub_a)
            sl_sub_a = parsers.slice_issue_packet(
                conn,
                {"12cfr:1005.17": ["b"]},
                {"12cfr:1005.17": b_sub_a},
                max_chars=40000,
            )
            self.assertIn("12cfr:1005.2", sl_sub_a["text"])
            self.assertNotIn("Specialized subpart definition", sl_sub_a["text"])
        finally:
            conn.close()

        # 3. Fix 2 prompts: DRAFT-17 & REVIEW-21 operational rules + length cap
        draft_txt = (ROOT / "prompts" / "DRAFT-17.md").read_text(encoding="utf-8")
        review_txt = (ROOT / "prompts" / "REVIEW-21.md").read_text(encoding="utf-8")
        spotter_txt = (ROOT / "prompts" / "CONTRADICTION-23.md").read_text(encoding="utf-8")
        self.assertLess(len(draft_txt), 2800)
        self.assertIn("Governing rule & applicability", draft_txt)
        self.assertIn("Mandatory operational prerequisites", draft_txt)
        self.assertIn("Definition precedence", draft_txt)
        self.assertIn("Mandatory operational prerequisites (no bare-citation stubs)", review_txt)
        self.assertIn("at most 6", spotter_txt)

        # 4. Fix 3: build_verifier_slice deduplication & commentary-preserving split
        shared_primary = "### 12cfr:1026.9(g) | Increase in rates due to delinquency\n" + ("P" * 2000)
        comm_a = "### 12cfr:1026.9#supp-i:g#part1 | Commentary Part 1\n" + ("A" * 5000)
        comm_b = "### 12cfr:1026.9#supp-i:g#part2 | Commentary Part 2\n" + ("B" * 5000)
        memo_split = "## Sec 1\n\nParagraph one claims no second notice is required.\n\n## Sec 2\n\nParagraph two cites 45-day notice."
        prov_split = [
            {"issue_id": "i1", "start_line": 1, "end_line": 3, "authority_ids": ["12cfr:1026.9(g)", "12cfr:1026.9#supp-i:g#part1"]},
            {"issue_id": "i2", "start_line": 5, "end_line": 7, "authority_ids": ["12cfr:1026.9(g)", "12cfr:1026.9#supp-i:g#part2"]},
        ]
        slices_by_id = {
            "i1": f"{shared_primary}\n\n{comm_a}",
            "i2": f"{shared_primary}\n\n{comm_b}",
        }
        vs = parsers.build_verifier_slice(
            memo_split,
            {"paragraphs": [2, 4], "problem": "Conflict over second notice requirement"},
            {},
            max_chars=9000,
            issue_provenance=prov_split,
            issue_slices_by_id=slices_by_id,
        )
        self.assertEqual(vs["status"], "split")
        self.assertEqual(len(vs["slices"]), 2)
        for sv in vs["slices"]:
            self.assertLessEqual(sv["chars"], 9000)
            self.assertIn("12cfr:1026.9(g)", sv["rule_excerpt"])
        self.assertIn("Commentary Part 1", vs["slices"][0]["rule_excerpt"])
        self.assertIn("Commentary Part 2", vs["slices"][1]["rule_excerpt"])

        # 5. Fix 4: Readiness gate blockers + save_stages_dir checkpointing
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            ckpt_dir = Path(td) / "stages"

            def mock_clean_with_ckpt(stage, system, user, **kwargs):
                meta = {"finish_reason": "stop"}
                if stage == "select_authorities":
                    return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
                if stage == "split":
                    return json.dumps({
                        "issues": [{
                            "title": "Overdraft Opt-In",
                            "question": "Opt-in rules",
                            "sections": {"12cfr:1005.17": ["b"]},
                        }]
                    }), meta
                if stage == "draft_issue_1":
                    return "Under 12 CFR § 1005.17(b)(1), affirmative consent is required before charging overdraft fees.", meta
                return "VERDICT: CLEAN", meta

            res_clean = lp.run_local_pipeline(
                "Overdraft opt-in consent",
                lp.ResilientEndpointPool(chat_fn=mock_clean_with_ckpt),
                corpus_dir=CORPUS_DIR,
                embed_url="",
                save_stages_dir=ckpt_dir,
            )
            self.assertEqual(res_clean["disposition"], "ready_for_counsel")
            self.assertEqual(res_clean["readiness_blockers"], [])
            self.assertTrue((ckpt_dir / "stage2_slices.json").exists())
            self.assertTrue((ckpt_dir / "stage3_drafts.json").exists())
            s2_data = json.loads((ckpt_dir / "stage2_slices.json").read_text(encoding="utf-8"))
            s3_data = json.loads((ckpt_dir / "stage3_drafts.json").read_text(encoding="utf-8"))
            self.assertEqual(len(s2_data["issue_slices"]), 1)
            self.assertEqual(len(s3_data["issue_drafts"]), 1)

            # Indeterminate Stage 5 candidate blocks ready_for_counsel with explicit readiness_blockers
            def mock_s5_indeterminate(stage, system, user, **kwargs):
                meta = {"finish_reason": "stop"}
                if stage == "select_authorities":
                    return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
                if stage == "split":
                    return json.dumps({
                        "issues": [{
                            "title": "Overdraft Opt-In",
                            "question": "Opt-in rules",
                            "sections": {"12cfr:1005.17": ["b"]},
                        }]
                    }), meta
                if stage == "draft_issue_1":
                    return "Under 12 CFR § 1005.17(b)(1), affirmative consent is required.\nConfirmation is required.", meta
                if stage == "stage5_spotter":
                    return "VERDICT: NEEDS_FIX\n\nFINDING\nPARAGRAPHS: ¶1, ¶2\nPROBLEM: Potential conflict.", meta
                if stage.startswith("stage5_verify_"):
                    return "Not sure whether this is a conflict.", meta
                return "VERDICT: CLEAN", meta

            res_s5 = lp.run_local_pipeline(
                "Overdraft opt-in consent",
                lp.ResilientEndpointPool(chat_fn=mock_s5_indeterminate),
                corpus_dir=CORPUS_DIR,
                embed_url="",
            )
            self.assertEqual(res_s5["disposition"], "needs_review")
            self.assertTrue(
                any("stage5_indeterminate_candidate" in b for b in res_s5["readiness_blockers"])
            )

    def test_22_safety_v2_routing_omissions_coverage_and_guards(self) -> None:
        """Regression suite for the 5-item Safety V2 batch (positive & negative controls)."""
        conn = sqlite3.connect(CORPUS_DIR / ".corpus_index.sqlite")
        try:
            # 1a. C38 routing: 12cfr:1026.9(c) attaches cross-referenced 12cfr:1026.9(g) even with include_other_siblings=False
            b_9 = lp.ai.load_authority_bundle(conn, "12cfr:1026.9")
            sl_9c = parsers.slice_issue_packet(
                conn,
                {"12cfr:1026.9": ["c"]},
                {"12cfr:1026.9": b_9},
                max_chars=110000,
                include_other_siblings=False,
                include_commentary=False,
            )
            self.assertIn("12cfr:1026.9(g)", sl_9c["authority_ids"])
            self.assertIn("after the occurrence of the events", sl_9c["text"])
            g_rec = next(r for r in sl_9c["evidence_records"] if r["authority_id"] == "12cfr:1026.9(g)")
            self.assertEqual(g_rec.get("attached_via"), "same_section_xref")

            # 1b. C25 narrowing: 12cfr:1005.30(e) preserves nested (2) Exclusions from coverage ($15 threshold)
            b_33 = lp.ai.load_authority_bundle(conn, "12cfr:1005.33")
            sl_33 = parsers.slice_issue_packet(
                conn,
                {"12cfr:1005.33": ["a"]},
                {"12cfr:1005.33": b_33},
                max_chars=40000,
            )
            self.assertIn("Exclusions from coverage", sl_33["text"])
            self.assertIn("$15", sl_33["text"])

            # 2a. Deterministic citation-only repair: accepts C39 52(a)(1)-5 -> 52(a)(2)-5 (security deposits),
            #     rejects unrelated valid citation 52(a)(2)-1 (negative control).
            b_52 = lp.ai.load_authority_bundle(conn, "12cfr:1026.52")
            sl_52 = parsers.slice_issue_packet(
                conn,
                {"12cfr:1026.52": ["a"]},
                {"12cfr:1026.52": b_52},
                max_chars=60000,
            )
            orig_line = "Security deposits used to secure a credit card account are excluded from the fee cap (comment 52(a)(1)-5)."
            good_repl = "Security deposits used to secure a credit card account are excluded from the fee cap (comment 52(a)(2)-5)."
            bad_topic_repl = "Security deposits used to secure a credit card account are excluded from the fee cap (comment 52(a)(2)-1)."
            self.assertTrue(
                lp._is_deterministic_citation_only_repair(
                    [{"line": 1, "original": orig_line, "replacement": good_repl}],
                    sl_52["text"],
                    CORPUS_DIR,
                )
            )
            self.assertFalse(
                lp._is_deterministic_citation_only_repair(
                    [{"line": 1, "original": orig_line, "replacement": bad_topic_repl}],
                    sl_52["text"],
                    CORPUS_DIR,
                )
            )
        finally:
            conn.close()

        # 2b. No-op edit filtering in apply_guarded_line_patch
        noop_draft = "Line 1 stays identical under 12 CFR § 1005.17(b)."
        noop_hash = hashlib.sha256(noop_draft.encode("utf-8")).hexdigest()
        noop_res = parsers.apply_guarded_line_patch(
            noop_draft, noop_hash, {1}, f"LINE 1: {noop_draft}", lambda _t: set()
        )
        self.assertFalse(noop_res["accepted"])
        self.assertIn("no-op", noop_res["reason"])

        # 2c. Currency guard blocks vacated carve-out and bare $8 / safe harbor operative assertions, allows vacated-notice prose
        vac_warns = [{"authority_id": "12cfr:1026.52", "subsection": "(b)", "status": "vacated", "summary": "Vacated."}]
        for bad_txt in (
            "The pre-existing smaller-issuer carve-out remains operative under § 1026.52(b).",
            "The $8 late-fee safe harbor is operative.",
            "The $8 late-fee safe harbor remains in effect.",
        ):
            self.assertIsNotNone(lp._check_repair_currency_guard([bad_txt], vac_warns), bad_txt)
        for ok_txt in (
            "Under 12 CFR § 1026.52(b), the 2024 rule was vacated and pre-existing rules apply.",
            "The pre-existing framework pre-dating the 2024 rule remains operative.",
        ):
            self.assertIsNone(lp._check_repair_currency_guard([ok_txt], vac_warns), ok_txt)

        # 3a. Memo-wide coverage map strips redundant answered local disclaimers while preserving unavailable/vacated warnings
        drafts_cov = [
            {
                "issue_id": "issue_1",
                "authority_ids": ["12cfr:1005.18"],
                "draft": (
                    "Prepaid fees are governed by 12 CFR § 1005.18(b).\n"
                    "Error resolution under 12 CFR § 1005.11 is not in the supplied excerpt and not answered here.\n"
                    "State licensing under 12 CFR § 9999.1 is not in the supplied excerpt and not answered here.\n"
                    "Late fee caps under 12 CFR § 1026.52(b) are not in the supplied excerpt and not answered here."
                ),
            },
            {
                "issue_id": "issue_2",
                "authority_ids": ["12cfr:1005.11"],
                "draft": "Under 12 CFR § 1005.11(c), the institution must investigate within 10 business days.",
            },
        ]
        recon = parsers.reconcile_scope_disclaimers_with_coverage_map(
            drafts_cov,
            authority_status_warnings=vac_warns,
        )
        self.assertEqual(len(recon["removed_disclaimers"]), 1)
        self.assertEqual(recon["removed_disclaimers"][0]["sections"], ["1005.11"])
        self.assertNotIn("1005.11 is not in the supplied excerpt", drafts_cov[0]["draft"])
        self.assertIn("9999.1", drafts_cov[0]["draft"])
        self.assertIn("1026.52(b)", drafts_cov[0]["draft"])

        # 3b. Same-subsection grouper catches C24-style opposite rules on 12 CFR § 1005.18(b)(2)(ix)(B)
        memo_contra = (
            "## Section 1\n\n"
            "Under 12 CFR § 1005.18(b)(2)(ix)(B), if only one additional fee type qualifies, the issuer must disclose that one fee type.\n\n"
            "## Section 2\n\n"
            "Under 12 CFR § 1005.18(b)(2)(ix)(B), if fewer than two fee types qualify, no disclosure is required."
        )
        prov_contra = [
            {"issue_id": "i1", "start_line": 1, "end_line": 3, "authority_ids": ["12cfr:1005.18(b)"]},
            {"issue_id": "i2", "start_line": 5, "end_line": 7, "authority_ids": ["12cfr:1005.18(b)"]},
        ]
        pairs = parsers.group_same_subsection_paragraphs(memo_contra, prov_contra)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["subsection"], "1005.18(b)(2)(ix)(b)")
        self.assertEqual(pairs[0]["paragraphs"], [2, 4])

        # 4 & 5. Stage 4.5 OMISSION-25 INSERT_AFTER + verified insertion & unresolved_omissions readiness blocker
        om_ok = parsers.parse_omission_findings(
            "VERDICT: MISSING_OBLIGATIONS\n\nOMISSION\nRULE: 12 CFR § 1005.17(b)(1)(iv)\n"
            "INSERT_AFTER: 1\nMISSING_ELEMENT: Written or electronic confirmation\n"
            "ADD_TEXT: Written or electronic confirmation of consent must be provided under 12 CFR § 1005.17(b)(1)(iv)."
        )
        self.assertEqual(om_ok["verdict"], "missing_obligations")
        self.assertEqual(om_ok["omissions"][0]["insert_after"], 1)

        def mock_omission_e2e(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In",
                        "question": "Opt-in prerequisites",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return "Under 12 CFR § 1005.17(b)(1), affirmative consent is required before charging overdraft fees.", meta
            if stage == "omission_issue_1":
                return (
                    "VERDICT: MISSING_OBLIGATIONS\n\nOMISSION\nRULE: 12 CFR § 1005.17(b)(1)(iv)\n"
                    "INSERT_AFTER: 1\nMISSING_ELEMENT: Written or electronic confirmation\n"
                    "ADD_TEXT: Written or electronic confirmation of consent must be provided under 12 CFR § 1005.17(b)(1)(iv)."
                ), meta
            return "VERDICT: CLEAN", meta

        res_om = lp.run_local_pipeline(
            "Overdraft opt-in prerequisites",
            lp.ResilientEndpointPool(chat_fn=mock_omission_e2e),
            corpus_dir=CORPUS_DIR,
            embed_url="",
            enable_omission_check=True,
        )
        self.assertEqual(res_om["disposition"], "ready_for_counsel")
        self.assertIn("Written or electronic confirmation", res_om["memo_markdown"])
        self.assertTrue(any(r.get("repair_type") == "omission_insertion" and r["accepted"] for r in res_om["repairs"]))

        # Negative control: failed omission verification triggers unresolved_omissions readiness blocker
        def mock_omission_fail(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            if stage == "verify_omission_issue_1":
                return (
                    "VERDICT: NEEDS_FIX\n\nFINDING\nSEVERITY: unsafe\nLINES: 2\n"
                    "RULE: 12 CFR § 1005.17(b)(1)(iv)\nPROBLEM: Unsupported text.\nFIX: Fix."
                ), {"finish_reason": "stop"}
            return mock_omission_e2e(stage, system, user, **kwargs)

        res_om_fail = lp.run_local_pipeline(
            "Overdraft opt-in prerequisites",
            lp.ResilientEndpointPool(chat_fn=mock_omission_fail),
            corpus_dir=CORPUS_DIR,
            embed_url="",
            enable_omission_check=True,
        )
        self.assertEqual(res_om_fail["disposition"], "needs_review")
        self.assertIn("unresolved_omissions:issue_1", res_om_fail["readiness_blockers"])

    def test_23_phase2_verifier_scoping_omission_dedup_and_unsafe_only_review(self) -> None:
        """Offline verification for Phase 2 runtime cuts: verifier scoping, Stage 4.5 dedup, unsafe-only REVIEW-21."""
        # 1. _scope_verifier_excerpt narrows oversized multi-block slices to primary + cited + definitions blocks
        blk_primary = "### 12cfr:1005.34(a) | Cancellation\n" + ("P" * 10000)
        blk_cited = "### 12cfr:1005.36(c) | Scheduled transfers\n" + ("S" * 8000)
        blk_defs = "### 12cfr:1005.30 | Remittance transfer definitions\n" + ("D" * 6000)
        blk_unrelated_1 = "### 12cfr:1005.31(b) | Disclosures\n" + ("U" * 12000)
        blk_unrelated_2 = "### 12cfr:1005.33(c) | Error resolution\n" + ("X" * 12000)
        big_slice = "\n\n".join([blk_primary, blk_cited, blk_defs, blk_unrelated_1, blk_unrelated_2])

        scoped = lp._scope_verifier_excerpt(
            big_slice,
            ["Under 12 CFR § 1005.36(c), cancellation requires three business days."],
            assigned_aids=["12cfr:1005.34(a)"],
            max_chars=24000,
        )
        self.assertLess(len(scoped), len(big_slice))
        self.assertIn("12cfr:1005.34(a)", scoped)
        self.assertIn("12cfr:1005.36(c)", scoped)
        self.assertIn("12cfr:1005.30", scoped)
        self.assertNotIn("12cfr:1005.31(b)", scoped)
        self.assertNotIn("12cfr:1005.33(c)", scoped)

        # Small slice (<= max_chars) is returned unchanged
        small_slice = blk_primary + "\n\n" + blk_cited
        self.assertEqual(
            lp._scope_verifier_excerpt(small_slice, ["§ 1005.34(a)"], max_chars=24000),
            small_slice,
        )

        # 2. Stage 4.5 deduplicates identical-rule OMISSION blocks before verification
        def mock_dup_omissions(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            meta = {"finish_reason": "stop"}
            if stage == "select_authorities":
                return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
            if stage == "split":
                return json.dumps({
                    "issues": [{
                        "title": "Overdraft Opt-In",
                        "question": "Opt-in prerequisites",
                        "sections": {"12cfr:1005.17": ["b"]},
                    }]
                }), meta
            if stage == "draft_issue_1":
                return "Under 12 CFR § 1005.17(b)(1), affirmative consent is required before charging overdraft fees.", meta
            if stage == "omission_issue_1":
                return (
                    "VERDICT: MISSING_OBLIGATIONS\n\n"
                    "OMISSION\nRULE: 12 CFR § 1005.17(b)(1)(iv)\nINSERT_AFTER: 1\n"
                    "MISSING_ELEMENT: Confirmation first\n"
                    "ADD_TEXT: - Written or electronic confirmation of consent must be provided under 12 CFR § 1005.17(b)(1)(iv).\n\n"
                    "OMISSION\nRULE: 12 CFR § 1005.17(b)(1)(iv)\nINSERT_AFTER: 1\n"
                    "MISSING_ELEMENT: Duplicate confirmation\n"
                    "ADD_TEXT: - Duplicate confirmation under 12 CFR § 1005.17(b)(1)(iv)."
                ), meta
            return "VERDICT: CLEAN", meta

        res_dup = lp.run_local_pipeline(
            "Overdraft opt-in prerequisites",
            lp.ResilientEndpointPool(chat_fn=mock_dup_omissions),
            corpus_dir=CORPUS_DIR,
            embed_url="",
            enable_omission_check=True,
        )
        om_repairs = [r for r in res_dup["repairs"] if r.get("repair_type") == "omission_insertion"]
        self.assertEqual(len(om_repairs), 1)
        self.assertNotIn("Duplicate confirmation", res_dup["memo_markdown"])

        # 3. REVIEW-21 is unsafe-only and includes sentence-compression check
        rev_txt = (PROMPTS_DIR / "REVIEW-21.md").read_text(encoding="utf-8")
        self.assertIn("Do NOT emit `minor`", rev_txt)
        self.assertIn("sentence-compression", rev_txt)

    def test_24_pool_probe_dotenv_and_sticky_affinity(self) -> None:
        import io
        import os
        import tempfile
        import urllib.error
        from unittest import mock

        # 1. _load_dotenv_key reads .env fallback without overriding explicit env var
        with tempfile.TemporaryDirectory() as tmp:
            env_dir = Path(tmp)
            (env_dir / ".env").write_text("# comment\nTEST_POOL_KEY='from-dotenv'\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("TEST_POOL_KEY", None)
                self.assertEqual(lp._load_dotenv_key("TEST_POOL_KEY", [env_dir]), "from-dotenv")
            with mock.patch.dict(os.environ, {"TEST_POOL_KEY": "from-env"}, clear=False):
                self.assertEqual(lp._load_dotenv_key("TEST_POOL_KEY", [env_dir]), "from-env")

        # 2. probe_endpoints drops 401 endpoints and logs warning with effective slot count
        pool = lp.ResilientEndpointPool([
            {"name": "speedy", "base_url": "http://good.local:8080/v1", "slots": 4, "api_key": None, "timeout": 30},
            {"name": "m", "base_url": "http://auth.local:8081/v1", "slots": 6, "api_key": None, "timeout": 30},
        ])
        logs: list[str] = []

        def fake_urlopen(req, timeout=10):
            if "auth.local" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)
            return io.BytesIO(b'{"data": [{"id": "neutrino-2"}]}')

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = pool.probe_endpoints(drop_unhealthy=True, log_fn=logs.append)
        self.assertEqual(res["total_slots"], 4)
        self.assertEqual([e["name"] for e in pool.endpoints], ["speedy"])
        self.assertEqual(len(pool.dropped_endpoints), 1)
        self.assertEqual(pool.dropped_endpoints[0]["name"], "m")
        self.assertTrue(any("SKIP m" in ln and "401" in ln for ln in logs))
        self.assertTrue(any("effective capacity is 4 slot(s)" in ln for ln in logs))

        # 3. Per-server API keys resolve independently in from_models_yaml
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / ".env").write_text(
                "M_API_KEY=key-for-m\nCUSTOM_Q_KEY=key-for-q\nFERMION_API_KEY=shared-fallback\n",
                encoding="utf-8",
            )
            myaml = tdir / "models.yaml"
            myaml.write_text(
                "endpoints:\n"
                "  speedy:\n"
                "    base_url: http://s1:8080/v1\n"
                "    slots: 4\n"
                "    api_key: direct-speedy-key\n"
                "  m:\n"
                "    base_url: http://s2:8081/v1\n"
                "    slots: 6\n"
                "  q:\n"
                "    base_url: http://s2:8080/v1\n"
                "    slots: 6\n"
                "    api_key_env: CUSTOM_Q_KEY\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=False):
                for k in ("SPEEDY_API_KEY", "M_API_KEY", "Q_API_KEY", "CUSTOM_Q_KEY", "FERMION_API_KEY"):
                    os.environ.pop(k, None)
                ypool = lp.ResilientEndpointPool.from_models_yaml(myaml)
            keys_by_name = {e["name"]: e["api_key"] for e in ypool.endpoints}
            self.assertEqual(keys_by_name["speedy"], "direct-speedy-key")
            self.assertEqual(keys_by_name["m"], "key-for-m")
            self.assertEqual(keys_by_name["q"], "key-for-q")

        # 4. _ordered_candidates pins affinity_key consistently and keeps fallbacks for work-stealing
        aff_pool = lp.ResilientEndpointPool([
            {"name": "speedy", "base_url": "http://s1:8080/v1", "slots": 4, "api_key": None, "timeout": 30},
            {"name": "m", "base_url": "http://s2:8081/v1", "slots": 6, "api_key": None, "timeout": 30},
        ])
        c1 = [e["name"] for e in aff_pool._ordered_candidates(set(), affinity_key="case_C24")]
        c2 = [e["name"] for e in aff_pool._ordered_candidates(set(), affinity_key="case_C24")]
        self.assertEqual(c1, c2)
        self.assertEqual(set(c1), {"speedy", "m"})

    def test_25_phase2_safety_regression_guards(self):
        # 1. P0.4 currency guard allows surviving-mechanics statements while blocking vacated $8/2024/carve-out claims
        warns = [{"authority_id": "12cfr:1026.52(b)", "status": "vacated", "summary": "2024 $8 late fee rule vacated"}]
        allowed_surviving = [
            "The pre-existing safe-harbor mechanics remain operative under § 1026.52(b)(1)(ii).",
            "Safe-harbor mechanics and the 3% charge-card delinquency safe harbor remain operative.",
            "The charge-card safe harbor (notwithstanding the late-fee limitation) remains operative.",
            "The pre-existing CPI-adjusted safe-harbor threshold remains operative.",
            "The $8 cap was vacated with the 2024 rule; the pre-existing CPI-adjusted mechanics remain operative.",
        ]
        for txt in allowed_surviving:
            self.assertIsNone(lp._check_repair_currency_guard([txt], warns), f"Should allow: {txt}")

        blocked_vacated = [
            "The $8 safe harbor remains operative for larger card issuers.",
            "The 2024 final rule remains in effect for late fees.",
            "The smaller-issuer carve-out continues to apply to accounts under 1 million.",
            "The safe-harbor cap remains operative at $8.",
        ]
        for txt in blocked_vacated:
            self.assertIsNotNone(lp._check_repair_currency_guard([txt], warns), f"Should block: {txt}")

        # 2. P0.2 group_summary_override_paragraphs pairs cross-section Model Form A-3 summary vs Appendix A-7(b) override
        memo = (
            "## Issue 3: Account History Alternative\n"
            "When a financial institution uses the § 1005.18(c)(1) periodic-statement alternative, it must provide "
            "the modified error-resolution notice in Appendix A-7(b) instead of Model Form A-3.\n\n"
            "## Issue 4: Error Resolution Summary\n"
            "Bottom line: Provide the standard error-resolution notice using Model Form A-3 annually.\n"
        )
        prov = [
            {"issue_id": "issue_3", "start_line": 1, "end_line": 2, "authority_ids": ["12cfr:1005.18(c)"]},
            {"issue_id": "issue_4", "start_line": 4, "end_line": 5, "authority_ids": ["12cfr:1005.18(d)"]},
        ]
        pairs = parsers.group_summary_override_paragraphs(memo, prov, max_candidates=2)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["nominated_by"], "summary_override_grouper")
        self.assertEqual(pairs[0]["paragraphs"], [2, 4])

        # 3. P0.3 _scope_verifier_excerpt preserves commentary bodies even with internal `### Section ...` headings
        big_primary = "### 12cfr:1005.31(b) | § 1005.31 Disclosures. (b)\n" + ("Primary disclosure text. " * 1800)
        tail_comm = (
            "### 12cfr:1005.31#supp-i:e | Section 1005.31—Disclosures\n"
            "### Section 1005.31—Disclosures\n"
            "31(e) Timing\n"
            "5. Statement about rights. The statement about the rights of the sender regarding error resolution "
            "must be disclosed pursuant to the timing requirements of § 1005.31(e)(2)."
        )
        other_blk = "### 12cfr:1005.30(b) | § 1005.30 Definitions. (b)\n" + ("Unrelated definition text. " * 800)
        combined = big_primary + "\n\n" + other_blk + "\n\n" + tail_comm
        self.assertGreater(len(combined), 60000)
        scoped = lp._scope_verifier_excerpt(combined, ["§ 1005.31(e)(2) error-resolution"], max_chars=24000)
        self.assertIn("regarding error resolution", scoped)
        self.assertNotIn("Unrelated definition text", scoped)

        # 4. P0.1 VERIFY_REPAIR_SYSTEM includes check 8 reversal guard
        self.assertIn("8. Governing-rule, mandatory-obligation, and multi-component integrity", lp.VERIFY_REPAIR_SYSTEM)


    def test_26_phase2c_controls_and_resume(self) -> None:
        import tempfile

        # 1. C39 L52 currency guard blocks semicolon "the operative condition is" on vacated carve-out
        warns = [{"authority_id": "12cfr:1026.52(b)", "status": "vacated", "summary": "2024 $8 late fee rule vacated"}]
        self.assertIsNotNone(
            lp._check_repair_currency_guard(
                ["Smaller-issuer carve-out (b)(1)(ii)(E): no notice channel; the operative condition is fewer than 1 million accounts."],
                warns,
            )
        )

        # 2. C24 summary_override_grouper catches "the only fee disclosure ... in the excerpt" (L424)
        memo_c24 = (
            "## Issue 3: Prepaid Account History Alternative\n"
            "When using the § 1005.18(c)(1) periodic-statement alternative, provide the modified error-resolution notice in Appendix A-7(b).\n\n"
            "## Issue 6: Initial Disclosures\n"
            "Under § 1005.7(b)(5), the only fee disclosure requirement in the excerpt is Model Form A-3.\n"
        )
        prov_c24 = [
            {"issue_id": "issue_3", "start_line": 1, "end_line": 2, "authority_ids": ["12cfr:1005.18(c)"]},
            {"issue_id": "issue_6", "start_line": 4, "end_line": 5, "authority_ids": ["12cfr:1005.7(b)"]},
        ]
        pairs = parsers.group_summary_override_paragraphs(memo_c24, prov_c24, max_candidates=4)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["paragraphs"], [2, 4])

        # 3. Stage 3 checkpoint resume skips Stages 1-3 and replays Stages 4-6 cleanly
        with tempfile.TemporaryDirectory() as td:
            ckpt_dir = Path(td) / "stages_orig"
            replay_save_dir = Path(td) / "stages_replay"

            def mock_initial(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
                meta = {"finish_reason": "stop"}
                if stage == "select_authorities":
                    return json.dumps({"selected": ["12cfr:1005.17"], "missing_authorities": []}), meta
                if stage == "split":
                    return json.dumps({
                        "issues": [{
                            "title": "Overdraft Opt-In",
                            "question": "Opt-in consent rules",
                            "sections": {"12cfr:1005.17": ["b"]},
                        }]
                    }), meta
                if stage == "draft_issue_1":
                    return "Under 12 CFR § 1005.17(b)(1), affirmative consent is required before assessing ATM or one-time debit overdraft fees.", meta
                return "VERDICT: CLEAN", meta

            res1 = lp.run_local_pipeline(
                "Overdraft opt-in consent",
                lp.ResilientEndpointPool(chat_fn=mock_initial),
                corpus_dir=CORPUS_DIR,
                embed_url="",
                save_stages_dir=ckpt_dir,
            )
            self.assertEqual(res1["disposition"], "ready_for_counsel")

            replay_stages: list[str] = []

            def mock_replay(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
                replay_stages.append(stage)
                if stage in ("select_authorities", "split") or stage.startswith("draft_"):
                    raise AssertionError(f"Resume must skip Stages 1-3, but called {stage}")
                return "VERDICT: CLEAN", {"finish_reason": "stop"}

            res2 = lp.run_local_pipeline(
                "Overdraft opt-in consent",
                lp.ResilientEndpointPool(chat_fn=mock_replay),
                corpus_dir=CORPUS_DIR,
                embed_url="",
                resume_from_stage3_dir=ckpt_dir,
                save_stages_dir=replay_save_dir,
            )
            self.assertEqual(res2["disposition"], "ready_for_counsel")
            self.assertIn("review_issue_1", replay_stages)
            self.assertIn("stage5_spotter", replay_stages)
            self.assertTrue(any(c.get("stage") == "resume_from_stage3" for c in res2["review_coverage"]))
            self.assertTrue((replay_save_dir / "stage2_slices.json").is_file())
            self.assertTrue((replay_save_dir / "stage3_drafts.json").is_file())
            self.assertTrue((replay_save_dir / "stage4_5_drafts.json").is_file())

    def test_27_phase2d_stage5_window_ckpt_and_commentary_cites(self) -> None:
        # 1. _number_lines_window preserves exact 1-based line numbers and omits distant lines
        sample_lines = "\n".join(f"Paragraph {i}" for i in range(1, 31))
        win = lp._number_lines_window(sample_lines, {15}, radius=2)
        self.assertIn("LINE 13: Paragraph 13", win)
        self.assertIn("LINE 15: Paragraph 15", win)
        self.assertIn("LINE 17: Paragraph 17", win)
        self.assertNotIn("LINE 10:", win)
        self.assertNotIn("LINE 20:", win)

        # 2. normalize_commentary_section_citations rewrites commentary-as-section cites only when
        #    the comment exists in corpus text AND the CFR subsection is invalid
        corpus_snip = (
            "### 12cfr:1026.55#supp-i\n"
            "#### 55(b)(3) Advance notice exception.\n"
            "1. General. A card issuer may rely on the exception.\n"
            "2. Application to existing balances.\n"
        )
        draft_txt = (
            "Under 12 CFR § 1026.55(b)(3)(1) and § 1026.55(b)(3)(2), the exception applies. "
            "Valid CFR 12 CFR § 1005.17(b)(1) stays untouched, and nonexistent § 1026.55(b)(3)(99) stays untouched."
        )
        def fake_invalid_cfr(raw: str) -> bool:
            return "1026.55(b)(3)(1)" in raw or "1026.55(b)(3)(2)" in raw or "1026.55(b)(3)(99)" in raw

        norm = parsers.normalize_commentary_section_citations(draft_txt, corpus_snip, fake_invalid_cfr)
        self.assertIn("comment 55(b)(3)-1", norm)
        self.assertIn("comment 55(b)(3)-2", norm)
        self.assertNotIn("§ 1026.55(b)(3)(1)", norm)
        self.assertNotIn("§ 1026.55(b)(3)(2)", norm)
        self.assertIn("12 CFR § 1005.17(b)(1)", norm)
        self.assertIn("§ 1026.55(b)(3)(99)", norm)

        # 3. Stage 4.5 checkpoint save & resume_from_stage45_dir skips Stages 1-4.5,
        #    uses windowed memo in stage5_patch, and logs guard-rejected Stage 5 attempts
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ckpt_dir = Path(tmp) / "ckpt"
            replay_save_dir = Path(tmp) / "replay_save"

            def mock_initial(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
                meta = {"finish_reason": "stop"}
                if stage == "select_authorities":
                    return json.dumps({"selected": ["12cfr:1005.17"], "notes": "overdraft"}), meta
                if stage == "split":
                    return json.dumps({
                        "issues": [{
                            "title": "Overdraft Opt-In",
                            "question": "Opt-in consent rules",
                            "sections": {"12cfr:1005.17": ["b"]},
                        }]
                    }), meta
                if stage == "draft_issue_1":
                    filler = "\n".join(f"Background note line {i}." for i in range(1, 25))
                    return (
                        "Under 12 CFR § 1005.17(b)(1), affirmative consent is required.\n"
                        f"{filler}\n"
                        "Under 12 CFR § 1005.17(b)(1), no consent is needed."
                    ), meta
                return "VERDICT: CLEAN", meta

            res1 = lp.run_local_pipeline(
                "Overdraft opt-in consent",
                lp.ResilientEndpointPool(chat_fn=mock_initial),
                corpus_dir=CORPUS_DIR,
                embed_url="",
                save_stages_dir=ckpt_dir,
            )
            self.assertEqual(res1["disposition"], "ready_for_counsel")
            self.assertTrue((ckpt_dir / "stage4_5_drafts.json").is_file())

            replay_stages: list[str] = []
            s5_patch_users: list[str] = []

            def mock_replay(stage: str, system: str, user: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
                replay_stages.append(stage)
                if stage in ("select_authorities", "split") or stage.startswith(("draft_", "review_", "omission_")):
                    raise AssertionError(f"Stage 4.5 resume must skip Stages 1-4.5, but called {stage}")
                if stage == "stage5_spotter":
                    return (
                        "VERDICT: NEEDS_FIX\n\n"
                        "FINDING\n"
                        "PARAGRAPHS: ¶2, ¶27\n"
                        "PROBLEM: Contradictory consent conclusions."
                    ), {"finish_reason": "stop"}
                if stage.startswith("stage5_verify"):
                    return (
                        "VERDICT: GENUINE\n"
                        "SEVERITY: unsafe\n"
                        "PARAGRAPHS: 27\n"
                        "RULE: 12 CFR § 1005.17(b)(1)\n"
                        "PROBLEM: Paragraph 27 contradicts paragraph 2.\n"
                        "FIX: Require affirmative consent on paragraph 27."
                    ), {"finish_reason": "stop"}
                if stage.startswith("stage5_patch"):
                    s5_patch_users.append(user)
                    # Return malformed output so guard rejects both attempts and logs to repairs
                    return "No edits returned", {"finish_reason": "stop"}
                return "VERDICT: CLEAN", {"finish_reason": "stop"}

            res2 = lp.run_local_pipeline(
                "Overdraft opt-in consent",
                lp.ResilientEndpointPool(chat_fn=mock_replay),
                corpus_dir=CORPUS_DIR,
                embed_url="",
                stage5_auto_patch=True,
                resume_from_stage45_dir=ckpt_dir,
                save_stages_dir=replay_save_dir,
            )
            self.assertIn("stage5_spotter", replay_stages)
            self.assertIn("stage5_patch", replay_stages)
            self.assertTrue(any(c.get("stage") == "resume_from_stage45" for c in res2["review_coverage"]))
            # Verify windowed memo omitted distant lines
            self.assertTrue(s5_patch_users)
            self.assertIn("Relevant Windows Around Authorized Lines", s5_patch_users[0])
            self.assertNotIn("Background note line 5.", s5_patch_users[0])
            # Verify guard-rejected Stage 5 attempt is logged in repairs
            s5_repairs = [r for r in res2["repairs"] if r.get("issue_id") == "stage5_contradiction"]
            self.assertTrue(s5_repairs)
            self.assertFalse(s5_repairs[0]["accepted"])
            self.assertIn("stage5 patch rejected by guard", s5_repairs[0]["reason"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
