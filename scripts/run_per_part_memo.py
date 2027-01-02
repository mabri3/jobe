#!/usr/bin/env python3
"""Per-part isolated compliance memo runner with deterministic code assembly (no second pass).

Splits a lettered client question (a)-(e) deterministically, runs one isolated call per part
sequentially (so shared prefix caches on local servers), and assembles the final client-ready
memorandum in Python.

Supports two modes sharing one drafting path:
  - oracle: reads explicit per-part authority slices from --slices-file JSON
  - live:   runs a lightweight research-only tool call per part to collect exact pinpoints,
            then builds clean sliced packets from SQLite for the same isolated drafting loop
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import authority_index as ai  # noqa: E402
import legal_lint  # noqa: E402
import prompt_test  # noqa: E402
import prompt_test_providers  # noqa: E402
import prompt_test_tools as pt  # noqa: E402

PER_PART_SYSTEM_PROMPT = """You are outside regulatory compliance counsel. Answer ONLY the assigned part of the client's question, using strictly the verbatim statutes, regulations, and Official Interpretations provided below. Treat every stated client fact as settled.

## Directive Legal Reasoning Gates (Execute Strictly)

### GATE 1 — DEFINITIONS, CARVE-OUTS & EXACT PARAGRAPH SCOPE
- `EXTRACT` the exact verbatim definition of every operative legal term before classifying any fact or item.
- `CHECK` every opening carve-out clause (`"Except as..."`, `"Subject to..."`, `"Notwithstanding..."`) and every nested inclusion or exclusion verbatim, and state whether each carve-out applies before applying the general rule.
- `MATCH` the exact paragraph before applying any rule (list **one** rule subsection per row in `PART_1_PLAN`):
  1. Copy the exact paragraph listed in the rule (e.g., `§ X.1(b)(2)`).
  2. Copy the exact paragraph the client's facts fall under (e.g., `§ X.1(b)(1)`).
  3. Mark `Match? = Yes` **only** when those two paragraphs are identical; otherwise mark `Match? = No` and evaluate the facts strictly under the rules that list the client's paragraph.
  4. Apply a referenced statute (`Statute Z`) **only** when its own opening condition is satisfied verbatim by a mandatory requirement in the client's governing paragraph (for example, apply a statute triggered by `"a law requires a written record"` **only** when the governing paragraph mandates writing with no oral alternative).
- *Boundary Anchor:*
  - **GOOD:** "Rule Y covers § X.1(b)(2) renewals. The client is filing a § X.1(b)(1) initial registration (`Match? = No`), so evaluate strictly under § X.1(b)(1). Statute Z applies only when a law mandates writing; because § X.1(b)(1) permits oral registration, Statute Z's condition is unmet. Apply § X.1(b)(1)'s own standards."
  - **BAD:** "Rule Y omits § X.1(b)(1), so apply Statute Z directly instead because the client chose an electronic filing."

### GATE 2 — DISTINCT TIME POINTS & INDEPENDENT STATUTORY GATES
- `SPLIT` past conduct from proposed future conduct and issue a separate verdict for each time period using only the facts and rules governing that period.
- `SEPARATE` distinct statutory or regulatory gates (e.g., disclosure content vs. delivery method; filing deadline vs. record retention; notice duty vs. substantive ban). Never collapse two independent duties into one.
- *Boundary Anchor:*
  - GOOD: "Prior billing cycles: COMPLIANT under the existing fee schedule; Proposed fee increase: requires advance change-in-terms notice before the effective date."
  - BAD: "Prior billing cycles violated the rule because the proposed future change alters account terms."

### GATE 3 — EXACT LEGAL FORCE (REQUIREMENT VS. EXAMPLE / SAFE HARBOR)
- `PRESERVE` exact statutory modality: `must` (mandatory), `may not` (prohibited), `may` / `not required to` (permissive), `reasonable` / `example` / `presumption` (illustrative benchmark, safe harbor, or rebuttable presumption).
- `LABEL` every illustrative example, safe harbor, or rebuttable presumption explicitly as such rather than a hard statutory minimum or flat cap, and never convert a permissive exception into an independent prohibition.
- *Boundary Anchor:*
  - GOOD: "The rule requires a 'reasonable' period and supplies an illustrative example as a benchmark (not a hard minimum); a much shorter window carries high compliance risk."
  - BAD: "The rule mandates a fixed minimum period" when the text labels the number an example or presumption.

