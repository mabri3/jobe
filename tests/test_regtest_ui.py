"""Offline unit tests for RegTest's local web UI server (scripts/regtest_ui.py)."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import local_pipeline as lp  # noqa: E402
import regtest_ui  # noqa: E402


class TestRegTestUI(unittest.TestCase):
    def test_ui_html_exists_and_uses_schema_v2(self) -> None:
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("RegTest", html)
        self.assertIn("Schema v2.0", html)
        self.assertIn("/api/run", html)
        self.assertIn("/api/runs", html)

    def test_state_status_runs_and_mock_job_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runs_dir = Path(td) / "ui_runs"
            p3_dir = Path(td) / "evals_runs"
            sample_p3 = p3_dir / "phase3_20261228T022009Z"
            (sample_p3 / "H13").mkdir(parents=True)
            (sample_p3 / "local_summary.json").write_text("{}", encoding="utf-8")
            (sample_p3 / "H13" / "pipeline.json").write_text(
                json.dumps({
                    "schema_version": "2.0",
                    "run_id": "p3-h13",
                    "disposition": "ready_for_counsel",
                    "memo_markdown": "## Regulation DD\n\nAll disclosures verified.",
                    "evidence": [{"authority_id": "12cfr:1030.8", "source_type": "regulation"}],
                    "lint_errors": [],
                    "retrieval_diagnostics": {"selected": ["12cfr:1030.8"]},
                    "timings_s": {"total_s": 12.3},
                }),
                encoding="utf-8",
            )

            def fake_chat(**kwargs):
                stage = kwargs["stage"]
                if stage == "select_authorities":
                    return json.dumps({"selected": ["12cfr:1005.8"], "missing_authorities": []}), {"finish_reason": "stop"}
                if stage == "split":
                    return json.dumps({
                        "issues": [{
                            "title": "Change in terms notice",
                            "question": "Notice timing",
                            "sections": {"12cfr:1005.8": ["a"]},
                        }]
                    }), {"finish_reason": "stop"}
                if stage.startswith("draft_"):
                    return "Under 12 CFR § 1005.8(a), a financial institution must mail or deliver written notice at least 21 days before the effective date.", {"finish_reason": "stop"}
                if stage.startswith("review_") or stage == "stage5_spotter":
                    return "VERDICT: CLEAN", {"finish_reason": "stop"}
                return "VERDICT: FALSE_ALARM\nREASON: ok", {"finish_reason": "stop"}

            pool = lp.ResilientEndpointPool(chat_fn=fake_chat)
            state = regtest_ui.RegTestAppState(
                corpus_dir=ROOT / "corpus",
                runs_dir=runs_dir,
                pool=pool,
                phase3_runs_root=p3_dir,
            )

            # 1. Corpus stats & pool summary
            stats = state.corpus_stats()
            self.assertTrue(stats["indexed"])
            self.assertGreater(stats["authorities"], 1000)

            # 2. Phase 3 run library discovery & loading
            runs = state.list_runs()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["source"], "phase3")
            loaded = state.load_run(runs[0]["id"])
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["disposition"], "ready_for_counsel")

            # 3. Path traversal guard
            self.assertIsNone(state.load_run("../secret"))
            self.assertIsNone(state.load_run("p3:../bad:H01"))

            # 4. Async job lifecycle + persistence
            job_id = state.start_job("What notice is required under Regulation E for an adverse change in terms?")
            job = None
            for _ in range(60):
                job = state.get_job(job_id)
                if job and job["status"] != "running":
                    break
                time.sleep(0.05)
            self.assertIsNotNone(job)
            self.assertEqual(job["status"], "done", msg=str(job))
            self.assertEqual(job["result"]["schema_version"], "2.0")
            self.assertEqual(job["result"]["disposition"], "ready_for_counsel")
            self.assertTrue((runs_dir / f"{job_id}.json").exists())
            self.assertTrue((runs_dir / f"{job_id}.md").exists())
            self.assertIsNotNone(state.load_run(job_id))


if __name__ == "__main__":
    unittest.main()
