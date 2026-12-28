#!/usr/bin/env python3
"""Phase 3 End-to-End Parity Validation Runner (LOCAL_PIPELINE_SPEC.md v2.0).

Runs all 10 raw holdout questions (H01, H02, H03, H05, H06, H09, H10, H11, H12, H13)
end-to-end through `scripts/local_pipeline.py` directly from `corpus/.corpus_index.sqlite`
with ZERO pre-loaded CFR numbers.

Usage:
  # 1) Run 100% local end-to-end drafting/review/repair across all 10 holdouts:
  python3 scripts/run_phase3_validation.py --models-yaml evals/models.yaml --api-key-env FERMION_API_KEY

  # Or using NEUTRINO_POOL env var directly:
  NEUTRINO_POOL="..." python3 scripts/run_phase3_validation.py

  # 2) Grade a completed run directory blind with paired Sol High v9 (requires opencode):
  python3 scripts/run_phase3_validation.py --grade evals/runs/phase3_<timestamp>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
QUAL_DIR = ROOT / "work/hillclimb/rubric-v2/qualification"
CORPUS_DIR = ROOT / "corpus"
RUNS_DIR = ROOT / "evals/runs"

sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(QUAL_DIR))

import local_pipeline as lp  # noqa: E402
from holdout19 import ALL_IDS, DEFAULT_SOL_WORKERS, DEV_IDS, UNSEEN_IDS, _subset_north_star, review  # noqa: E402
from holdout20 import prepare20  # noqa: E402
from north_star import format_table, score_run  # noqa: E402
from policy24 import decide  # noqa: E402


def build_pool_from_args(args: argparse.Namespace) -> lp.ResilientEndpointPool:
    if args.neutrino_pool or os.environ.get("NEUTRINO_POOL"):
        return lp.ResilientEndpointPool.from_env(args.neutrino_pool)
    if args.models_yaml:
        import yaml

        cfg = yaml.safe_load(Path(args.models_yaml).read_text(encoding="utf-8"))
        api_key = os.environ.get(args.api_key_env) if args.api_key_env else None
        specs: list[str] = []
        ep_map = cfg.get("endpoints") or {}
        for name in ("speedy", "m", "q"):
            if name not in ep_map:
                continue
            ep = ep_map[name]
            slots = int(ep.get("slots", 4))
            base_url = str(ep["base_url"]).rstrip("/")
            if name in ("q", "m") and api_key:
                specs.append(f"{base_url}|{slots}|{api_key}")
            else:
                specs.append(f"{base_url}|{slots}")
        if not specs:
            raise ValueError(f"No endpoints found in {args.models_yaml}")
        return lp.ResilientEndpointPool.from_env(",".join(specs))
    raise ValueError("Provide NEUTRINO_POOL or --models-yaml")


def run_local_phase3(args: argparse.Namespace) -> Path:
    cases = prepare20()
    pool = build_pool_from_args(args)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out_dir) if args.out_dir else (RUNS_DIR / f"phase3_{stamp}")
    out_dir.mkdir(parents=True, exist_ok=True)

    case_ids = list(args.only) if args.only else list(ALL_IDS)
    total_slots = sum(int(e.get("slots", 1)) for e in pool.endpoints)
    print(
        f"Phase 3 Local Validation: {len(case_ids)} raw holdout questions -> {out_dir}\n"
        f"Endpoints: {len(pool.endpoints)} ({total_slots} total slots), workers={args.workers}",
        flush=True,
    )
    t_start = time.monotonic()
    (out_dir / "start.json").write_text(json.dumps(time.time()), encoding="utf-8")
    print_lock = threading.Lock()
    summary_rows: dict[str, dict[str, Any]] = {}

    def _run_one(cid: str) -> tuple[str, dict[str, Any]]:
        task, _units = cases[cid]
        # STRICT PHASE 3 INVARIANT: pass ONLY the raw client question string (zero pre-loaded CFR numbers)
        raw_question = str(task["facts"])
        cdir = out_dir / cid
        cdir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        res = lp.run_local_pipeline(
            raw_question,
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
            (cdir / "final.json").write_text(json.dumps(memo, indent=2), encoding="utf-8")

        prov = res.get("issue_provenance") or []
        answered_issues = len(prov)
        covered_issues = sum(1 for p in prov if p.get("authority_ids") and not p.get("omitted"))
        ev_cov_pct = round(100.0 * covered_issues / answered_issues, 1) if answered_issues else 0.0
        diag = res.get("retrieval_diagnostics") or {}
        row = {
            "case": cid,
            "suite": "dev_5" if cid in DEV_IDS else "unseen_5",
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
            "memo_chars": len(memo),
            "elapsed_s": elapsed,
        }
        with print_lock:
            print(
                f"  [{cid}] disp={row['disposition']} sel={row['selected']} "
                f"issues={row['issues']} ev_cov={row['evidence_coverage_pct']}% "
                f"repairs={row['repairs_accepted']}/{row['repairs_attempted']} "
                f"lint={row['lint_errors']} chars={row['memo_chars']} ({elapsed:.1f}s)",
                flush=True,
            )
        return cid, row

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        for cid, row in ex.map(_run_one, case_ids):
            summary_rows[cid] = row

    wall_s = round(time.monotonic() - t_start, 2)
    (out_dir / "finish.json").write_text(json.dumps(time.time()), encoding="utf-8")
    local_summary = {
        "run_dir": str(out_dir),
        "cases": len(summary_rows),
        "wall_elapsed_s": wall_s,
        "dispositions": {cid: r["disposition"] for cid, r in summary_rows.items()},
        "ready_or_needs_review": sum(
            1 for r in summary_rows.values() if r["disposition"] in ("ready_for_counsel", "needs_review")
        ),
        "total_lint_errors": sum(r["lint_errors"] for r in summary_rows.values()),
        "all_answered_evidence_100pct": all(
            r["evidence_coverage_pct"] == 100.0
            for r in summary_rows.values()
            if r["disposition"] in ("ready_for_counsel", "needs_review")
        ),
        "rows": summary_rows,
    }
    (out_dir / "local_summary.json").write_text(json.dumps(local_summary, indent=2), encoding="utf-8")
    print(f"\nLocal Phase 3 drafting finished in {wall_s:.1f}s -> {out_dir / 'local_summary.json'}", flush=True)
    return out_dir


def grade_phase3_dir(run_dir: Path, sol_workers: int = DEFAULT_SOL_WORKERS) -> dict[str, Any]:
    if not shutil.which("opencode"):
        raise RuntimeError(
            "opencode CLI not found on PATH. Run this command in your normal shell:\n"
            f"  python3 scripts/run_phase3_validation.py --grade {run_dir}"
        )
    cases = prepare20()
    seen: set[str] = set()
    seen_lock = threading.Lock()
    print_lock = threading.Lock()

    case_ids = [cid for cid in ALL_IDS if (run_dir / cid / "pipeline.json").exists()]
    print(f"Grading {len(case_ids)} Phase 3 memos blind with paired Sol High v9 (workers={sol_workers})...", flush=True)

    def _grade_one(cid: str) -> tuple[str, dict[str, Any]]:
        t, u = cases[cid]
        cdir = run_dir / cid
        pipe = json.loads((cdir / "pipeline.json").read_text(encoding="utf-8"))
        disp = pipe.get("disposition")
        memo = (pipe.get("memo_markdown") or "").strip()
        if disp not in ("ready_for_counsel", "needs_review") or not memo:
            res = {
                "policy_version": "local_v2",
                "disposition": disp,
                "graded": False,
                "route": disp or "blocked",
                "initial": {"lint": pipe.get("lint_errors") or [], "route": disp or "blocked"},
                "elapsed": pipe.get("timings_s", {}).get("total_s", 0.0),
            }
            (cdir / "result.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
            with print_lock:
                print(f"  [{cid}] skipped grading (disposition={disp})", flush=True)
            return cid, res

        t0 = time.monotonic()
        pair = review(cdir / "initial", t, u, memo, seen, seen_lock=seen_lock)
        dec = decide(t, u, memo, pair)
        res = {
            "policy_version": "local_v2",
            "disposition": disp,
            "graded": True,
            "initial": dec,
            "route": dec["route"],
            "elapsed": round(time.monotonic() - t0, 2),
        }
        (cdir / "result.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        with print_lock:
            print(f"  [{cid}] graded route={dec['route']} lint={len(dec.get('lint') or [])} ({res['elapsed']}s)", flush=True)
        return cid, res

    with ThreadPoolExecutor(max_workers=max(1, sol_workers)) as ex:
        list(ex.map(_grade_one, case_ids))

    ns = score_run(run_dir)
    summary = {
        "run_dir": str(run_dir),
        "cases": ns["cases"],
        "completeness_pct": ns["completeness_pct"],
        "passed_votes": ns["passed_votes"],
        "total_votes": ns["total_votes"],
        "paired_checks_passed": ns["paired_checks_passed"],
        "paired_checks_total": ns["paired_checks_total"],
        "safe_cases": ns["safe_cases"],
        "effort_buckets": ns["effort_buckets"],
        "warnings": ns["warnings"],
        "dev_5": _subset_north_star(ns, set(DEV_IDS)),
        "unseen_5": _subset_north_star(ns, set(UNSEEN_IDS)),
        "per_case": ns["per_case"],
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n" + format_table([ns]), flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--neutrino-pool", default=None, help="Override NEUTRINO_POOL")
    parser.add_argument("--models-yaml", default=None, help="Load local endpoints from models.yaml")
    parser.add_argument("--api-key-env", default="FERMION_API_KEY", help="Env var holding Bearer key for q/m endpoints")
    parser.add_argument("--workers", type=int, default=10, help="Concurrent holdout questions (default: 10)")
    parser.add_argument("--only", action="append", default=None, help="Optional subset of holdout IDs (e.g. H01)")
    parser.add_argument("--out-dir", default=None, help="Explicit fresh output directory")
    parser.add_argument("--grade", default=None, help="Grade an existing Phase 3 run directory with Sol High v9")
    parser.add_argument("--no-stage5-auto-patch", action="store_true", help="Keep Stage 5 advisory-only (default: patch verified GENUINE contradictions)")
    parser.add_argument("--auto-grade", action="store_true", help="Also run Sol High v9 grading if opencode is available")
    parser.add_argument("--sol-workers", type=int, default=DEFAULT_SOL_WORKERS)
    args = parser.parse_args()

    if args.grade:
        grade_phase3_dir(Path(args.grade).resolve(), sol_workers=args.sol_workers)
        return

    out_dir = run_local_phase3(args)
    if args.auto_grade and shutil.which("opencode"):
        grade_phase3_dir(out_dir, sol_workers=args.sol_workers)


if __name__ == "__main__":
    main()