### GATE 4 — PRECONDITIONS, FACT FIDELITY & INTERNAL AUDIT
- `VERIFY` every precondition of every exception, safe harbor, or recommended fix against the stated facts. If a required condition cannot be cured (e.g., ineligible entity type), propose a distinct lawful alternative with every prerequisite verified.
- `COPY` exact party names, charter types, regulation names, quoted speakers, and subsection pinpoints verbatim.
- `AUDIT` your Bottom Line, Short Answer, and Recommended Fix against your analysis before emitting: remove any fix or summary claim that contradicts your own analysis, and remove any open counsel question already answered by the facts.

## Output Contract (Exact 4 Headings — Write Once, In This Exact Order)
Emit these exact four headings in order, covering ONLY the assigned part:

### PART_1_PLAN
One compact Markdown table for this part only (one row per distinct rule or issue):
| Issue & exact fact (verbatim speakers) | Party & governing rule | Paragraph rule cites | Paragraph facts fall under | Match? (Yes/No) | Threshold / modality & verdict (by time point) |

### MEMO_SECTION
- Open directly with **Short Answer:** (1–2 sentences with `COMPLIANT`, `NON-COMPLIANT`, or `VIOLATION`, splitting past vs. future where relevant and matching your `PART_1_PLAN` table).
- Provide complete, pinpoint-cited legal analysis strictly as external legal counsel (never mention tools, searches, tables, packets, or "provided authorities").
- If this part depends on another part's coverage or threshold answer, state that assumption in one concise sentence.
- Close with **Recommended Fix:** covering forward policy/product changes plus remediation for past conduct where applicable, consistent with your `Match?` determinations above.

### BOTTOM_LINE_BULLETS
1 to 3 concise bullet points (`- ...`) summarizing the exact verdict reached in `MEMO_SECTION` for each practice or party in this part. Never contradict `MEMO_SECTION`.

### ITEMS_FOR_COUNSEL_REVIEW
Bullet list (`- ...`) of ONLY genuinely unstated client facts for this part (never ask about facts already stated in the client question) and how the legal outcome turns on each answer. If none, write `- None.`"""

LIVE_RESEARCH_SYSTEM_PROMPT = """You are a regulatory legal researcher. For the assigned part of the client question, use your RegTest tools to identify every governing statute, CFR section, and specific subsection needed to answer that part completely (including definitions, carve-outs, exceptions, and companion rules).

Procedure:
1. `SEARCH` (`search_corpus`) the issues in the assigned part.
2. `INSPECT` (`list_part_sections`) the Table of Contents of each implicated CFR Part to catch companion prohibitions, exceptions, definitions, and notice/retention rules.
3. `OUTLINE` (`get_authority_outline`) any large section to identify the exact subsections needed (e.g., `(a)`, `(b)`, `(d)`).
4. `CHECK` (`check_authority_status`) for any vacated or stayed rules.

