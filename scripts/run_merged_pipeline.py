#!/usr/bin/env python3
"""Run N merged compliance memos in parallel waves using endpoint slots:
Wave 1: Run N * K independent Table-Only research passes concurrently (01a_table_research.json).
Wave 2: Run N Merge & Draft passes concurrently (01b_table_merge_and_draft.json).

Usage:
    python3 scripts/run_merged_pipeline.py --runs 3 --tables 3 --workers 3 --effort high --prefix h05_m1
    python3 scripts/run_merged_pipeline.py --runs 3 --tables 3 --workers 3 --effort high --prefix h03_m1 --prompt-file path/to/q.txt
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import legal_lint  # noqa: E402
import prompt_test  # noqa: E402
import prompt_test_providers  # noqa: E402
from run_batch_stage1 import DEFAULT_H05_BLIND, split_part1_part2  # noqa: E402


def _run_once(
    state: prompt_test.PromptTestState,
    ep_id: str,
    model: str,
    preset: dict,
    user_prompt: str,
    *,
    effort: str,
    temperature: float,
    timeout: int,
    max_rounds: int = 25,
) -> dict:
    t0 = time.time()
    req = {
        "session_id": None,
        "endpoint_id": ep_id,
        "model": model,
        "settings": {
            "temperature": temperature,
            "effort": effort,
            "max_tokens": None,
            "system_prompt": preset["system_prompt"],
            "gate_protocol": False,
            "tools_enabled": preset["tools_enabled"],
            "stream": True,
            "timeout": timeout,
            "max_rounds": max_rounds,
        },
        "turn": {"kind": "initial", "prompt": user_prompt},
    }
    session_id = None
    current_text = ""
    last_text = ""
    usage = {}
    error = None
    tool_count = 0
    for ev in prompt_test.run_chat(state, req):
        et = ev.get("event")
        data = ev.get("data") or {}
        if et == "start":
            session_id = data.get("session_id") or session_id
        elif et == "text_delta":
            current_text += data.get("text") or ""
            last_text = current_text
        elif et == "tool_call":
            tool_count += 1
            current_text = ""
        elif et == "usage":
            usage = data
        elif et == "done":
            session_id = data.get("session_id") or session_id
        elif et == "error":
            error = data.get("message") or data.get("code") or "error"
    return {
        "session_id": session_id,
        "text": last_text.strip(),
        "usage": usage,
        "error": error,
        "tools": tool_count,
        "elapsed": time.time() - t0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Parallel 3-Table Merge compliance memo batch runner.")
    parser.add_argument("--endpoint", default="speedy")
    parser.add_argument("--model", default=None)
    parser.add_argument("--runs", type=int, default=3, help="Number of merged memos to produce")
    parser.add_argument("--tables", type=int, default=3, help="Independent table research passes per memo")
    parser.add_argument("--workers", type=int, default=3, help="Concurrent LLM workers (<= endpoint slots)")
    parser.add_argument("--effort", default="high")
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--prefix", default="h05_m1")
    parser.add_argument("--prompt-file", type=Path, default=None)
    args = parser.parse_args()

    registry = prompt_test.seed_registry(models_yaml=prompt_test.DEFAULT_MODELS_YAML)
    sessions = prompt_test.SessionStore(prompt_test.DEFAULT_SESSIONS_DIR.resolve())
    state = prompt_test.PromptTestState(registry, sessions)

    endpoints = registry.list_masked()
    if not endpoints:
        raise RuntimeError("No endpoints seeded from evals/models.yaml.")
    chosen = next((e for e in endpoints if e.get("name") == args.endpoint), endpoints[0])
    ep_id = chosen["id"]
    ep = registry.get(ep_id)
    assert ep is not None

    model = args.model
    if not model:
        disc = prompt_test_providers.discover(ep, force=False)
        models = disc.get("models") or []
        if not models:
            raise RuntimeError(f"No models discovered on endpoint {ep.get('name')}.")
        model = models[0]["id"]

    research_preset = json.loads((ROOT / "prompts/stages/01a_table_research.json").read_text(encoding="utf-8"))
    merge_preset = json.loads((ROOT / "prompts/stages/01b_table_merge_and_draft.json").read_text(encoding="utf-8"))
    question = args.prompt_file.read_text(encoding="utf-8").strip() if args.prompt_file else DEFAULT_H05_BLIND

    # Deterministically extract every quoted statement + its surrounding clause from the question
    quote_clauses: list[str] = []
    for clause in re.split(r"(?<=[.;?!])\s+", question):
        if '"' in clause or "\u201c" in clause:
            quote_clauses.append(clause.strip())
    quote_block = ""
    if quote_clauses:
        quote_block = (
            "\n\n## Verbatim Quoted Statements From Client Question (Copy Speaker & Listener Exactly — Do Not Rewrite)\n"
            + "\n".join(f"- {c}" for c in quote_clauses)
        )
    research_prompt = f"## Client Question\n\n{question}{quote_block}"

    out_dir = ROOT / "drafts"
    out_dir.mkdir(parents=True, exist_ok=True)
    labels = ["Run A", "Run B", "Run C", "Run D", "Run E"]

    t_all = time.time()
    print(
        f"Merged Pipeline (Parallel) | endpoint={ep.get('name')} | model={model} | effort={args.effort} | "
        f"runs={args.runs} x {args.tables} tables | workers={args.workers}",
        flush=True,
    )

    # Wave 1: Run all runs * tables independent research passes concurrently
    print(f"\n=== Wave 1: {args.runs * args.tables} Table Research Passes (workers={args.workers}) ===", flush=True)
    jobs = [(r, t) for r in range(1, args.runs + 1) for t in range(args.tables)]
    memo_tables: dict[int, dict[int, str]] = {r: {} for r in range(1, args.runs + 1)}

    def _run_research_job(r_idx: int, t_idx: int) -> tuple[int, int, dict]:
        res = _run_once(
            state,
            ep_id,
            model,
            research_preset,
            research_prompt,
            effort=args.effort,
            temperature=args.temperature,
            timeout=args.timeout,
        )
        return r_idx, t_idx, res

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = [pool.submit(_run_research_job, r, t) for r, t in jobs]
        for fut in as_completed(futs):
            r_idx, t_idx, res = fut.result()
            lbl = labels[t_idx] if t_idx < len(labels) else f"Run {t_idx + 1}"
            if res["error"] or not res["text"]:
                print(f"  [M{r_idx} {lbl}] ERROR ({res['elapsed']:.1f}s) | {res['error'] or 'empty'}", flush=True)
                continue
            t_lint = legal_lint.lint_text(res["text"], f"{args.prefix}_{r_idx}_{lbl}", ROOT / "corpus", "general")
            tlines = sum(1 for ln in res["text"].splitlines() if ln.strip().startswith("|"))
            print(
                f"  [M{r_idx} {lbl}] OK ({res['elapsed']:.1f}s) | session={res['session_id']} | tools={res['tools']} | "
                f"tok={res['usage'].get('total_tokens', 0)} | rows={tlines} | lint={t_lint['status']} "
                f"(unv={len(t_lint['unverified_citations'])}, tbl={len(t_lint['table_violations'])})",
                flush=True,
            )
            memo_tables[r_idx][t_idx] = f"## {lbl} Research Tables\n\n{res['text']}"

    print(f"Wave 1 finished in {time.time() - t_all:.1f}s.", flush=True)

    # Wave 2: Run all N merge-and-draft passes concurrently
    print(f"\n=== Wave 2: {args.runs} Merge & Draft Passes (workers={args.workers}) ===", flush=True)

    def _run_merge_job(r_idx: int) -> tuple[int, dict]:
        blocks = [memo_tables[r_idx][k] for k in sorted(memo_tables[r_idx])]
        if not blocks:
            return r_idx, {"error": "all table passes failed", "text": "", "elapsed": 0.0, "tools": 0, "usage": {}}
        merge_prompt = (
            "## Client Question\n\n"
            f"{question}{quote_block}\n\n"
            "## Independent Research Table Passes to Merge\n\n"
            + "\n\n".join(blocks)
            + "\n\nNow execute Steps 1–4: collect all candidate issues, verify each rule is current and applies "
            "against loaded primary law, resolve conflicts by reading the rule (never by voting), verify every "
            "Table 3 replacement prerequisite against the facts, copy quote speakers/listeners verbatim from the "
            "Verbatim Quoted Statements block, draft Part 2, and pass `lint_text`."
        )
        res = _run_once(
            state,
            ep_id,
            model,
            merge_preset,
            merge_prompt,
            effort=args.effort,
            temperature=args.temperature,
            timeout=args.timeout,
        )
        return r_idx, res

    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, args.runs))) as pool:
        futs = [pool.submit(_run_merge_job, r) for r in range(1, args.runs + 1)]
        for fut in as_completed(futs):
            r_idx, mres = fut.result()
            if mres["error"] or not mres["text"]:
                print(f"  [MERGE {r_idx}] ERROR ({mres['elapsed']:.1f}s) | {mres['error'] or 'empty'}", flush=True)
                continue
            part1, memo = split_part1_part2(mres["text"])
            memo_path = out_dir / f"{args.prefix}_{r_idx}.md"
            tables_path = out_dir / f"{args.prefix}_{r_idx}_duty_table.md"
            memo_path.write_text(memo + "\n", encoding="utf-8")
            if part1:
                tables_path.write_text(part1 + "\n", encoding="utf-8")

            rep = legal_lint.lint_text(mres["text"], memo_path.name, ROOT / "corpus", "general")
            has_bo = bool(re.search(r"1010\.230|beneficial\s+owner", memo, re.I))
            has_353 = bool(re.search(r"353\.3|board\s+of\s+directors", memo, re.I))
            has_agent = bool(re.search(r"\bagent\b|service\s+provider", memo, re.I))
            has_notice = bool(re.search(r"1020\.220\(a\)\(5\)|adequate\s+notice", memo, re.I))
            has_314 = bool(re.search(r"1010\.314", memo, re.I))
            print(
                f"  [MERGE {r_idx}] OK ({mres['elapsed']:.1f}s) | session={mres['session_id']} | "
                f"tools={mres['tools']} | tok={mres['usage'].get('total_tokens', 0)} | memo={len(memo)}c | "
                f"lint={rep['status']} (unv={len(rep['unverified_citations'])}, tbl={len(rep['table_violations'])}, "
                f"leak={len(rep['pipeline_leakage'])}) | BO={has_bo} | Notice={has_notice} | 314={has_314} | "
                f"Part353={has_353} | Agent={has_agent} -> {memo_path.name}",
                flush=True,
            )

    print(f"\nAll done in {time.time() - t_all:.1f}s.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
