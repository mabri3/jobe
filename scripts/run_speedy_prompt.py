#!/usr/bin/env python3
"""Direct-endpoint CLI runner for RegTest single-shot and sequential stage-gated prompts.

Connects directly to an OpenAI-compatible /v1/chat/completions endpoint (default: SPEEDY_URL from .env),
with zero OpenCode dependency. Grounds every stage in corpus/.corpus_index.sqlite, corpus/authority_status.json,
and scripts/legal_lint.py.

Modes:
  - single     : Single-shot multi-stage prompt (Stages 1-6 in one turn) + local Stage 6 lint.
  - sequential : Stage-gated sequential turns (Stage 1 -> 2 -> 3 -> 4 -> 4.5 -> 5 -> 6), with optional
                 interactive --pause ('next', 'redo <fix>', 's' to skip to lint, 'q' to quit) and
                 --stop-after <stage>.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import authority_index as ai  # noqa: E402
import legal_lint  # noqa: E402
import search_corpus as sc  # noqa: E402

CORPUS_DIR = ROOT / "corpus"
DB_PATH = CORPUS_DIR / ".corpus_index.sqlite"
STATUS_PATH = CORPUS_DIR / "authority_status.json"
SWEEP_PATH = ROOT / "evals" / "plumbing_sweep_100.json"

STAGE_ORDER = ["1", "2", "3", "4", "4.5", "5", "6"]


def _load_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _default_local_url() -> str:
    scheme = "http"
    return f"{scheme}://127.0.0.1:8080/v1"


def _resolve_endpoint(args: argparse.Namespace) -> tuple[str, str]:
    env = _load_dotenv(ROOT / ".env")
    url = args.url
    api_key = args.api_key
    preset = (args.endpoint or "speedy").upper()
    if not url:
        url = (
            os.environ.get(f"{preset}_URL")
            or env.get(f"{preset}_URL")
            or os.environ.get("LOCAL_LLM_URL")
            or env.get("LOCAL_LLM_URL")
            or _default_local_url()
        )
    if api_key is None:
        api_key = (
            os.environ.get(f"{preset}_API_KEY")
            or env.get(f"{preset}_API_KEY")
            or os.environ.get("LOCAL_API_KEY")
            or env.get("LOCAL_API_KEY")
            or ""
        )
    return url.rstrip("/"), api_key


def _load_question(args: argparse.Namespace) -> tuple[str, str]:
    if args.case:
        if not SWEEP_PATH.is_file():
            raise FileNotFoundError(f"Benchmark file not found: {SWEEP_PATH}")
        cases = json.loads(SWEEP_PATH.read_text(encoding="utf-8"))
        for c in cases:
            if str(c.get("id", "")).lower() == args.case.strip().lower():
                return str(c["id"]), str(c["question"]).strip()
        raise ValueError(f"Case ID {args.case!r} not found in {SWEEP_PATH}")
    if args.question_file:
        q = args.question_file.read_text(encoding="utf-8").strip()
        return args.question_file.stem, q
    if args.question:
        return "custom", args.question.strip()
    raise ValueError("Provide --case <ID>, --question <text>, or --question-file <path>")


def _load_status_entries() -> list[dict[str, Any]]:
    if not STATUS_PATH.is_file():
        return []
    data = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return list(data.get("entries") or data.get("authorities") or [])
    return list(data) if isinstance(data, list) else []


def _matching_status_notes(authority_ids: list[str], status_entries: list[dict[str, Any]]) -> str:
    if not status_entries or not authority_ids:
        return ""
    aids_low = {a.lower() for a in authority_ids}
    matched: list[dict[str, Any]] = []
    for entry in status_entries:
        aid = str(entry.get("authority_id") or "").lower()
        if aid and any(aid == x or x.startswith(aid) for x in aids_low):
            matched.append(entry)
    if not matched:
        return ""
    lines = ["## LEGAL CURRENCY WARNINGS (corpus/authority_status.json)"]
    for m in matched:
        lines.append(
            f"- {m.get('authority_id')}: status={m.get('status')} | {m.get('summary') or m.get('note') or json.dumps(m)}"
        )
    return "\n".join(lines) + "\n\n"


def _search_candidates(conn: sqlite3.Connection, question: str, top_k: int = 12) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()

    for m in re.finditer(
        r"\b(\d{1,2})\s+C\.?\s?F\.?\s?R\.?\s*(?:§§?|sections?|part)?\s*(\d+(?:\.\d+[a-z]?)?)",
        question,
        re.I,
    ):
        title, sec_or_part = m.group(1), m.group(2)
        if "." in sec_or_part:
            aid = f"{title}cfr:{sec_or_part.lower()}"
            row = conn.execute(
                "SELECT authority_id, heading FROM authorities WHERE authority_id = ? AND paragraph_path = ''",
                (aid,),
            ).fetchone()
            if row and row[0] not in seen:
                seen.add(row[0])
                hits.append({"authority_id": row[0], "title": row[1] or "", "citation": row[0], "source": "explicit_cite"})
        else:
            rows = conn.execute(
                "SELECT authority_id, heading FROM authorities WHERE authority_id LIKE ? AND paragraph_path = '' ORDER BY authority_id LIMIT 8",
                (f"{title}cfr:{sec_or_part}.%",),
            ).fetchall()
            for row in rows:
                if row[0] not in seen:
                    seen.add(row[0])
                    hits.append({"authority_id": row[0], "title": row[1] or "", "citation": row[0], "source": "explicit_part"})

    for m in re.finditer(
        r"\b(\d{1,2})\s+U\.?\s?S\.?\s?C\.?\s*(?:§§?|sections?)?\s*(\d+[a-z0-9-]*)",
        question,
        re.I,
    ):
        title, sec = m.group(1), m.group(2)
        aid = f"{title}usc:{sec.lower()}"
        row = conn.execute(
            "SELECT authority_id, heading FROM authorities WHERE authority_id = ? AND paragraph_path = ''",
            (aid,),
        ).fetchone()
        if row and row[0] not in seen:
            seen.add(row[0])
            hits.append({"authority_id": row[0], "title": row[1] or "", "citation": row[0], "source": "explicit_usc"})

    try:
        res = sc.hybrid_search(conn, question, bucket="primary", top=top_k, embed_url="")
        for h in (res.get("hits") or []):
            doc_path = str(h.get("path") or "")
            start_ln = int(h.get("start_line") or 0)
            row = conn.execute(
                "SELECT authority_id, heading FROM authorities "
                "WHERE document_path = ? AND paragraph_path = '' "
                "AND start_line <= ? AND end_line >= ? "
                "ORDER BY (end_line - start_line) ASC LIMIT 1",
                (doc_path, start_ln, start_ln),
            ).fetchone()
            if row and row[0] not in seen:
                seen.add(row[0])
                hits.append({
                    "authority_id": row[0],
                    "title": row[1] or str(h.get("heading") or ""),
                    "citation": row[0],
                    "source": "bm25",
                })
    except Exception:
        pass

    return hits[: max(top_k, len(hits))]


def _format_bundles(
    conn: sqlite3.Connection,
    authority_ids: list[str],
    status_entries: list[dict[str, Any]],
    max_chars: int,
) -> tuple[str, list[str]]:
    loaded_ids: list[str] = []
    blocks: list[str] = []

    status_block = _matching_status_notes(authority_ids, status_entries)
    if status_block:
        blocks.append(status_block)

    used = sum(len(b) for b in blocks)
    for aid in authority_ids:
        b = ai.load_authority_bundle(conn, aid)
        if not b or not b.get("primary"):
            continue
        loaded_ids.append(aid)
        parts = [f"### {aid} ({b['primary'].get('citation') or aid})\n{b['primary']['body']}"]
        for interp in b.get("interpretations") or []:
            parts.append(f"### {interp.get('authority_id') or aid + '#supp-i'}\n{interp['body']}")
        for ldef in b.get("local_definitions") or []:
            if isinstance(ldef, dict) and ldef.get("body"):
                parts.append(f"### {ldef.get('authority_id') or 'local_def'}\n{ldef['body']}")
        chunk = "\n\n".join(parts) + "\n\n"
        if used + len(chunk) > max_chars:
            remaining = max(0, max_chars - used)
            if remaining > 1000:
                blocks.append(chunk[:remaining] + "\n... [TRUNCATED TO FIT --max-context-chars] ...\n")
                used = max_chars
            break
        blocks.append(chunk)
        used += len(chunk)

    return "".join(blocks), loaded_ids


def _chat(
    url: str,
    api_key: str,
    model: str,
    system: str,
    user: str,
    *,
    temperature: float,
    max_tokens: int,
    reasoning_effort: str,
    timeout_s: int,
    top_p: float | None = None,
    presence_penalty: float | None = None,
    repeat_penalty: float | None = None,
) -> tuple[str, dict[str, Any]]:
    endpoint = f"{url}/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if reasoning_effort and reasoning_effort != "none":
        payload["reasoning_effort"] = reasoning_effort
    if top_p is not None:
        payload["top_p"] = top_p
    if presence_penalty is not None:
        payload["presence_penalty"] = presence_penalty
    if repeat_penalty is not None:
        payload["repeat_penalty"] = repeat_penalty

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    elapsed = round(time.monotonic() - t0, 2)
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = str(msg.get("content") or "")
    usage = data.get("usage") or {}
    meta = {
        "elapsed_s": elapsed,
        "finish_reason": choice.get("finish_reason"),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "model": data.get("model") or model,
    }
    return content, meta


SINGLE_SHOT_SYSTEM = """You are running the RegTest multi-stage regulatory compliance pipeline (Phase 2c — Directive Edition) sequentially on the Client Question using ONLY the verbatim regulatory text, Official Interpretations, and Legal Currency Warnings supplied below.

