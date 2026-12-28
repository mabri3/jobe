#!/usr/bin/env python3
"""Fast Stage 1 -> Stage 2 Preflight Plumbing Sweep across large question suites.

Runs Stage 1 (BM25 + selector + SQLite resolution + 1-hop), Stage 1.5 (evidence gate),
and Stage 2 (splitting + 25K slicing) in parallel across all GPU slots, skipping Stage 3-5
drafting so 100 questions finish in ~3-5 minutes and produce a complete inventory of every
retrieval, regex, commentary-slicing, and packet-budget issue across the corpus.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = ROOT / "corpus"
RUNS_DIR = ROOT / "evals/runs"

sys.path.insert(0, str(ROOT / "scripts"))
import local_pipeline as lp  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="evals/plumbing_sweep_100.json")
    parser.add_argument("--models-yaml", default="evals/models.yaml")
    parser.add_argument("--api-key-env", default="FERMION_API_KEY")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args()

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    pool = lp.ResilientEndpointPool.from_models_yaml(
        Path(args.models_yaml), api_key_env=args.api_key_env
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out_dir) if args.out_dir else (RUNS_DIR / f"preflight100_{stamp}")
    out_dir.mkdir(parents=True, exist_ok=True)

    total_slots = sum(int(e.get("slots", 1)) for e in pool.endpoints)
    print(
        f"Preflight Plumbing Sweep: {len(cases)} questions -> {out_dir}\n"
        f"Endpoints: {len(pool.endpoints)} ({total_slots} slots), workers={args.workers}",
        flush=True,
    )
    t_start = time.monotonic()
    print_lock = threading.Lock()
    done_count = 0
    rows: list[dict[str, Any]] = []

    def _run_one(case: dict[str, Any]) -> dict[str, Any]:
        nonlocal done_count
        cid = str(case["id"])
        regime = str(case.get("regime") or "")
        expected = str(case.get("expected") or "answerable")
        t0 = time.monotonic()
        res = lp.run_local_pipeline(
            str(case["question"]),
            pool,
            corpus_dir=CORPUS_DIR,
            embed_url="",
            preflight_only=True,
        )
        elapsed = round(time.monotonic() - t0, 2)
        diag = res.get("retrieval_diagnostics") or {}
        cov = res.get("review_coverage") or []
        fail_stages = [c for c in cov if c.get("status") != "completed"]
        row = {
            "id": cid,
            "source": case.get("source") or "",
            "regime": regime,
            "expected": expected,
            "disposition": res.get("disposition"),
            "selected": diag.get("selected") or [],
            "hop_added": diag.get("hop_added") or [],
            "issues": len(res.get("issue_provenance") or []),
            "max_slice_chars": max((p.get("slice_chars", 0) for p in (res.get("issue_provenance") or [])), default=0),
            "fail_stages": fail_stages,
            "unresolved_dependencies": res.get("unresolved_dependencies") or [],
            "elapsed_s": elapsed,
        }
        with print_lock:
            done_count += 1
            if row["disposition"] != "preflight_ok" or done_count % 10 == 0 or done_count == len(cases):
                tag = "OK" if row["disposition"] == "preflight_ok" else row["disposition"].upper()
                print(
                    f"  [{done_count:3d}/{len(cases)}] {cid:12s} ({expected:10s}) -> {tag:18s} "
                    f"sel={len(row['selected'])} issues={row['issues']} ({elapsed:.1f}s)",
                    flush=True,
                )
        return row

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        rows = list(ex.map(_run_one, cases))

    wall_s = round(time.monotonic() - t_start, 2)
    counts = Counter((r["expected"], r["disposition"]) for r in rows)
    summary = {
        "run_dir": str(out_dir),
        "total_cases": len(rows),
        "wall_elapsed_s": wall_s,
        "counts": {f"{k[0]}::{k[1]}": v for k, v in sorted(counts.items())},
        "rows": rows,
    }
    (out_dir / "preflight_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nPreflight sweep finished in {wall_s:.1f}s -> {out_dir / 'preflight_summary.json'}", flush=True)
    for k, v in sorted(counts.items()):
        print(f"  {k[0]:12s} | {k[1]:18s} : {v}", flush=True)


if __name__ == "__main__":
    main()