STOP CONDITION: Do NOT write a legal memo. Output ONLY a valid JSON object matching:
{
  "slices": [
    {"authority_id": "12cfr:1006.30", "subsection": "(a)"},
    {"authority_id": "12cfr:1006.42", "subsection": ""}
  ]
}"""


def split_lettered_parts(question: str) -> Tuple[str, List[Dict[str, str]]]:
    """Deterministically split a client question on top-level (a), (b), (c)... markers."""
    text = question.strip()
    pattern = re.compile(r"(?m)^\(([a-z])\)\s+")
    matches = list(pattern.finditer(text))
    if not matches:
        return "", [{"letter": "all", "title": "Compliance Analysis", "text": text}]

    preamble = text[: matches[0].start()].strip()
    parts: List[Dict[str, str]] = []
    for idx, m in enumerate(matches):
        letter = m.group(1)
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        # Extract optional title before first colon, e.g. "(a) Coverage: ..." -> "Coverage"
        after_marker = body[len(m.group(0)) :].strip()
        title_m = re.match(r"^([^:\n]{2,80}):\s*", after_marker)
        title = title_m.group(1).strip() if title_m else f"Part ({letter})"
        parts.append({"letter": letter, "title": title, "text": body})
    return preamble, parts


def build_packet_from_slices(
    conn: sqlite3.Connection,
    slices: List[Tuple[str, str]],
    *,
    corpus_dir: Optional[Path] = None,
    include_practice_notes: bool = True,
    fact_text: str = "",
) -> Tuple[str, List[str]]:
    """Build a clean verbatim Markdown authority packet from (authority_id, subsection) pairs."""
    blocks: List[str] = []
    loaded_ids: List[str] = []
    seen: set[str] = set()
    notes_ctx = {"corpus_dir": corpus_dir or (ROOT / "corpus")}
    seen_note_ids: set[str] = set()
    for raw_aid, raw_sub in slices:
        base_id, extracted_sub = pt._resolve_authority_id(conn, str(raw_aid))
        sub = pt._normalize_subsection_tag(raw_sub or extracted_sub or "")
        tid = f"{base_id}{sub}" if sub else base_id
        if tid in seen:
            continue
        seen.add(tid)
        b = ai.load_authority_bundle(conn, tid) or ai.load_authority_bundle(conn, base_id)
        if not b:
            continue
        prim = b.get("primary") or {}
        heading = prim.get("heading") or tid
        reg_name = pt._regulation_name_for_authority(base_id)
        if reg_name and reg_name.lower() not in heading.lower():
            heading = f"{heading} [{reg_name}]"
        body = (prim.get("body") or "").strip()
        parts_sub = re.findall(r"\([^)]+\)", sub)
        if len(parts_sub) >= 2:
            nested = pt._extract_nested_paragraph(body, sub)
            if nested:
                body = nested
        interps = b.get("interpretations") or []
        if sub:
            interps = pt._filter_interpretations_for_subsection(interps, base_id, sub)
        interp_text = "\n\n".join(
            (x.get("body") or "").strip() for x in interps if (x.get("body") or "").strip()
        )
        block = f"### {tid} — {heading}\n\n{body}"
        if interp_text:
            block += f"\n\n#### Official Interpretations ({tid})\n\n{interp_text}"
        if include_practice_notes:
            matched_notes = [
                n
                for n in pt._matching_practice_notes(
                    notes_ctx, base_id, sub, fact_text=fact_text
                )
                if (n.get("id") or n.get("title")) not in seen_note_ids
            ]
            if matched_notes:
                for n in matched_notes:
                    seen_note_ids.add(n.get("id") or n.get("title"))
                banner = pt._format_practice_notes_banner(matched_notes)
                if banner:
                    block += f"\n\n#### Partner Practice Notes ({tid})\n\n{banner}"
        blocks.append(block)
        loaded_ids.append(tid)
    return "\n\n---\n\n".join(blocks), loaded_ids


def parse_part_response(raw_text: str) -> Dict[str, str]:
    """Extract the four structured blocks from a single per-part model response."""
    markers = [
        ("part1", r"#{2,3}\s*PART_1_PLAN\b[^\n]*"),
        ("bottom_line", r"#{2,3}\s*BOTTOM_LINE_BULLETS\b[^\n]*"),
        ("section", r"#{2,3}\s*MEMO_SECTION\b[^\n]*"),
        ("counsel", r"#{2,3}\s*ITEMS_FOR_COUNSEL_REVIEW\b[^\n]*"),
    ]
    positions: List[Tuple[int, int, str]] = []
    for key, pat in markers:
        m = re.search(pat, raw_text, re.I)
        if m:
            positions.append((m.start(), m.end(), key))
    positions.sort()
    out = {"part1": "", "bottom_line": "", "section": "", "counsel": ""}
    if not positions:
        out["section"] = raw_text.strip()
        return out
    for idx, (_start, end, key) in enumerate(positions):
        nxt_start = positions[idx + 1][0] if idx + 1 < len(positions) else len(raw_text)
        out[key] = raw_text[end:nxt_start].strip()
    return out


def assemble_memo(
    parts: List[Dict[str, str]],
    parsed_outputs: List[Dict[str, str]],
    *,
    to_line: str = "Client Compliance Leadership",
    from_line: str = "Outside Regulatory Compliance Counsel",
    re_line: str = "Regulatory Compliance Memorandum",
) -> Tuple[str, str]:
    """Deterministically assemble the client-ready memorandum and combined Part 1 table."""
    bl_lines: List[str] = []
    section_blocks: List[str] = []
    counsel_bullets: List[str] = []
    seen_counsel: set[str] = set()
    plan_blocks: List[str] = []

    for idx, (part, parsed) in enumerate(zip(parts, parsed_outputs), start=1):
        letter = part["letter"]
        title = part["title"]
        label = f"({letter}) {title}" if letter != "all" else title

        if parsed.get("part1"):
            plan_blocks.append(f"### Part ({letter}) — {title}\n\n{parsed['part1']}")

        bl_raw = (parsed.get("bottom_line") or "").strip()
        if bl_raw:
            bl_lines.append(f"**{label}:**")
            for ln in bl_raw.splitlines():
                s = ln.strip()
                if s:
                    bl_lines.append(s if s.startswith("-") else f"- {s}")

        sec_body = (parsed.get("section") or "").strip()
        # Strip any accidental duplicate top-level heading inside MEMO_SECTION
        sec_body = re.sub(r"^#{1,3}\s*\d+\.\s+[^\n]+\n+", "", sec_body).strip()
        section_blocks.append(f"## {idx}. {title}\n\n{sec_body}")

        c_raw = (parsed.get("counsel") or "").strip()
        for ln in c_raw.splitlines():
            s = ln.strip()
            if not s or re.match(r"^-?\s*none\.?$", s, re.I):
                continue
            norm = re.sub(r"\s+", " ", s.lstrip("-•* ").lower())
            if norm not in seen_counsel:
                seen_counsel.add(norm)
                counsel_bullets.append(s if s.startswith("-") else f"- {s}")

    memo_chunks = [
        "**MEMORANDUM**",
        f"**To:** {to_line}\n**From:** {from_line}\n**Re:** {re_line}",
        "## BOTTOM LINE\n\n" + "\n".join(bl_lines),
        "\n\n".join(section_blocks),
        "## Items for Counsel Review\n\n"
        + ("\n".join(counsel_bullets) if counsel_bullets else "- None."),
    ]
    final_memo = "\n\n".join(memo_chunks).strip() + "\n"
    combined_plan = "\n\n".join(plan_blocks).strip() + "\n" if plan_blocks else ""
    return final_memo, combined_plan


def probe_props(base_url: str) -> Dict[str, Any]:
    root_url = re.sub(r"/v1/?$", "", base_url.rstrip("/"))
    try:
        with urllib.request.urlopen(f"{root_url}/props", timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {
                "model_path": data.get("model_path"),
                "build_info": data.get("build_info"),
                "total_slots": data.get("total_slots"),
            }
    except Exception as exc:
        return {"error": str(exc)}


def run_single_call(
    state: prompt_test.PromptTestState,
    ep_id: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float,
    effort: str,
    timeout: int,
    tools_enabled: Optional[List[str]] = None,
    max_rounds: int = 1,
) -> Dict[str, Any]:
    t0 = time.time()
    req = {
        "session_id": None,
        "endpoint_id": ep_id,
        "model": model,
        "settings": {
            "temperature": temperature,
            "effort": effort,
            "max_tokens": None,
            "system_prompt": system_prompt,
            "gate_protocol": False,
            "tools_enabled": tools_enabled or [],
            "stream": True,
            "timeout": timeout,
            "max_rounds": max_rounds,
        },
        "turn": {"kind": "initial", "prompt": user_prompt},
    }
    sid = None
    current_text = ""
    last_text = ""
    usage: Dict[str, Any] = {}
    error = None
    tool_calls = 0
    for ev in prompt_test.run_chat(state, req):
        et = ev.get("event")
        d = ev.get("data") or {}
        if et == "start":
            sid = d.get("session_id") or sid
        elif et == "text_delta":
            current_text += d.get("text") or ""
            last_text = current_text
        elif et == "tool_call":
            tool_calls += 1
            current_text = ""
        elif et == "usage":
            usage = d
        elif et == "done":
            sid = d.get("session_id") or sid
        elif et == "error":
            error = d.get("message") or d.get("code") or "error"
    return {
        "session_id": sid,
        "text": last_text,
        "usage": usage,
        "tool_calls": tool_calls,
        "elapsed_s": round(time.time() - t0, 1),
        "error": error,
    }


def extract_live_slices(raw_text: str) -> List[Tuple[str, str]]:
    """Parse JSON {"slices": [{"authority_id": ..., "subsection": ...}]} from live research output."""
    m = re.search(r"\{[\s\S]*\}", raw_text)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:
        return []
    out: List[Tuple[str, str]] = []
    for item in data.get("slices") or []:
        if isinstance(item, dict) and item.get("authority_id"):
            out.append((str(item["authority_id"]), str(item.get("subsection") or "")))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Per-part isolated compliance memo runner.")
    parser.add_argument("--question-file", type=Path, required=True)
    parser.add_argument("--mode", choices=["oracle", "live"], default="oracle")
    parser.add_argument("--slices-file", type=Path, default=None, help="JSON map {letter: [[aid, sub], ...]} for oracle mode")
    parser.add_argument("--endpoint", default="speedy")
    parser.add_argument("--model", default=None)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--effort", default="high")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--prefix", default="u02_split")
    parser.add_argument("--to-line", default="Client Compliance Leadership")
    parser.add_argument("--re-line", default="Regulatory Compliance Memorandum")
    parser.add_argument(
        "--no-practice-notes",
        action="store_true",
        help="Disable corpus/practice_notes.json injection (for cold baseline tests)",
    )
    args = parser.parse_args()

    question = args.question_file.read_text(encoding="utf-8").strip()
    preamble, parts = split_lettered_parts(question)

    slices_map: Dict[str, List[Tuple[str, str]]] = {}
    if args.mode == "oracle":
        if not args.slices_file:
            raise SystemExit("--slices-file is required in oracle mode")
        raw_map = json.loads(args.slices_file.read_text(encoding="utf-8"))
        for k, v in raw_map.items():
            slices_map[k.lower()] = [(str(pair[0]), str(pair[1])) for pair in v]

    registry = prompt_test.seed_registry(models_yaml=prompt_test.DEFAULT_MODELS_YAML)
    sessions = prompt_test.SessionStore(prompt_test.DEFAULT_SESSIONS_DIR.resolve())
    state = prompt_test.PromptTestState(registry, sessions)
    endpoints = registry.list_masked()
    chosen = next((e for e in endpoints if e.get("name") == args.endpoint), endpoints[0])
    ep_id = chosen["id"]
    ep = registry.get(ep_id)
    assert ep is not None
    model = args.model or prompt_test_providers.discover(ep, force=False)["models"][0]["id"]
    props = probe_props(ep["base_url"])

    print(
        f"Per-Part Memo Runner | mode={args.mode} | endpoint={ep['name']} | model={model} | "
        f"props={json.dumps(props)} | parts={[p['letter'] for p in parts]} | runs={args.runs}",
        flush=True,
    )

    conn = sqlite3.connect(ROOT / "corpus" / ".corpus_index.sqlite")
    out_dir = ROOT / "drafts"
    out_dir.mkdir(parents=True, exist_ok=True)
    run_summaries: List[Dict[str, Any]] = []

    try:
        for run_idx in range(args.start, args.start + args.runs):
            t_run = time.time()
            print(f"\n=== RUN {run_idx}/{args.start + args.runs - 1} ===", flush=True)
            parsed_parts: List[Dict[str, str]] = []
            part_telemetry: List[Dict[str, Any]] = []
            run_failed = False

            for part in parts:
                letter = part["letter"]
                if args.mode == "oracle":
                    part_slices = slices_map.get(letter.lower(), [])
                else:
                    research_prompt = (
                        f"## Client Facts\n\n{question}\n\n"
                        f"## Assigned Part to Research\n\nAnswer ONLY part ({letter}): {part['text']}\n"
                        "Return ONLY the JSON slices object."
                    )
                    res = run_single_call(
                        state,
                        ep_id,
                        model,
                        LIVE_RESEARCH_SYSTEM_PROMPT,
                        research_prompt,
                        temperature=args.temperature,
                        effort="medium",
                        timeout=args.timeout,
                        tools_enabled=[
                            "search_corpus",
                            "list_part_sections",
                            "expand_one_hop",
                            "get_authority_outline",
                            "check_authority_status",
                        ],
                        max_rounds=15,
                    )
                    part_slices = extract_live_slices(res["text"])
                    print(
                        f"  [({letter}) research] {res['elapsed_s']}s | tools={res['tool_calls']} | "
                        f"slices={len(part_slices)} | err={res['error']}",
                        flush=True,
                    )

                auth_text, loaded_ids = build_packet_from_slices(
                    conn,
                    part_slices,
                    include_practice_notes=not args.no_practice_notes,
                    fact_text=part["text"],
                )
                # Shared prefix first (full client question) so Strata/llama-server caches it across parts
                user_prompt = (
                    f"## Client Question (Full Context)\n\n{question}\n\n"
                    f"## Assigned Part (Answer ONLY This Part)\n\n"
                    f"Answer ONLY part ({letter}) — {part['title']}. Do not analyze other parts.\n\n"
                    f"## Provided Primary Authorities (Verbatim)\n\n{auth_text}"
                )
                draft_res = run_single_call(
                    state,
                    ep_id,
                    model,
                    PER_PART_SYSTEM_PROMPT,
                    user_prompt,
                    temperature=args.temperature,
                    effort=args.effort,
                    timeout=args.timeout,
                    tools_enabled=[],
                    max_rounds=1,
                )
                usage = draft_res["usage"]
                print(
                    f"  [({letter}) draft] {draft_res['elapsed_s']:5.1f}s | sid={draft_res['session_id']} | "
                    f"pt={usage.get('prompt_tokens')} | ct={usage.get('completion_tokens')} | "
                    f"chars={len(draft_res['text'])} | auths={len(loaded_ids)} | err={draft_res['error']}",
                    flush=True,
                )
                if draft_res["error"]:
                    run_failed = True
                parsed_parts.append(parse_part_response(draft_res["text"]))
                part_telemetry.append(
                    {
                        "part": letter,
                        "session_id": draft_res["session_id"],
                        "elapsed_s": draft_res["elapsed_s"],
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "chars": len(draft_res["text"]),
                        "loaded_authorities": loaded_ids,
                        "error": draft_res["error"],
                    }
                )

            final_memo, combined_plan = assemble_memo(
                parts,
                parsed_parts,
                to_line=args.to_line,
                re_line=args.re_line,
            )
            memo_path = out_dir / f"{args.prefix}_{run_idx}.md"
            memo_path.write_text(final_memo, encoding="utf-8")
            if combined_plan:
                (out_dir / f"{args.prefix}_{run_idx}_duty_table.md").write_text(
                    combined_plan, encoding="utf-8"
                )
            lint_rep = legal_lint.lint_text(final_memo, memo_path.name, ROOT / "corpus", "general")
            total_s = round(time.time() - t_run, 1)
            print(
                f"  => RUN {run_idx} ASSEMBLED ({total_s}s) | memo={len(final_memo):,}c | "
                f"lint={lint_rep['status']} (unv={len(lint_rep['unverified_citations'])}, "
                f"leak={len(lint_rep['pipeline_leakage'])}) -> {memo_path.name}",
                flush=True,
            )
            run_summaries.append(
                {
                    "run": run_idx,
                    "elapsed_s": total_s,
                    "failed": run_failed,
                    "memo_path": str(memo_path),
                    "memo_chars": len(final_memo),
                    "lint_status": lint_rep["status"],
                    "unverified_citations": lint_rep["unverified_citations"],
                    "pipeline_leakage": lint_rep["pipeline_leakage"],
                    "parts": part_telemetry,
                }
            )
    finally:
        conn.close()

    summary_path = out_dir / f"{args.prefix}_summary.json"
    summary_path.write_text(
        json.dumps(
            {
                "mode": args.mode,
                "model": model,
                "props": props,
                "temperature": args.temperature,
                "effort": args.effort,
                "runs": run_summaries,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nDONE. Summary saved to {summary_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