Execute Stages 1 through 6 in strict order:
- STAGE 1 (Controlling Authorities): Classify product/actor/transaction class and confirm the controlling primary authorities from the supplied corpus.
- STAGE 2 (Intake Decomposition): Decompose every distinct client duty into 1-6 focused sub-issues.
- STAGE 3 (Sub-Issue Drafting): Apply GATE GOVERNING_RULE (specialized rule governs exclusively; missed deadlines resolve under the specialized rule, never falling back to a carved-out general rule; specialized subpart definitions govern), GATE OPERATIONAL_PREREQUISITES (channel, timing, enumerated sub-items with actor/trigger/action/deadline/consequence, mandatory labels/zeroes/thresholds/exclusions, and cross-referenced targets), GATE LEGAL_FORCE (preserve exact modality: must / may not / may / if applicable), and GATE PINPOINTS_AND_BRANCHING (verbatim CFR & commentary hyphens like comment 18(b)(2)-1; state both branches + Missing facts when unstated).
- STAGE 4 (Self-Audit & Surgical Repair): Audit every line across CHECK 1 (Operational Completeness), CHECK 2 (Governing Rule & Definitions), CHECK 3A (Modality), CHECK 3B (Summary & Form Overrides), CHECK 3C (Conditions & Counts), CHECK 4 (Triggers/Dates/Numbers), CHECK 5 (Verbatim Pinpoints), CHECK 6 (Internal Consistency), and verify every repair across all 8 non-regression gates.
- STAGE 4.5 (Authority-First Omission Check): Check channels, enumerated sub-items, mandatory labels/thresholds, multi-step sequences, and specialized operational definitions; insert any missing concrete requirement.
- STAGE 5 (Cross-Section Contradiction Check): Spot, verify, and patch any cross-section contradiction so all sections state the winning rule consistently while preserving exact deadlines.
- LEGAL CURRENCY: For any authority flagged VACATED or STAYED, state explicitly once that the vacated/stayed amendment is not in effect, apply operative pre-existing mechanisms as governing law, and confine vacated snapshot text to a clearly labeled note.

