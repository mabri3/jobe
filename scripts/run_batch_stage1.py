#!/usr/bin/env python3
"""Run N single-pass Stage 1 runs directly through prompt_test.run_chat (no HTTP server needed).

Usage:
    python3 scripts/run_batch_stage1.py --runs 3 --effort high --prefix h05_v2
    python3 scripts/run_batch_stage1.py --runs 3 --workers 3 --effort high --prefix h05_v4
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import legal_lint  # noqa: E402
import prompt_test  # noqa: E402
import prompt_test_providers  # noqa: E402

DEFAULT_H05_BLIND = (
    "ClearRail FinTech LLC is a FinCEN-registered Money Services Business (money transmitter) that also serves as BaaS "
    "program manager for Keystone State Bank, an FDIC-supervised state nonmember bank. ClearRail onboards Orion "
    "Logistics LLC—owned 30% by Alex, 30% by Blake, 20% by Casey, and 20% by Dana (who is CEO)—for a BaaS business "
    "checking account at Keystone State Bank. ClearRail collects the customer identification and ownership documents "
    "under a BaaS agreement that requires only a one-time launch certification of AML controls; Keystone State Bank "
    "performs no independent verification and emails its identity-verification notice to Orion 48 hours after opening "
    "the account. Three weeks later, ClearRail's monitoring flags three events: (1) Orion makes three cash deposits of "
    "$4,200 each across two Keystone branches on the same business day, telling a teller \"keep each slip under $5,000 "
    "so it doesn't trigger extra forms\"; (2) Orion sends a $4,000 domestic wire through ClearRail's MSB rail without "
    "ClearRail transmitting the originator's address or account number to the receiving institution; and (3) a "
    "ClearRail analyst emails Orion's CEO stating \"We froze your account because we had to file a SAR with FinCEN\" "
    "and sends Orion's transaction logs to another FinTech via Slack DM without either firm having registered with "
    "FinCEN for voluntary information sharing. What regulatory compliance problems do ClearRail FinTech LLC and "
    "Keystone State Bank have here, and what should each of them do to fix them?"
)


def split_part1_part2(text: str) -> tuple[str, str]:
    m = re.search(r"(?:^|\n)#{2,3}\s*Part\s*2\b[^\n]*\n+([\s\S]+)$", text, re.I)
    if m:
        return text[: m.start()].strip(), m.group(1).strip()
    m2 = re.search(r"(?:^|\n)((?:#{1,3}\s*|\*{2})MEMORANDUM\*{0,2}\b[\s\S]+)$", text, re.I)
    if m2:
        return text[: m2.start()].strip(), m2.group(1).strip()
    return "", text.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="Direct batch runner for Stage 1 single-pass evals.")
    parser.add_argument("--endpoint", default="speedy")
    parser.add_argument("--model", default=None)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--effort", default="high")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--prefix", default="h05_v2")
    parser.add_argument("--prompt-file", type=Path, default=None)
    parser.add_argument("--preset", type=Path, default=ROOT / "prompts/stages/01_draft_pipeline.json")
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

    preset = json.loads(args.preset.read_text(encoding="utf-8"))
    question = args.prompt_file.read_text(encoding="utf-8").strip() if args.prompt_file else DEFAULT_H05_BLIND
    quote_clauses = [
        c.strip()
        for c in re.split(r"(?<=[.;?!])\s+", question)
        if '"' in c or "\u201c" in c
    ]
    quote_block = (
        "\n\n## Verbatim Quoted Statements From Client Question (Copy Speaker & Listener Exactly — Do Not Rewrite)\n"
        + "\n".join(f"- {c}" for c in quote_clauses)
        if quote_clauses
        else ""
    )
    prompt = f"## Client Question\n\n{question}{quote_block}"
    end_idx = args.start + args.runs - 1
    print(
        f"Batch Stage 1 | endpoint={ep.get('name')} ({ep_id}) | model={model} | "
        f"effort={args.effort} | runs={args.runs} ({args.start}..{end_idx}) | workers={args.workers}",
        flush=True,
    )

    out_dir = ROOT / "drafts"
    out_dir.mkdir(parents=True, exist_ok=True)

    def run_one(i: int) -> None:
        t0 = time.time()
        print(f"\n[{i}/{end_idx}] Running Stage 1...", flush=True)
        req = {
            "session_id": None,
            "endpoint_id": ep_id,
            "model": model,
            "settings": {
                "temperature": args.temperature,
                "effort": args.effort,
                "max_tokens": None,
                "system_prompt": preset["system_prompt"],
                "gate_protocol": False,
                "tools_enabled": preset["tools_enabled"],
                "stream": True,
                "timeout": args.timeout,
                "max_rounds": 25,
            },
            "turn": {"kind": "initial", "prompt": prompt},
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

        elapsed = time.time() - t0
        if error:
            print(f"  [{i}] ERROR ({elapsed:.1f}s) | session={session_id} | {error}", flush=True)
            return

        part1, memo = split_part1_part2(last_text)
        memo_path = out_dir / f"{args.prefix}_{i}.md"
        memo_path.write_text(memo + "\n", encoding="utf-8")
        if part1:
            (out_dir / f"{args.prefix}_{i}_duty_table.md").write_text(part1 + "\n", encoding="utf-8")
        table_lines = [ln for ln in part1.splitlines() if ln.strip().startswith("|")]
        has_353 = bool(re.search(r"353\.3|board\s+of\s+directors", memo, re.I))
        has_agent = bool(re.search(r"\bagent\b|service\s+provider", memo, re.I))
        has_bo = bool(re.search(r"1010\.230|beneficial\s+owner", memo, re.I))
        has_notice = bool(re.search(r"1020\.220\(a\)\(5\)|adequate\s+notice", memo, re.I))
        has_314 = bool(re.search(r"1010\.314", memo, re.I))

        lint_rep = legal_lint.lint_text(last_text, memo_path.name, ROOT / "corpus", "general")
        tot = usage.get("total_tokens", 0)
        print(
            f"  [{i}] OK ({elapsed:.1f}s) | session={session_id} | tools={tool_count} | tokens={tot} | "
            f"memo={len(memo)}c | tableL={len(table_lines)} | lint={lint_rep['status']} "
            f"(unv={len(lint_rep['unverified_citations'])}, tbl={len(lint_rep['table_violations'])}, "
            f"leak={len(lint_rep['pipeline_leakage'])}) | BO={has_bo} | Notice={has_notice} | 314={has_314} | "
            f"Part353={has_353} | Agent={has_agent} -> {memo_path.name}",
            flush=True,
        )

    indices = list(range(args.start, end_idx + 1))
    if args.workers > 1 and len(indices) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(run_one, indices))
    else:
        for i in indices:
            run_one(i)
    return 0


if __name__ == "__main__":
    sys.exit(main())
