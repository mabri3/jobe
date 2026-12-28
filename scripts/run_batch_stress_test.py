#!/usr/bin/env python3
"""Batch Local Pipeline Runner for Custom Question Suites (16-slot parallel).

Runs any JSON list of `{id, regime, question}` cases end-to-end through
`scripts/local_pipeline.py` directly from `corpus/.corpus_index.sqlite`,
writing per-case `pipeline.json`, `draft.md`, and a combined `local_summary.json`.

Usage:
  FERMION_API_KEY=<key> python3 scripts/run_batch_stress_test.py \
    --cases evals/stress_test_10.json --models-yaml evals/models.yaml
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = ROOT / "corpus"
RUNS_DIR = ROOT / "evals/runs"

sys.path.insert(0, str(ROOT / "scripts"))
import local_pipeline as lp  # noqa: E402


def run_batch(args: argparse.Namespace) -> Path:
    cases_raw = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.only:
        wanted = set(args.only)
        cases = [c for c in cases_raw if c["id"] in wanted]
    else:
        cases = list(cases_raw)
    if not cases:
        raise ValueError("No matching cases to run.")

    if args.neutrino_pool:
        pool = lp.ResilientEndpointPool.from_env(args.neutrino_pool)
    else:
        pool = lp.ResilientEndpointPool.from_models_yaml(
            Path(args.models_yaml), api_key_env=args.api_key_env
        )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out_dir) if args.out_dir else (RUNS_DIR / f"stress10_{stamp}")
    out_dir.mkdir(parents=True, exist_ok=True)

    total_slots = sum(int(e.get("slots", 1)) for e in pool.endpoints)
    print(
        f"Batch Stress Test: {len(cases)} questions -> {out_dir}\n"
        f"Endpoints: {len(pool.endpoints)} ({total_slots} total slots), workers={args.workers}",
        flush=True,
    )
    t_start = time.monotonic()
    print_lock = threading.Lock()
    summary_rows: dict[str, dict[str, Any]] = {}

    def _run_one(case: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        cid = str(case["id"])
        regime = str(case.get("regime") or "")
        question = str(case["question"])
        cdir = out_dir / cid
        cdir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        res = lp.run_local_pipeline(
            question,
            pool,
            corpus_dir=CORPUS_DIR,
            stage5_auto_patch=not args.no_stage5_auto_patch,
            embed_url="",
        )
        elapsed = round(time.monotonic() - t0, 2)
        (cdir / "pipeline.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        memo = (res.get("memo_markdown") or "").strip()
        if memo:
            (cdir / "draft.md").write_text(memo + "\n", encoding="utf-8")

        prov = res.get("issue_provenance") or []
        answered_issues = len(prov)
        covered_issues = sum(1 for p in prov if p.get("authority_ids") and not p.get("omitted"))
        ev_cov_pct = round(100.0 * covered_issues / answered_issues, 1) if answered_issues else 0.0
        diag = res.get("retrieval_diagnostics") or {}
        row = {
            "case": cid,
            "regime": regime,
            "disposition": res.get("disposition"),
            "selected": diag.get("selected") or [],
            "hop_added": diag.get("hop_added") or [],
            "issues": answered_issues,
            "evidence_coverage_pct": ev_cov_pct,
            "evidence_count": len(res.get("evidence") or []),
            "repairs_attempted": len(res.get("repairs") or []),
            "repairs_accepted": sum(1 for r in (res.get("repairs") or []) if r.get("accepted")),
            "advisory_notes": len(res.get("advisory_notes") or []),
            "lint_errors": len(res.get("lint_errors") or []),
            "lint_details": res.get("lint_errors") or [],
            "memo_chars": len(memo),
            "elapsed_s": elapsed,
        }
        with print_lock:
            print(
                f"  [{cid}] ({regime}) disp={row['disposition']} sel={len(row['selected'])} "
                f"issues={row['issues']} ev_cov={row['evidence_coverage_pct']}% "
                f"repairs={row['repairs_accepted']}/{row['repairs_attempted']} "
                f"lint={row['lint_errors']} chars={row['memo_chars']} ({elapsed:.1f}s)",
                flush=True,
            )
        return cid, row

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        for cid, row in ex.map(_run_one, cases):
            summary_rows[cid] = row

    wall_s = round(time.monotonic() - t_start, 2)
    local_summary = {
        "run_dir": str(out_dir),
        "cases_file": str(args.cases),
        "cases": len(summary_rows),
        "wall_elapsed_s": wall_s,
        "dispositions": {cid: r["disposition"] for cid, r in summary_rows.items()},
        "ready_or_needs_review": sum(
            1 for r in summary_rows.values() if r["disposition"] in ("ready_for_counsel", "needs_review")
        ),
        "total_lint_errors": sum(r["lint_errors"] for r in summary_rows.values()),
        "rows": summary_rows,
    }
    (out_dir / "local_summary.json").write_text(json.dumps(local_summary, indent=2), encoding="utf-8")
    print(f"\nBatch stress test finished in {wall_s:.1f}s -> {out_dir / 'local_summary.json'}", flush=True)
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="evals/stress_test_10.json", help="JSON file of stress-test cases")
    parser.add_argument("--models-yaml", default="evals/models.yaml", help="Local endpoints YAML")
    parser.add_argument("--api-key-env", default="FERMION_API_KEY", help="Env var for q/m Bearer key")
    parser.add_argument("--neutrino-pool", default=None, help="Optional override NEUTRINO_POOL")
    parser.add_argument("--workers", type=int, default=10, help="Concurrent questions (default: 10)")
    parser.add_argument("--only", action="append", default=None, help="Optional subset of case IDs")
    parser.add_argument("--out-dir", default=None, help="Optional output directory")
    parser.add_argument("--no-stage5-auto-patch", action="store_true", help="Disable Stage 5 auto-patch")
    args = parser.parse_args()
    run_batch(args)


if __name__ == "__main__":
    main()