STOP CONDITION: Output ONLY:
1. **Stage-by-Stage Audit Log** (Stage 1 authorities, Stage 2 sub-issues, Stage 4/4.5/5 defects caught and patched).
2. **Final Clean Compliance Memorandum**."""


SEQ_PROMPTS: dict[str, str] = {
    "1": """Stage 1 — Controlling-Authority Selector.
Classify the client's exact product, actor, and transaction class, then select 1 to 6 directly controlling primary authority IDs from the Candidate Authorities list below (including procedural/notice and substantive limitation/liability companions within the same regulation, excluding unrelated regimes).
Output a JSON block ```json {"selected": ["..."], "rationale": "..."} ``` followed by a brief classification note.""",

    "2": """Stage 2 — Intake Decomposition.
Extract every distinct legal question, duty, or regulatory topic in the Client Question into 1 to 6 focused sub-issues (one distinct duty per sub-issue). Map every selected primary authority that answers a client-asked duty to at least one sub-issue, naming the exact top-level subsections and definitions implicated.
Output a clean numbered list of sub-issues.""",

    "3": """Stage 3 — Sub-Issue Drafting.
Draft one complete compliance memorandum section per Stage 2 sub-issue using ONLY the supplied verbatim regulatory text, Official Interpretations, and Legal Currency Warnings.
Enforce all 4 gates:
1. GATE GOVERNING_RULE: Specialized rule governs exclusively; missed deadlines/conditions resolve under the specialized rule (never falling back to a carved-out general rule); specialized subpart definitions govern over general definitions.
2. GATE OPERATIONAL_PREREQUISITES: State exact intake/delivery channel, exact post-trigger timing, every enumerated sub-item (actor, trigger, required action/fields, deadline/duration, consequence), mandatory labels/zeroes/thresholds/exclusions, and cross-referenced targets.
3. GATE LEGAL_FORCE: Preserve exact modality (must / may not / may / not required to / if applicable) and label permissive options/examples as permissive.
4. GATE PINPOINTS_AND_BRANCHING: Copy CFR and Official Interpretation pinpoints verbatim (keep commentary hyphens intact, e.g., comment 18(b)(2)-1); state both branches and list unstated facts under **Missing facts**; follow Legal Currency rules for any vacated/stayed authority.""",

    "4": """Stage 4 — Fail-Closed Review, Surgical Repair & 8-Gate Verification.
Audit the Stage 3 draft line-by-line against the supplied verbatim authority text across CHECK 1 (Operational Completeness), CHECK 2 (Governing Rule & Definitions), CHECK 3A (Modality), CHECK 3B (Summary & Form Overrides), CHECK 3C (Conditions & Counts), CHECK 4 (Triggers/Dates/Numbers), CHECK 5 (Verbatim Pinpoints), and CHECK 6 (Internal Consistency).
Apply surgical repairs ONLY to defective lines, verify every repair across all 8 non-regression gates (actor/scope, triggers/prerequisites, actions/fields, deadlines/sequencing, exceptions/force, qualifications, legal currency, governing-rule & multi-component integrity), and output:
1. **Stage 4 Audit & Repair Log** (every defect found and fixed, or "No unsafe defects found").
2. **Updated Full Memorandum** (complete clean markdown with all repairs applied).""",

    "4.5": """Stage 4.5 — Authority-First Omission Check.
Compare the Stage 4 memorandum against the supplied verbatim authority text across 5 buckets (skipping vacated/stayed provisions):
(a) intake/delivery channels,
(b) every numbered/lettered sub-item (1)/(2)/(3) or (i)/(ii)/(iii),
(c) mandatory labels, zero/unavailable entries ($0, N/A), thresholds, and exclusions,
(d) timing rules and multi-step sequences (including later events triggering a second notice),
(e) specialized operational definitions referenced by a deadline or condition.
Insert concise bullets with verbatim pinpoints for any MISSING or STUB_ONLY item and verify each insertion passes all 8 non-regression gates. Output:
1. **Stage 4.5 Omission Log** (items inserted, or "No material omissions").
2. **Updated Full Memorandum** (complete clean markdown).""",

    "5": """Stage 5 — Cross-Section Contradiction Spotter, Verifier & Patcher.
Scan across all sections of the Stage 4.5 memorandum for pairs where staff cannot obey both instructions on the same live facts (direct rule conflicts, permissive vs. mandatory conflicts, or summary/Bottom line lines overriding specialized forms or prerequisites).
Verify each candidate against the supplied verbatim authority text using concrete boundary tests, patch every verified contradiction while preserving all unflagged obligations and exact numeric deadlines, and output:
1. **Stage 5 Contradiction Log** (verified conflicts patched, or "No cross-section contradictions").
2. **Final Clean Compliance Memorandum** (complete clean markdown).""",

    "6_fix": """Stage 6 — Deterministic Citation Lint Fix.
Fix ONLY the unverified citations or malformed commentary hyphens reported by legal_lint.py below, using ONLY verbatim citations from the supplied authority text. Preserve all legal analysis and exact deadlines unchanged. Output the complete clean final memorandum.""",
}


def _extract_selected_ids(stage1_text: str, candidates: list[dict[str, Any]]) -> list[str]:
    m = re.search(r"```json\s*(\{.*?\})\s*```", stage1_text, re.S)
    if m:
        try:
            obj = json.loads(m.group(1))
            sel = [str(x).strip() for x in (obj.get("selected") or []) if str(x).strip()]
            if sel:
                return sel
        except Exception:
            pass
    found = [c["authority_id"] for c in candidates if c["authority_id"].lower() in stage1_text.lower()]
    return found[:6] if found else [c["authority_id"] for c in candidates[:4]]


def _extract_memo_section(text: str) -> str:
    for marker in [
        "## Final Clean Compliance Memorandum",
        "**Final Clean Compliance Memorandum**",
        "## Updated Full Memorandum",
        "**Updated Full Memorandum**",
    ]:
        idx = text.find(marker)
        if idx != -1:
            return text[idx + len(marker) :].lstrip(":\n ")
    return text


def _run_stage_with_pause(
    stage_name: str,
    out_path: Path,
    system: str,
    base_user: str,
    *,
    url: str,
    api_key: str,
    model: str,
    temperature: float,
    max_tokens: int,
    reasoning_effort: str,
    timeout_s: int,
    pause: bool,
    top_p: float | None = None,
    presence_penalty: float | None = None,
    repeat_penalty: float | None = None,
) -> tuple[str, dict[str, Any], str]:
    """Run a stage turn, optionally pausing for Enter/next, 'redo <fix>', 's' (skip to lint), or 'q' (quit)."""
    feedback = ""
    while True:
        user_msg = (
            base_user
            if not feedback
            else f"{base_user}\n\n## USER REVISION INSTRUCTION\nApply this revision strictly: {feedback}"
        )
        out_text, meta = _chat(
            url, api_key, model, system, user_msg,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            timeout_s=timeout_s,
            top_p=top_p,
            presence_penalty=presence_penalty,
            repeat_penalty=repeat_penalty,
        )
        out_path.write_text(out_text + "\n", encoding="utf-8")
        print(
            f"[Stage {stage_name}] Done ({meta['elapsed_s']}s, prompt_tok={meta['prompt_tokens']}, "
            f"comp_tok={meta['completion_tokens']}, finish={meta['finish_reason']}) -> {out_path}",
            flush=True,
        )
        if not pause:
            return out_text, meta, "next"
        print(f"STAGE {stage_name} COMPLETE — Press [Enter] / 'next', 'redo <fix>', 's' (skip to lint), or 'q' (quit):")
        try:
            ans = input("> ").strip()
        except EOFError:
            return out_text, meta, "next"
        low = ans.lower()
        if low in ("", "next", "n"):
            return out_text, meta, "next"
        if low in ("q", "quit"):
            return out_text, meta, "quit"
        if low in ("s", "skip"):
            return out_text, meta, "skip"
        if low.startswith("redo"):
            feedback = ans[4:].strip() or "Revise this stage more carefully against the verbatim authority text."
            print(f"[Stage {stage_name}] Re-running with feedback: {feedback}", flush=True)
            continue
        return out_text, meta, "next"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run RegTest single-shot or sequential multi-stage prompts directly against an endpoint.")
    parser.add_argument("--mode", choices=["single", "sequential"], default="sequential", help="Execution mode (default: sequential)")
    parser.add_argument("--case", default=None, help="Benchmark case ID from evals/plumbing_sweep_100.json (e.g. S09, C24, F_i_v2a8_r)")
    parser.add_argument("--question", default=None, help="Client question text")
    parser.add_argument("--question-file", type=Path, default=None, help="Path to a text file containing the client question")
    parser.add_argument("--authorities", default=None, help="Optional comma-separated authority IDs to pin (e.g. 47cfr:64.1200,16cfr:444.3)")
    parser.add_argument("--endpoint", default="speedy", help="Preset name for <NAME>_URL / <NAME>_API_KEY in .env (default: speedy)")
    parser.add_argument("--url", default=None, help="OpenAI-compatible base URL (overrides --endpoint/.env)")
    parser.add_argument("--api-key", default=None, help="Optional Bearer API key (overrides --endpoint/.env)")
    parser.add_argument("--model", default="local", help="Model name passed in API payload (default: local)")
    parser.add_argument("--reasoning-effort", choices=["none", "low", "medium", "high"], default="medium", help="Reasoning effort (default: medium)")
    parser.add_argument("--temperature", type=float, default=None, help="Sampling temperature (default: 0.5 for high reasoning effort, 0.0 otherwise)")
    parser.add_argument("--top-p", type=float, default=None, help="Nucleus sampling top_p (default: 0.95 for high reasoning effort, unset otherwise)")
    parser.add_argument("--presence-penalty", type=float, default=None, help="Presence penalty to deter loops (default: 0.3 for high reasoning effort, unset otherwise)")
    parser.add_argument("--repeat-penalty", type=float, default=None, help="llama.cpp repeat_penalty (default: 1.05 for high reasoning effort, unset otherwise)")
    parser.add_argument("--max-tokens", type=int, default=16384, help="Max completion tokens per turn (default: 16384)")
    parser.add_argument("--max-context-chars", type=int, default=180000, help="Max corpus context characters injected (default: 180000)")
    parser.add_argument("--timeout", type=int, default=900, help="Per-request HTTP timeout in seconds (default: 900)")
    parser.add_argument("--pause", action="store_true", help="Interactive stage-gated mode: pause after each stage ('next' / 'redo <fix>' / 's' / 'q')")
    parser.add_argument("--stop-after", choices=STAGE_ORDER, default=None, help="Stop sequential execution after this stage")
    parser.add_argument("--prompt-file", type=Path, default=None, help="Optional custom system prompt file (used in --mode single)")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (default: evals/runs/speedy_<mode>_<case>_<ts>)")
    parser.add_argument("--dry-run", action="store_true", help="Print retrieved authorities and token estimate without calling the LLM")
    args = parser.parse_args()

    if args.reasoning_effort == "high":
        eff_temp = 0.5 if args.temperature is None else args.temperature
        eff_top_p = 0.95 if args.top_p is None else args.top_p
        eff_pres = 0.3 if args.presence_penalty is None else args.presence_penalty
        eff_rep = 1.05 if args.repeat_penalty is None else args.repeat_penalty
    else:
        eff_temp = 0.0 if args.temperature is None else args.temperature
        eff_top_p = args.top_p
        eff_pres = args.presence_penalty
        eff_rep = args.repeat_penalty
    low_stage_temp = 0.0 if args.temperature is None else args.temperature

    case_id, question = _load_question(args)
    url, api_key = _resolve_endpoint(args)
    status_entries = _load_status_entries()

    if not DB_PATH.is_file():
        raise FileNotFoundError(f"Missing SQLite corpus index: {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)

    try:
        candidates = _search_candidates(conn, question, top_k=12)
        if args.authorities:
            pinned = [x.strip() for x in args.authorities.split(",") if x.strip()]
        else:
            pinned = [c["authority_id"] for c in candidates[:6]]

        try:
            hop = ai.expand_one_hop_multi(conn, pinned[:4], question=question)
            hop_ids = list(hop.get("added") or []) if isinstance(hop, dict) else []
        except Exception:
            hop_ids = []
        preview_ids = list(dict.fromkeys(pinned + hop_ids))
        corpus_text, loaded_ids = _format_bundles(conn, preview_ids, status_entries, args.max_context_chars)

        print(f"Case:       {case_id}")
        print(f"Mode:       {args.mode}")
        print(f"Endpoint:   {url}")
        print(
            f"Sampling:   effort={args.reasoning_effort} | temp={eff_temp} | "
            f"top_p={eff_top_p} | presence_penalty={eff_pres} | repeat_penalty={eff_rep}"
        )
        print(f"Authorities ({len(loaded_ids)}): {', '.join(loaded_ids)}")
        print(f"Corpus:     {len(corpus_text):,} chars (~{len(corpus_text)//4:,} tokens)")

        if args.dry_run:
            print("\n[DRY RUN] No LLM request sent.")
            return 0

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_dir = args.out_dir or (ROOT / "evals" / "runs" / f"speedy_{args.mode}_{case_id}_{ts}")
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"Output dir: {out_dir}\n", flush=True)

        summary: dict[str, Any] = {
            "case_id": case_id,
            "mode": args.mode,
            "endpoint": url,
            "sampling": {
                "reasoning_effort": args.reasoning_effort,
                "temperature": eff_temp,
                "top_p": eff_top_p,
                "presence_penalty": eff_pres,
                "repeat_penalty": eff_rep,
            },
            "question": question,
            "stages": {},
        }

        if args.mode == "single":
            sys_prompt = args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else SINGLE_SHOT_SYSTEM
            user_msg = (
                f"## CLIENT QUESTION\n{question}\n\n"
                f"## VERBATIM RETRIEVED CORPUS AUTHORITIES\n{corpus_text}"
            )
            print("Running single-shot multi-stage prompt...", flush=True)
            reply, meta = _chat(
                url, api_key, args.model, sys_prompt, user_msg,
                temperature=eff_temp,
                max_tokens=args.max_tokens,
                reasoning_effort=args.reasoning_effort,
                timeout_s=args.timeout,
                top_p=eff_top_p,
                presence_penalty=eff_pres,
                repeat_penalty=eff_rep,
            )
            (out_dir / "single_shot_raw.md").write_text(reply, encoding="utf-8")
            memo = _extract_memo_section(reply)
            (out_dir / "final_memo.md").write_text(memo, encoding="utf-8")
            lint_rep = legal_lint.lint_text(memo, str(out_dir / "final_memo.md"), CORPUS_DIR, "general")
            (out_dir / "lint_report.json").write_text(json.dumps(lint_rep, indent=2), encoding="utf-8")
            summary["stages"]["single"] = meta
            summary["lint_unverified_count"] = len(lint_rep.get("unverified_citations") or [])
            (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            print(
                f"Done in {meta['elapsed_s']}s | prompt_tok={meta['prompt_tokens']} | "
                f"comp_tok={meta['completion_tokens']} | finish={meta['finish_reason']} | "
                f"lint_unverified={summary['lint_unverified_count']}"
            )
            print(f"Saved final memo -> {out_dir / 'final_memo.md'}")
            return 0

        # ── SEQUENTIAL STAGE-GATED MODE ──
        cand_text = "\n".join(f"- {c['authority_id']} ({c['citation']}) — {c['title']}" for c in candidates)

        # Stage 1
        s1_path = out_dir / "stage1_authorities.md"
        if args.authorities:
            selected_ids = [x.strip() for x in args.authorities.split(",") if x.strip()]
            s1_out = json.dumps({"selected": selected_ids, "rationale": "Pinned via --authorities"}, indent=2)
            s1_meta: dict[str, Any] = {"elapsed_s": 0.0, "pinned": True}
            s1_path.write_text(s1_out + "\n", encoding="utf-8")
            action = "next"
        else:
            print("[Stage 1] Selecting controlling authorities...", flush=True)
            s1_out, s1_meta, action = _run_stage_with_pause(
                "1", s1_path, SEQ_PROMPTS["1"],
                f"Client Question:\n{question}\n\nCandidate Authorities:\n{cand_text}",
                url=url, api_key=api_key, model=args.model,
                temperature=low_stage_temp, max_tokens=2048,
                reasoning_effort="low", timeout_s=args.timeout, pause=args.pause,
            )
            selected_ids = _extract_selected_ids(s1_out, candidates)

        try:
            hop = ai.expand_one_hop_multi(conn, selected_ids[:4], question=question)
            hop_ids = list(hop.get("added") or []) if isinstance(hop, dict) else []
        except Exception:
            hop_ids = []
        full_ids = list(dict.fromkeys(selected_ids + hop_ids))
        seq_corpus_text, seq_loaded_ids = _format_bundles(conn, full_ids, status_entries, args.max_context_chars)
        summary["stages"]["1"] = {**s1_meta, "selected": selected_ids, "loaded": seq_loaded_ids}
        print(f"[Stage 1] Loaded {len(seq_loaded_ids)} authorities ({len(seq_corpus_text):,} chars): {', '.join(seq_loaded_ids)}", flush=True)
        if action == "quit" or args.stop_after == "1":
            (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            return 0

        # Stage 2
        print("[Stage 2] Decomposing sub-issues...", flush=True)
        s2_out, s2_meta, action = _run_stage_with_pause(
            "2", out_dir / "stage2_subissues.md", SEQ_PROMPTS["2"],
            f"Client Question:\n{question}\n\nSelected Authorities: {', '.join(seq_loaded_ids)}\n\nStage 1 Notes:\n{s1_out}",
            url=url, api_key=api_key, model=args.model,
            temperature=low_stage_temp, max_tokens=2048,
            reasoning_effort="low", timeout_s=args.timeout, pause=args.pause,
        )
        summary["stages"]["2"] = s2_meta
        if action == "quit" or args.stop_after == "2":
            (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            return 0

        # Stage 3
        print("[Stage 3] Drafting sub-issues...", flush=True)
        s3_out, s3_meta, action = _run_stage_with_pause(
            "3", out_dir / "stage3_draft.md", SEQ_PROMPTS["3"],
            f"Client Question:\n{question}\n\nStage 2 Sub-Issues:\n{s2_out}\n\nVerbatim Authorities:\n{seq_corpus_text}",
            url=url, api_key=api_key, model=args.model,
            temperature=eff_temp, max_tokens=args.max_tokens,
            reasoning_effort=args.reasoning_effort, timeout_s=args.timeout, pause=args.pause,
            top_p=eff_top_p, presence_penalty=eff_pres, repeat_penalty=eff_rep,
        )
        summary["stages"]["3"] = s3_meta
        current_memo = s3_out
        if action == "quit":
            (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            return 0
        skip_to_lint = (action == "skip") or (args.stop_after == "3")

        # Stage 4
        if not skip_to_lint:
            print("[Stage 4] Reviewing, repairing, and 8-gate verifying...", flush=True)
            s4_out, s4_meta, action = _run_stage_with_pause(
                "4", out_dir / "stage4_review_repair.md", SEQ_PROMPTS["4"],
                f"Client Question:\n{question}\n\nStage 3 Draft:\n{current_memo}\n\nVerbatim Authorities:\n{seq_corpus_text}",
                url=url, api_key=api_key, model=args.model,
                temperature=eff_temp, max_tokens=args.max_tokens,
                reasoning_effort=args.reasoning_effort, timeout_s=args.timeout, pause=args.pause,
                top_p=eff_top_p, presence_penalty=eff_pres, repeat_penalty=eff_rep,
            )
            summary["stages"]["4"] = s4_meta
            current_memo = _extract_memo_section(s4_out)
            if action == "quit":
                (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
                return 0
            skip_to_lint = (action == "skip") or (args.stop_after == "4")

        # Stage 4.5
        if not skip_to_lint:
            print("[Stage 4.5] Running authority-first omission check...", flush=True)
            s45_out, s45_meta, action = _run_stage_with_pause(
                "4.5", out_dir / "stage4_5_omissions.md", SEQ_PROMPTS["4.5"],
                f"Client Question:\n{question}\n\nStage 4 Memorandum:\n{current_memo}\n\nVerbatim Authorities:\n{seq_corpus_text}",
                url=url, api_key=api_key, model=args.model,
                temperature=eff_temp, max_tokens=args.max_tokens,
                reasoning_effort=args.reasoning_effort, timeout_s=args.timeout, pause=args.pause,
                top_p=eff_top_p, presence_penalty=eff_pres, repeat_penalty=eff_rep,
            )
            summary["stages"]["4.5"] = s45_meta
            current_memo = _extract_memo_section(s45_out)
            if action == "quit":
                (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
                return 0
            skip_to_lint = (action == "skip") or (args.stop_after == "4.5")

        # Stage 5
        if not skip_to_lint:
            print("[Stage 5] Running cross-section contradiction check & patch...", flush=True)
            s5_out, s5_meta, action = _run_stage_with_pause(
                "5", out_dir / "stage5_contradictions.md", SEQ_PROMPTS["5"],
                f"Client Question:\n{question}\n\nStage 4.5 Memorandum:\n{current_memo}\n\nVerbatim Authorities:\n{seq_corpus_text}",
                url=url, api_key=api_key, model=args.model,
                temperature=eff_temp, max_tokens=args.max_tokens,
                reasoning_effort=args.reasoning_effort, timeout_s=args.timeout, pause=args.pause,
                top_p=eff_top_p, presence_penalty=eff_pres, repeat_penalty=eff_rep,
            )
            summary["stages"]["5"] = s5_meta
            current_memo = _extract_memo_section(s5_out)
            if action == "quit":
                (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
                return 0
            skip_to_lint = (action == "skip") or (args.stop_after == "5")

        # Stage 6 — Deterministic Lint (+ 1 targeted fix pass if needed)
        final_path = out_dir / "final_memo.md"
        final_path.write_text(current_memo + "\n", encoding="utf-8")
        lint_rep = legal_lint.lint_text(current_memo, str(final_path), CORPUS_DIR, "general")
        unv = lint_rep.get("unverified_citations") or []
        print(f"[Stage 6] Initial lint unverified citations: {len(unv)}", flush=True)

        if unv and not skip_to_lint:
            print("[Stage 6] Running targeted lint-fix pass...", flush=True)
            fix_out, fix_meta = _chat(
                url, api_key, args.model, SEQ_PROMPTS["6_fix"],
                f"Lint Findings:\n{json.dumps(unv, indent=2)}\n\nCurrent Memorandum:\n{current_memo}\n\nVerbatim Authorities:\n{seq_corpus_text}",
                temperature=0.0, max_tokens=args.max_tokens,
                reasoning_effort="low", timeout_s=args.timeout,
            )
            current_memo = _extract_memo_section(fix_out)
            final_path.write_text(current_memo + "\n", encoding="utf-8")
            lint_rep = legal_lint.lint_text(current_memo, str(final_path), CORPUS_DIR, "general")
            unv = lint_rep.get("unverified_citations") or []
            summary["stages"]["6_fix"] = fix_meta
            print(f"[Stage 6] Post-fix lint unverified citations: {len(unv)}", flush=True)

        (out_dir / "lint_report.json").write_text(json.dumps(lint_rep, indent=2), encoding="utf-8")
        summary["lint_unverified_count"] = len(unv)
        (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"\nSaved final memo -> {final_path}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
