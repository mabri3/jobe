#!/usr/bin/env python3
"""Direct-to-llama-server parallel FinTech legal pipeline (zero OpenCode, zero pip deps).

Pipeline stages:
  1. Planner -> primary catalog slugs, 4 tracks, required authorities; TOC selector -> exact CFR sections
  2. SQLite section expansion + in-process hybrid BM25 / vector retrieval
  3. 4 Parallel Scouts (split 2/2 across Q and M) pick numbered passages; evidence_grounding.py copies
     those words from the text each Scout was shown, and lists each required authority still missing
  4. Zero-context Fresh Drafter (single or optional --parallel-draft 2-way split)
  5. Ordinary review (default) with optional citation repair, or verified line edits.
     --review-mode patch: one reviewer proposes replacements; split: a separate editor writes them.
     Both modes verify edits in a fresh call and roll back the batch on rejection.
     --review-mode atomic: one fresh draft per issue, independent reviews and verified edits.
     Final citation warnings and source-gap disclosures still apply in every mode.

A saved run can be replayed without any model: see replay_evidence and check_memo.

Usage:
  python3 scripts/reg_pipeline.py "Your FinTech legal question..."
  python3 scripts/reg_pipeline.py --question-file q.txt --parallel-draft --drafter q
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
LEGACY_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT / "scripts"), str(LEGACY_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import evidence_grounding as grounding
import legal_lint
import search_corpus
import targeted_review
import atomic_review

DEFAULT_MODELS_YAML = ROOT / "evals/models.yaml"
DEFAULT_PLANNER_MAX_TOKENS = 8192
DEFAULT_SCOUT_MAX_TOKENS = 8192
DEFAULT_DRAFTER_MAX_TOKENS = 32768
DEFAULT_PARALLEL_DRAFTER_MAX_TOKENS = 24576
DEFAULT_SCOUT_MAX_WORDS = 1000
DEFAULT_DRAFT_MAX_WORDS = 2200
REQUIRED_TEXT_CHARS = 24000  # per track, for required sections that ranked search missed
# The Drafter sees these titles, not the planner's own wording, which no source confirms.
TRACK_TITLES = (
    "Primary Coverage & Exclusions",
    "Primary Rules & Interpretations",
    "Exam Manuals & Supervisory Risk",
    "Recent Rulemakings & Cross-Regime",
)
THINK_RE = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)
JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def parse_models_yaml(path: Path) -> dict[str, Any]:
    """Minimal zero-dependency YAML parser for evals/models.yaml."""
    data: dict[str, Any] = {"endpoints": {}, "roles": {}}
    section = None
    cur_ep = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        key, sep, val = line.strip().partition(":")
        if not sep:
            continue
        key, val = key.strip(), val.strip()
        if indent == 0:
            section = key
            cur_ep = None
            data.setdefault(section, {})
        elif indent == 2 and section == "endpoints":
            cur_ep = key
            data["endpoints"][cur_ep] = {}
        elif indent == 4 and section == "endpoints" and cur_ep:
            if val.isdigit():
                data["endpoints"][cur_ep][key] = int(val)
            else:
                data["endpoints"][cur_ep][key] = val.strip("'\"")
        elif indent == 2 and section == "roles":
            if val.startswith("[") and val.endswith("]"):
                items = [
                    x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()
                ]
                data["roles"][key] = items
            else:
                data["roles"][key] = [val.strip("'\"")] if val else []
    return data


def _strip_think(text: str) -> str:
    return THINK_RE.sub("", text).strip()


class EndpointPool:
    """Thread-safe OpenAI-compatible HTTP client with per-endpoint slot semaphores."""

    def __init__(self, config: dict[str, Any]):
        self.endpoints: dict[str, dict[str, Any]] = {}
        self.sems: dict[str, threading.Semaphore] = {}
        self.models: dict[str, str] = {}
        self._lock = threading.Lock()
        self._rr: dict[str, itertools.cycle] = {}
        self.roles: dict[str, list[str]] = {
            k: list(v) for k, v in config.get("roles", {}).items()
        }

        for name, cfg in config.get("endpoints", {}).items():
            base = str(cfg["base_url"]).rstrip("/")
            slots = int(cfg.get("slots", 1))
            timeout = int(cfg.get("timeout", 300))
            self.endpoints[name] = {
                "base_url": base,
                "slots": slots,
                "timeout": timeout,
                "model": cfg.get("model"),
            }
            self.sems[name] = threading.Semaphore(max(1, slots))

    def override_role(self, role: str, names_csv: str | None) -> None:
        if not names_csv:
            return
        names = [x.strip() for x in names_csv.split(",") if x.strip()]
        for n in names:
            if n not in self.endpoints:
                raise ValueError(
                    f"Unknown endpoint {n!r} for role {role!r}; available: {sorted(self.endpoints)}"
                )
        self.roles[role] = names

    def pick(self, role: str, idx: int | None = None) -> str:
        candidates = self.roles.get(role) or list(self.endpoints.keys())
        if not candidates:
            raise ValueError(f"No endpoints configured for role {role!r}")
        if idx is not None:
            return candidates[idx % len(candidates)]
        with self._lock:
            if role not in self._rr:
                self._rr[role] = itertools.cycle(candidates)
            return next(self._rr[role])

    def _resolve_model(self, ep_name: str) -> str:
        with self._lock:
            if ep_name in self.models:
                return self.models[ep_name]
        ep = self.endpoints[ep_name]
        if ep.get("model"):
            model_id = str(ep["model"])
        else:
            model_id = "local-model"
            try:
                req = urllib.request.Request(f"{ep['base_url']}/models")
                with urllib.request.urlopen(req, timeout=10) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    items = payload.get("data") or []
                    if items and items[0].get("id"):
                        model_id = str(items[0]["id"])
            except Exception:
                pass
        with self._lock:
            self.models[ep_name] = model_id
        return model_id

    def chat(
        self,
        ep_name: str,
        system: str,
        user: str,
        *,
        temperature: float = 0.1,
        max_tokens: int = 8192,
        retries: int = 1,
        fast_json: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        ep = self.endpoints[ep_name]
        model_id = self._resolve_model(ep_name)
        url = f"{ep['base_url']}/chat/completions"
        payload = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if fast_json:
            payload["response_format"] = {"type": "json_object"}
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        body = json.dumps(payload).encode("utf-8")

        last_err: Exception | None = None
        for attempt in range(retries + 1):
            t0 = time.monotonic()
            with self.sems[ep_name]:
                try:
                    req = urllib.request.Request(
                        url, data=body, headers={"Content-Type": "application/json"}
                    )
                    with urllib.request.urlopen(req, timeout=ep["timeout"]) as resp:
                        raw = json.loads(resp.read().decode("utf-8"))
                    choice = raw["choices"][0]
                    msg = choice["message"]
                    content = _strip_think(str(msg.get("content") or ""))
                    if not content and msg.get("reasoning_content"):
                        content = _strip_think(str(msg["reasoning_content"]))
                    meta = {
                        "endpoint": ep_name,
                        "model": model_id,
                        "elapsed_s": round(time.monotonic() - t0, 2),
                        "retries": attempt,
                        "finish_reason": choice.get("finish_reason"),
                        "usage": raw.get("usage") or {},
                    }
                    return content, meta
                except Exception as exc:
                    last_err = exc
                    if attempt < retries:
                        time.sleep(2.0)
        raise RuntimeError(f"Endpoint {ep_name} ({url}) failed: {last_err}")


def hybrid_search_ids(
    corpus_dir: Path,
    query: str,
    bucket: str | None = None,
    doc: str | None = None,
    top: int = 6,
    commentary_docs: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Run in-process Hybrid BM25 + Vector RRF search against corpus/.corpus_index.sqlite."""
    db_path = corpus_dir / ".corpus_index.sqlite"
    if not db_path.exists():
        return []
    conn = sqlite3.connect(db_path)
    fts_q, _ = search_corpus.build_fts_query(query, expand=True)
    # Restrict both rankings before taking top-k: primary text otherwise crowds
    # out the official interpretations of the very same section.
    where, params = [], []
    if bucket in search_corpus.BUCKETS:
        where.append("c.bucket = ?")
        params.append(bucket)
    if commentary_docs:
        where.append("c.doc IN (" + ",".join("?" for _ in commentary_docs) + ")")
        params.extend(commentary_docs)
        where.append(
            "(c.path LIKE '%supplement%' OR c.path LIKE '%appendix_e%comment%')"
        )
    elif doc:
        where.append("(c.doc LIKE ? OR c.path LIKE ?)")
        params.extend([f"%{doc}%", f"%{doc}%"])
    filters = " AND ".join(where) or "1"

    try:
        bm25_rows = conn.execute(
            f"""
            SELECT c.id FROM chunks_fts
            JOIN chunks c ON c.id = chunks_fts.rowid
            WHERE chunks_fts MATCH ? AND {filters}
            ORDER BY bm25(chunks_fts, 4.0, 1.0, 2.0)
            LIMIT ?
            """,
            [fts_q, *params, max(top * 5, 25)],
        ).fetchall()
    except sqlite3.OperationalError:
        bm25_rows = []

    scores: dict[int, float] = {}
    for rank, (cid,) in enumerate(bm25_rows, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (60.0 + rank)

    vec_count = conn.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0]
    embed_url = search_corpus.default_embed_url() if vec_count > 0 else None
    if vec_count > 0 and embed_url:
        try:
            raw_q = search_corpus.fetch_embeddings(
                [f"search_query: {query}"], embed_url, "nomic-embed-text", timeout=5
            )[0]
            v_rows = conn.execute(
                f"SELECT v.chunk_id, v.vec FROM chunk_vectors v JOIN chunks c ON c.id = v.chunk_id WHERE {filters}",
                params,
            ).fetchall()
            if v_rows:
                import math
                import struct

                norm = math.sqrt(sum(x * x for x in raw_q)) or 1.0
                q_list = [x / norm for x in raw_q]
                fmt = f"<{len(q_list)}e"
                scored = [
                    (sum(a * b for a, b in zip(q_list, struct.unpack(fmt, r[1]))), r[0])
                    for r in v_rows
                ]
                scored.sort(key=lambda t: t[0], reverse=True)
                for rank, (_, cid) in enumerate(scored[: max(top * 5, 25)], start=1):
                    scores[cid] = scores.get(cid, 0.0) + 1.0 / (60.0 + rank)
        except Exception:
            pass

    ranked = sorted(scores, key=lambda cid: scores[cid], reverse=True)[:top]
    out: list[dict[str, Any]] = []
    for cid in ranked:
        row = conn.execute(
            "SELECT id, bucket, doc, path, heading, start_line, end_line, body FROM chunks WHERE id = ?",
            (cid,),
        ).fetchone()
        if row:
            out.append(
                {
                    "id": row[0],
                    "bucket": row[1],
                    "doc": row[2],
                    "path": row[3],
                    "heading": row[4],
                    "start_line": row[5],
                    "end_line": row[6],
                    "body": row[7],
                }
            )
    conn.close()
    if not out and doc and not commentary_docs:
        return hybrid_search_ids(corpus_dir, query, bucket=bucket, doc=None, top=top)
    return out


def expand_chunk_text(
    corpus_dir: Path,
    hit: dict[str, Any],
    full_section: bool,
    max_section_chars: int = 22000,
) -> tuple[str, tuple[str, str, int, int]]:
    """Return formatted excerpt text and a dedup key (path, heading, start_line, end_line)."""
    if not full_section:
        key = (hit["path"], hit["heading"], hit["start_line"], hit["end_line"])
        txt = f"=== {hit['path']}:{hit['start_line']}-{hit['end_line']} | {hit['heading']} ===\n{hit['body']}"
        return txt, key
    conn = sqlite3.connect(corpus_dir / ".corpus_index.sqlite")
    is_usc = "usc" in hit["path"].lower()
    if is_usc:
        rows = conn.execute(
            "SELECT id, start_line, end_line, body FROM chunks WHERE path = ? ORDER BY id",
            (hit["path"],),
        ).fetchall()
        # A statute file may hold multiple sections. Repeated headings for the same
        # section (document title and statutory heading) are a single boundary.
        starts = []
        for index, row in enumerate(rows):
            match = legal_lint.SECTION_HEADINGS["U.S.C."].match(row[3])
            if match:
                number = match[1].lower().replace("–", "-")
                if not starts or starts[-1][1] != number:
                    starts.append((index, number))
        siblings = rows
        for i, (start, number) in enumerate(starts):
            stop = starts[i + 1][0] if i + 1 < len(starts) else len(rows)
            if rows[start][0] <= hit["id"] <= rows[stop - 1][0]:
                siblings = rows[start:stop]
                break
    elif hit["heading"].startswith("§") and "appendix" not in hit["path"].lower():
        # A figure or standalone notice can split a section into multiple
        # headings. Stop at the next section (including reserved ranges).
        siblings = conn.execute(
            """SELECT id, start_line, end_line, body FROM chunks
               WHERE path = :path AND bucket = 'primary' AND doc = :doc
                 AND id >= (SELECT MIN(id) FROM chunks WHERE path = :path AND heading = :heading)
                 AND id < COALESCE((SELECT MIN(id) FROM chunks
                     WHERE path = :path AND id > :id AND heading LIKE '§%' AND heading != :heading),
                     9223372036854775807)
               ORDER BY id""",
            hit,
        ).fetchall()
    else:
        siblings = conn.execute(
            "SELECT id, start_line, end_line, body FROM chunks WHERE path = ? AND heading = ? ORDER BY id",
            (hit["path"], hit["heading"]),
        ).fetchall()
    conn.close()
    if not siblings:
        if "body" not in hit:
            raise ValueError(
                f"Section no longer indexed: {hit['path']} | {hit['heading']}"
            )
        key = (hit["path"], hit["heading"], hit["start_line"], hit["end_line"])
        txt = f"=== {hit['path']}:{hit['start_line']}-{hit['end_line']} | {hit['heading']} ===\n{hit['body']}"
        return txt, key
    label_heading = hit["path"].rsplit("/", 1)[-1] if is_usc else hit["heading"]
    if is_usc and (len(starts) > 1 or not re.search(r"_usc_[\da-z–-]+\.md$", label_heading, re.IGNORECASE)) and starts:
        label_heading = f"§ {number}"
    full_body = "\n\n".join(r[3] for r in siblings)
    if len(full_body) <= max_section_chars:
        s0, e1 = siblings[0][1], siblings[-1][2]
        key = (hit["path"], label_heading, s0, e1)
        return (
            f"=== {hit['path']}:{s0}-{e1} | {label_heading} [FULL SECTION] ===\n{full_body}",
            key,
        )
    # Mega-section (e.g., 47 CFR § 64.1200): return a contiguous window centered on the matched chunk
    pos = next((i for i, r in enumerate(siblings) if r[0] == hit["id"]), 0)
    lo = hi = pos
    total = len(siblings[pos][3])
    while True:
        grew = False
        if (
            hi + 1 < len(siblings)
            and total + len(siblings[hi + 1][3]) + 2 <= max_section_chars
        ):
            hi += 1
            total += len(siblings[hi][3]) + 2
            grew = True
        if lo - 1 >= 0 and total + len(siblings[lo - 1][3]) + 2 <= max_section_chars:
            lo -= 1
            total += len(siblings[lo][3]) + 2
            grew = True
        if not grew:
            break
    window = siblings[lo : hi + 1]
    s0, e1 = window[0][1], window[-1][2]
    body = "\n\n".join(r[3] for r in window)
    key = (hit["path"], label_heading, s0, e1)
    return (
        f"=== {hit['path']}:{s0}-{e1} | {label_heading} [SECTION WINDOW] ===\n{body}",
        key,
    )


PLANNER_SYSTEM = """You are a FinTech regulatory research planner. Use the question and the supplied corpus catalog to return ONLY valid JSON.
Choose 1–4 distinct primary_docs by exact slug from Primary Regulations, most important first. Identify all directly governing CFR parts including overlapping channel-specific rules. Their headings will be available for exact retrieval. Check single-section previews for independent restrictions on each proposed activity or technology. Include relevant statutes in queries even if they do not have a table of contents.
Plan exactly four retrieval tracks in this order:
1. Primary definitions, coverage, actor and product scope, exclusions. Search for defined terms even where their everyday meaning seems obvious. Include interpretations about the factual boundaries of coverage.
2. Substantive duties, general prohibitions, exceptions, timing, disclosures, delivery and record retention. Target Supplement I or Appendix E commentary with the specific facts, combinations of actions, and edge cases in the question.
3. Relevant supervisory and examination manuals. Search for the applicable agency, product and module, focusing on testing of the conduct at issue.
4. Independent regimes triggered by the actual parties, claims, channels or transactions, plus recent rulemakings. Consider statutory overlays, electronic consent, and changes in legal status. Use the catalog to resolve names and slugs.
List in required_authorities every statute, regulation and manual the answer depends on, with the number of the track that needs it. Give the U.S.C. or C.F.R. citation, or the exact slug if it has none. Include authorities the catalog lacks: the program reports them as missing. Never leave one out, list a related source in its place, or say what it provides.
Avoid regimes linked only by a shared word or type of institution. Use 3–4 focused queries per track. For doc, use an exact catalog slug or "". Use only buckets "primary", "exam_manuals", or "". In focus, name the subjects a Scout should look for, never the wording of a rule or a legal conclusion.
JSON shape (repeat the track object four times):
{
  "primary_docs": ["exact primary catalog slug"],
  "required_authorities": [{"citation": "15 U.S.C. § 1234(a)", "track": 4}],
  "tracks": [
    {
      "name": "short track title",
      "focus": "subjects to look for",
      "queries": [{"query": "targeted legal terms", "bucket": "primary", "doc": "exact catalog slug"}]
    }
  ]
}"""

SECTION_SYSTEM = """Select controlling CFR sections for the question from this table of contents.
Return ONLY one JSON object: {"track_1": ["title:part.section"], "track_2": ["title:part.section"]}.
Copy ONLY the IDs to the left of | (e.g. "12:1234.5"), never the heading text. Use 8–14 DISTINCT IDs TOTAL across both lists. Aim for 12–14 including companion sections; if fewer than 8 exist, return them all. No ranges, subsections, commentary or explanations.
Track 1: coverage, definitions, exclusions, entity and channel scope, conditions for applying the rules.
Track 2: substantive duties, exceptions, timing, thresholds and adjustments, notices, delivery, retention, liability.
Cover every question and its conditional branches. Look beyond obvious headings: include short implementation provisions, miscellaneous rules, initial disclosures, sending requirements and record retention where relevant. Include companion sections needed to apply a rule correctly. Prioritize governing parts over tangential ones."""

SCOUT_SYSTEM = """You are a legal research Scout. Choose the passages that decide the user's question. A program copies each passage you choose into the evidence, word for word and with its citation. Nobody reads anything else you write, so do not quote, summarize or explain the law.
Each excerpt opens with a label that gives its ID and citation. Each passage in it, usually one paragraph, opens with its address, such as [S99.4]. Return ONLY one JSON object:
{{"passages": ["S99.4", "S99.6-9"], "missing": []}}
- passages: the addresses you choose. Use only addresses printed in the excerpts. A range takes every passage from the first number to the last, within one excerpt.
- missing: authorities that would decide the question but are not in the excerpts. Write only the citation, such as "15 U.S.C. § 1234". Leave out any that the request already marks SOURCE_NOT_FOUND.
The excerpts come from a search, so some or all of them may not bear on the question. Choose only passages that do. If none do, return an empty passages list. That is a correct answer. Never choose a related provision to stand in for a missing one.
Choose what decides the user's actual questions, including each channel and conditional alternative. In priority order:
- Coverage, definitions, exclusions, triggering facts, and any general prohibition that still applies outside a narrower numerical test. For each object or act in the question, choose the base definition as well as any specialized version. Where the transaction changes form, parties, or medium, choose the definitions for BOTH forms, any equivalence rule and its limits.
- Operative duties, mandatory or optional: the passage that says WHEN a notice or other requirement applies, what it must contain, and every condition and exception to it.
- Specific timelines, dollar limits, consent, delivery, opt-out, retention, defenses, and official interpretations or examples that clarify the disputed facts.
When you choose a list item, the program adds the words that introduce the list. A passage that ends in a colon or dash runs on into the list below it, so choose the items you need too, including an exception that cuts against the expected answer.
The passages you choose may total at most {scout_max_words} words. Prefer the decisive passages of every relevant excerpt over long ranges from the first one. Other Scouts handle other tracks."""

APPLICATION_RULES = """For each question, identify the covered actor, instrument, channel, triggering event and legal consequence. Apply the definition and all prerequisites before announcing the result.
- Before applying any rule, identify exactly what each party receives or does at each stage. Trace any change in form, medium or actor. Test the base definition, not just a specialized term. Resolve "this subpart" with the citation headings. Never carry an equivalence or special definition into another subpart without express authority. Resolve contrary scope evidence in the conclusion before calculating downstream deadlines.
- An unknown predicate remains unknown. Do not turn a related fact into a defined legal status or infer affirmative coverage merely because one exclusion fails. State the alternative outcomes and exactly what would decide them.
- Separate binding law, contractual terms, nonbinding guidance and prudent controls. A provision outside its scope cannot create a mandatory floor. For an optional or contractual benchmark, lead with what actually governs, then calculate results only under clearly labeled assumptions. A permitted minimum or maximum is not an actual policy setting.
- For each duty, identify the precise trigger from the lead-in, limits and exceptions. Test both sides of each condition, including 'each' and 'any'. Distinguish a baseline prohibition from a numeric presumption, safe harbor, defense or illustration. Distinguish required content from optional format or delivery methods. Identify which channel each rule reaches.
- The supplied quotations are the whole record. State a rule, number, deadline or exception only if a quotation says it, and never fill a gap from general knowledge. SOURCE_NOT_FOUND and NOT_QUOTED mark authorities whose text you do not have. Do not say what they require or rest the point on a related provision: say which question stays open, and write [UNVERIFIED — COUNSEL CHECK] right after the authority's name. "…" at either end of a quotation marks words left out of the sentence, which may hold a condition or exception. A list item quoted without its lead-in does not show what the list requires or excludes. "List items not quoted" counts the items left out of that list, which may add a condition or exception. Do not guess either.
- Answer only material issues. Use exact pinpoints only when supported by the quoted language; otherwise cite the verified parent. Avoid speculation, invented facts and extraneous checklists. Carry every condition through to the first sentence, implementation advice and customer copy."""

DRAFTER_SYSTEM = """You are senior regulatory and product counsel. Write a concise answer to the user's specific questions from the supplied quotations.
1. Lead with the actual answer for each issue. If the facts cannot establish a deadline, legal status or permission, identify the missing fact in the conclusion and give conditional results. State the source and assumptions behind any calculation.
2. For mixed products or parties, map each claim, obligation, exclusion and control to the product, entity and transaction it covers. For communications distinguish content, timing, frequency, channel, delivery, consent and records where relevant.
3. Cite primary authority for binding rules. Use official interpretations to resolve ambiguous applications. Distinguish in-force requirements, phased compliance, withdrawals and contested guidance. Identify supervisory materials by manual and module; label recommendations accurately.
4. Use only the supplied evidence for citations. Do not cite internal tools, packets, filenames or page numbers. State limitations in plain legal language.
5. Organize the memo with these headings, keeping supporting sections proportionate to the question:
   - ## Executive Conclusion & Ship Blockers
   - ## Primary Regulatory Analysis
   - ## Supervisory / Exam Risk Findings
   - ## Gating Facts to Confirm
   - ## Concrete Product & Copy Redlines
6. Provide directly applicable operational steps; avoid unrelated legal advice. No placeholders, preambles or tool tags. Stay under {draft_max_words} words; a focused answer may be much shorter.""" + "\n\n" + APPLICATION_RULES

PARALLEL_DRAFTER_A_SYSTEM = (
    DRAFTER_SYSTEM
    + "\n\nPARALLEL SECTION ASSIGNMENT: Write ONLY these two sections completely and thoroughly:\n"
    "1. ## Executive Conclusion & Ship Blockers\n"
    "2. ## Primary Regulatory Analysis\n"
    "Do NOT write Supervisory/Exam Risk Findings, Gating Facts, or Redlines (handled by a parallel drafter)."
)

PARALLEL_DRAFTER_B_SYSTEM = (
    DRAFTER_SYSTEM
    + "\n\nPARALLEL SECTION ASSIGNMENT: Write ONLY these three sections completely and thoroughly:\n"
    "1. ## Supervisory / Exam Risk Findings\n"
    "2. ## Gating Facts to Confirm\n"
    "3. ## Concrete Product & Copy Redlines\n"
    "Do NOT write Executive Conclusion or Primary Regulatory Analysis (handled by a parallel drafter)."
)

REPAIR_SYSTEM = """You are a precise legal citation editor.
Fix ONLY the specific unverified citations flagged by the deterministic linter in the draft below.
- If a subsection does not exist in the verbatim evidence, replace it with the exact verified subsection from the evidence or cite the verified parent section.
- If the source itself is not in the evidence, do not supply another citation from memory. Delete the citation together with every statement that rests on it. If the memo must name the source as an open question, write [UNVERIFIED — COUNSEL CHECK] right after it.
- Keep every statement that a source is missing or unverified.
- Do NOT delete legal analysis that the evidence supports, do NOT add contradictory paragraphs, and do NOT add any preamble or explanation.
- Return ONLY the complete, repaired Markdown document."""

REVIEWER_SYSTEM = """You are an independent regulatory partner. Audit the draft against the original question and verbatim source quotations. Return ONLY the complete corrected Markdown memo under {draft_max_words} words.
1. Independently work out the answer to each question from the evidence before accepting the draft. Confirm definitions in the right part, subpart and time period. A label, elapsed interval or related status is not interchangeable with a legal predicate.
2. Test whether each conclusion still holds if a missing fact changes. Check actor, channel, event, order of events, scope of exceptions, and whether a duty is mandatory, discretionary or conditional. Preserve important protections that coexist with narrower tests.
3. Recompute thresholds and clocks, including units, aggregation, starting event, calendar assumptions and release timing. Check conjunctions, disjunctions, quantifiers and negated exceptions against the actual quotation.
4. Correct unsupported claims in the executive answer itself and everywhere downstream, including controls and proposed copy. Check citations against the text they support. Restore omitted controlling conditions. Remove tangential material or speculation. Delete a claim that no quotation supports instead of supplying authority for it, and keep every statement that a source is missing or unverified.""" + "\n\n" + APPLICATION_RULES

def _json_object(text: str) -> dict[str, Any]:
    m = JSON_BLOCK_RE.search(text)
    raw = m.group(1).strip() if m else text.strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1:
        raw = raw[start : end + 1]
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        return {}


def _parse_plan_json(
    text: str, question: str, index_md: str
) -> tuple[list[dict[str, Any]], list[str], bool]:
    obj = _json_object(text)
    tracks = obj.get("tracks")
    if (
        isinstance(tracks, list)
        and len(tracks) == 4
        and all(
            isinstance(t, dict)
            and isinstance(t.get("queries"), list)
            and all(isinstance(q, dict) for q in t["queries"])
            for t in tracks
        )
    ):
        primary = index_md.partition("## Primary Regulations")[2].partition("\n## ")[0]
        catalog = set(re.findall(r"^- `([^`]+)`", primary, re.MULTILINE))
        requested = obj.get("primary_docs")
        docs = (
            [d for d in requested if isinstance(d, str) and d in catalog]
            if isinstance(requested, list)
            else []
        )
        # Older plans still carry catalog slugs in the two primary tracks.
        if not docs:
            docs = [
                q["doc"]
                for t in tracks[:2]
                for q in t["queries"]
                if isinstance(q.get("doc"), str) and q["doc"] in catalog
            ]
        return tracks, list(dict.fromkeys(docs))[:4], False
    # Safe fallback if planner JSON is malformed
    return (
        [
            {
                "name": TRACK_TITLES[0],
                "focus": "Coverage, definitions, exclusions, entity scope",
                "queries": [{"query": question[:180], "bucket": "primary", "doc": ""}],
            },
            {
                "name": TRACK_TITLES[1],
                "focus": "Substantive rules, timelines, Supplement I",
                "queries": [
                    {
                        "query": f"{question[:140]} Supplement I Official Interpretations",
                        "bucket": "primary",
                        "doc": "",
                    }
                ],
            },
            {
                "name": TRACK_TITLES[2],
                "focus": "Applicable supervisory guidance and examination procedures",
                "queries": [
                    {"query": question[:180], "bucket": "exam_manuals", "doc": ""}
                ],
            },
            {
                "name": TRACK_TITLES[3],
                "focus": "Recent rulemakings and overlapping statutes",
                "queries": [
                    {
                        "query": question[:140],
                        "bucket": "exam_manuals",
                        "doc": "recent_rulemakings",
                    }
                ],
            },
        ],
        [],
        True,
    )


def section_toc(corpus_dir: Path, primary_docs: list[str]) -> dict[str, dict[str, Any]]:
    """Map title:part.section to the first chunk of each selectable CFR section."""
    db = corpus_dir / ".corpus_index.sqlite"
    toc = {}
    if not primary_docs or not db.exists():
        return toc
    with closing(sqlite3.connect(db)) as conn:
        for doc in primary_docs:
            # USC statutes have nested headings and remain path-based hybrid hits.
            title, sep, _ = doc.partition("_cfr_")
            if not sep:
                continue
            rows = conn.execute(
                """SELECT path, heading, MIN(id) FROM chunks
                   WHERE bucket = 'primary' AND doc = ? AND heading LIKE '§%'
                     AND LOWER(path) NOT LIKE '%supplement%' AND LOWER(path) NOT LIKE '%appendix%'
                     AND heading NOT LIKE '%[Reserved]%'
                   GROUP BY path, heading ORDER BY MIN(id)""",
                (doc,),
            )
            for path, heading, cid in rows:
                match = re.match(r"§\s*(\d+\.[0-9A-Za-z.-]*[0-9A-Za-z])(?=\s|$)", heading)
                if match:
                    key = f"{title}:{match[1]}"
                    toc[key] = {"id": cid, "doc": doc, "path": path, "heading": heading}
    return toc


def catalog_previews(corpus_dir: Path, index_md: str) -> str:
    """Make numeric single-section slugs recognizable without hard-coded aliases."""
    primary = index_md.partition("## Primary Regulations")[2].partition("\n## ")[0]
    docs = re.findall(r"^- `(\d+_cfr_[^`]+)`", primary, re.MULTILINE)
    db = corpus_dir / ".corpus_index.sqlite"
    if not docs or not db.exists():
        return ""
    lines = []
    with closing(sqlite3.connect(db)) as conn:
        for doc in docs:
            rows = conn.execute(
                """SELECT MIN(id), heading FROM chunks WHERE bucket = 'primary'
                   AND doc = ? AND heading LIKE '§%' AND path NOT LIKE '%supplement%'
                   AND path NOT LIKE '%appendix%' GROUP BY path, heading LIMIT 2""",
                (doc,),
            ).fetchall()
            if len(rows) == 1:
                body = conn.execute("SELECT body FROM chunks WHERE id = ?", (rows[0][0],)).fetchone()[0]
                lines.append(f"{doc}: {' '.join(body.split())[:450]}")
    return "\n".join(lines)


def section_context(conn: sqlite3.Connection, hit: dict[str, Any], after: int | None):
    """Recover the parent heading and a bounded continuation of long definition lists."""
    row = conn.execute(
        """SELECT heading FROM chunks WHERE bucket = 'primary' AND doc = :doc
           AND path = :path AND id < :id AND heading LIKE 'Subpart %' ORDER BY id DESC LIMIT 1""",
        hit,
    ).fetchone()
    parent = row[0] if row else ""
    tail = []
    if after is not None and re.search(r"\bdefinitions?\b", hit["heading"], re.IGNORECASE):
        remaining = 22000
        for start, end, body in conn.execute(
            """SELECT start_line, end_line, body FROM chunks WHERE bucket = 'primary'
               AND doc = :doc AND path = :path AND heading = :heading AND start_line > :after
               AND id < COALESCE((SELECT MIN(id) FROM chunks WHERE path = :path
                   AND id > :id AND heading LIKE '§%' AND heading != :heading), 9223372036854775807)
               ORDER BY id""", {**hit, "after": after}
        ):
            if len(body) > remaining:
                break
            tail.append((start, end, body))
            remaining -= len(body) + 2
    return parent, tail


def citation_headings(spans: list[dict[str, Any]]) -> str:
    """Send the source hierarchy with quotations so 'this subpart' is unambiguous."""
    lines = []
    for span in spans:
        title = span["doc"].partition("_")[0]
        parent = span["subpart"]
        lines.append(f"{title} CFR {parent + ' | ' if parent else ''}{span['heading']}")
    if not lines:
        return ""
    return "CFR citation headings (scope of 'this subpart'; headings alone establish no duties):\n" + "\n".join(lines)


def matching_interpretations(corpus_dir: Path, docs: tuple[str, ...], question: str) -> list[dict[str, Any]]:
    """Find official interpretation headings that name the exact activity in the question."""
    def phrases(text):
        words = re.findall(r"[a-z0-9]+", text.lower())
        return set(zip(words, words[1:], words[2:]))

    requested = phrases(question)
    if not requested or not docs:
        return []
    matches = []
    with closing(sqlite3.connect(corpus_dir / ".corpus_index.sqlite")) as conn:
        conn.row_factory = sqlite3.Row
        for doc in docs:
            for row in conn.execute(
                """SELECT MIN(id) AS cid, heading FROM chunks WHERE bucket = 'primary' AND doc = ?
                   AND (path LIKE '%supplement%' OR path LIKE '%appendix_e%comment%')
                   GROUP BY path, heading ORDER BY cid""", (doc,)
            ):
                overlap = phrases(row["heading"]) & requested
                if overlap:
                    matches.append((-len(overlap), row["cid"]))
        return [dict(conn.execute("SELECT * FROM chunks WHERE id = ?", (cid,)).fetchone())
                for _, cid in sorted(matches)[:3]]


def select_sections(
    pool: EndpointPool,
    question: str,
    toc: dict[str, dict[str, Any]],
    max_tokens: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Only TOC keys can become hits; the model never supplies a path, SQL or source text."""
    if not toc:
        return [], {"skipped": True, "fallback": "no CFR headings"}
    rows = {f"{key} | {hit['heading']}": key for key, hit in toc.items()}
    headings = "\n".join(rows)
    ep = pool.pick("planner")
    try:
        text, meta = pool.chat(
            ep,
            SECTION_SYSTEM,
            f"Question:\n{question}\n\nCFR table of contents:\n{headings}\n\n"
            f"Return {min(8, len(toc))}–{min(14, len(toc))} different IDs across the two tracks.",
            temperature=0.0,
            max_tokens=min(max_tokens, 4096),
            fast_json=True,
            retries=0,
        )
    except RuntimeError as exc:
        return [], {"endpoint": ep, "fallback": str(exc)}
    obj = _json_object(text)
    selected = {}
    for track in (1, 2):
        keys = obj.get(f"track_{track}")
        if isinstance(keys, list):
            for item in keys:
                if not isinstance(item, str):
                    continue
                # Some endpoints copy an entire TOC row. Accept it only verbatim.
                key = rows.get(item, item)
                if key in toc and key not in selected and len(selected) < 14:
                    selected[key] = {**toc[key], "section": key, "track": track}
    if meta.get("finish_reason") == "length" or len(selected) < min(8, len(toc)):
        return [], {
            **meta,
            "fallback": f"incomplete selection ({len(selected)} valid IDs)",
        }
    return list(selected.values()), {**meta, "fallback": False}


def commentary_lead(corpus_dir: Path, hit: dict[str, Any]) -> dict[str, Any] | None:
    """Return the opening chunk when search finds a later example under a numbered heading."""
    if not re.search(r"\d+\(", hit["heading"]):
        return None
    with closing(sqlite3.connect(corpus_dir / ".corpus_index.sqlite")) as conn:
        conn.row_factory = sqlite3.Row
        first = conn.execute(
            """SELECT * FROM chunks WHERE bucket = 'primary' AND doc = :doc AND path = :path
               AND heading = :heading AND id < :id ORDER BY id LIMIT 1""",
            hit,
        ).fetchone()
    return dict(first) if first else None


def gather_track_raw(
    corpus_dir: Path,
    track: dict[str, Any],
    max_chars: int = 36000,
    *,
    commentary_docs: tuple[str, ...] = (),
    priority: list[dict[str, Any]] | None = None,
) -> str:
    seen_spans: set[tuple[str, str, int, int]] = set()
    blocks: list[str] = []
    total = 0
    queries = track.get("queries") or []
    hits_per_query: list[list[dict[str, Any]]] = [[h] for h in (priority or [])]
    for qobj in queries[:4]:
        q = str(qobj.get("query") or "").strip()
        if not q:
            continue
        bkt = str(qobj.get("bucket") or "").strip() or None
        doc = str(qobj.get("doc") or "").strip() or None
        # Once the section selector has covered a part, use these queries for
        # its commentary. Other sources (including USC) keep normal retrieval.
        commentary = ()
        if (
            commentary_docs
            and bkt in (None, "primary")
            and (not doc or doc in commentary_docs)
        ):
            commentary = (doc,) if doc else commentary_docs
            bkt = "primary"
        hits_per_query.append(
            hybrid_search_ids(
                corpus_dir, q, bucket=bkt, doc=doc, top=4, commentary_docs=commentary
            )
        )
    # Round-robin across queries by rank so query #1 cannot starve queries #2-#4
    max_rank = max((len(h) for h in hits_per_query), default=0)
    for rank in range(max_rank):
        for hits in hits_per_query:
            if rank >= len(hits):
                continue
            h = hits[rank]
            # Expand full CFR section or USC statute for primary bucket; keep chunk for long manuals/commentary
            is_cfr_sec = (
                h["bucket"] == "primary"
                and ("§" in h["heading"] or "usc" in h["path"].lower())
                and "supplement" not in h["path"].lower()
                and "appendix" not in h["path"].lower()
            )
            lead = None
            if commentary_docs and ("supplement" in h["path"].lower() or "appendix_e" in h["path"].lower()):
                lead = commentary_lead(corpus_dir, h)
            # Non-adjacent excerpts retain independent source labels and spans.
            for piece in ([lead, h] if lead else [h]):
                txt, span_key = expand_chunk_text(corpus_dir, piece, full_section=is_cfr_sec)
                if span_key in seen_spans:
                    continue
                if total + len(txt) > max_chars and blocks:
                    continue
                seen_spans.add(span_key)
                blocks.append(txt)
                total += len(txt)
    return "\n\n".join(blocks)


def retrieve_tracks(
    corpus_dir: Path, tracks: list[dict[str, Any]], selected: list[dict[str, Any]],
    *, interpretations: list[dict[str, Any]] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Give every selection its full expansion/window, independent of the hybrid budget."""
    exact = [[] for _ in tracks]
    spans = []
    if selected:
        with closing(sqlite3.connect(corpus_dir / ".corpus_index.sqlite")) as conn:
            for hit in selected:
                text, (_, _, start, end) = expand_chunk_text(corpus_dir, hit, full_section=True)
                window = "[SECTION WINDOW]" in text
                parent, tail = section_context(conn, hit, end if window else None)
                if parent:
                    text = parent + "\n" + text
                span = {**hit, "start_line": start, "end_line": end, "window": window, "subpart": parent}
                if tail:
                    lo, hi = tail[0][0], tail[-1][1]
                    span["continuation"] = {"start_line": lo, "end_line": hi}
                    text += f"\n\n=== {hit['path']}:{lo}-{hi} | {hit['heading']} [CONTINUATION] ===\n"
                    text += "\n\n".join(piece[2] for piece in tail)
                exact[hit["track"] - 1].append(text)
                spans.append(span)

    docs = tuple(dict.fromkeys(hit["doc"] for hit in selected))

    def gather(idx: int) -> str:
        if not exact[idx]:
            return gather_track_raw(corpus_dir, tracks[idx])
        sections = "\n\n".join(exact[idx])
        # Reserve space for interpretations even when the rules alone exceed 36k.
        extra = gather_track_raw(
            corpus_dir,
            tracks[idx],
            max_chars=max(12000, 36000 - len(sections)),
            commentary_docs=docs,
            priority=interpretations if idx == selected[0]["track"] - 1 else None,
        )
        return f"Selected CFR sections:\n{sections}" + (
            f"\n\nAdditional excerpts:\n{extra}" if extra else ""
        )

    with ThreadPoolExecutor(max_workers=len(tracks)) as ex:
        raw = list(ex.map(gather, range(len(tracks))))
    return raw, spans


def complete_qualified_lists(raw: str, spans: list[dict[str, Any]], packet: str) -> tuple[str, list[str]]:
    """Keep a quoted alternative attached to its limiting purpose and sibling alternatives."""
    # Only use exact, complete sections already supplied to this Scout. Never
    # join a cut-off list to a different window, title, or interpretation.
    passages = []
    pins = []
    available = 900
    for span in spans:
        if span["window"]:
            continue
        title, section = span["section"].split(":")
        marker = (f"=== {span['path']}:{span['start_line']}-{span['end_line']} | "
                  f"{span['heading']} [FULL SECTION] ===\n")
        if raw.count(marker) != 1:
            continue
        body = re.split(r"(?m)^(?:=== |Subpart |Additional excerpts:)", raw.partition(marker)[2], maxsplit=1)[0]
        refs = re.findall(r"(?:\b(\d+)\s+C\.?F\.?R\.?\s+)?§\s*" + re.escape(section) + r"\(([a-z])\)\((\d+)\)", packet)
        for cited_title, letter, number in dict.fromkeys(refs):
            if cited_title and cited_title != title:
                continue
            if not cited_title and sum(h["section"].endswith(":" + section) for h in spans) != 1:
                continue
            # A lower-case Roman numeral could be a nested item. Decline
            # ambiguous pins and require an unambiguous next boundary.
            if letter in legal_lint.ROMAN_AMBIGUOUS or chr(ord(letter) + 1) in legal_lint.ROMAN_AMBIGUOUS:
                continue
            parent = legal_lint.slice_top_letter_paragraph(body, letter)
            if not parent:
                continue
            parts = re.split(r"(?=^\(\d+\)\s)", parent, flags=re.MULTILINE)
            candidates = [s.strip() for s in parts if s.startswith(f"({number}) ")]
            if len(candidates) != 1:
                continue
            text = candidates[0]
            lead = text.splitlines()[0]
            if not lead.endswith((":", "—")) or not re.search(
                r"\bfor (?:the )?purposes? of\b", lead, re.IGNORECASE
            ):
                continue
            if lead.replace("*", "") in packet.replace("*", ""):
                continue
            pin = f"{title} CFR § {section}({letter})({number})"
            if pin in pins:
                continue
            if len(text.split()) > min(available, 500):
                text = lead
            if len(text.split()) > available:
                continue
            passages.append(pin + "\n" + text.replace("\n\n", "\n"))
            pins.append(pin)
            available -= len(text.split())
    return "\n\n".join(passages + [packet]), pins



def pack_evidence(
    question: str, headings: str, packets: list[str], spans: list[dict[str, Any]], char_limit: int
) -> list[str]:
    """Budget whole quotation blocks, retaining source order and distinct sections."""
    if len("\n\n".join(filter(None, [headings, *packets]))) <= char_limit:
        return packets
    terms = set(re.findall(r"[a-z0-9]{4,}", question.lower()))
    terms -= {"what", "when", "where", "does", "have", "with", "from", "that", "into", "this", "will"}
    headers, candidates = [], []
    for idx, packet in enumerate(packets):
        header, _, text = packet.partition("\n")
        headers.append(header)
        assigned = {h["section"].split(":")[1] for h in spans if h["track"] == idx + 1}
        blocks = []
        for block in re.split(r"\n\s*\n", text.strip()):
            # Keep list continuations and shared source headings with their quotations.
            if blocks and (blocks[-1].rstrip('"').endswith((":", ";", "—", " or", " and"))
                           or block.lstrip("*").lower().startswith(("same module", "same source"))):
                blocks[-1] += "\n\n" + block
            elif block:
                blocks.append(block)
        seen = set()
        for order, block in enumerate(blocks):
            words = set(re.findall(r"[a-z0-9]{4,}", block.lower()))
            relevance = len(words & terms)
            citation = re.search(r"§\s*(\d+\.[\w-]+)", block)
            section = citation[1] if citation else ""
            scoped = bool(re.search(
                r"\b(?:this subpart|for (?:the )?purposes? of|does not (?:apply|include)|"
                r"only if|except as|unless|definitions?|coverage|scope|exclusions?|(?:is|was|are|were) not|"
                r"to the extent|notwithstanding)\b", block, re.IGNORECASE
            ))
            restored = bool(re.match(r"^\d+ CFR § [\w.-]+(?:\(\w+\))+\n\(", block))
            statute = re.search(r"\d+\s+U\.?S\.?C\.?\s*§?\s*(\d+[\w-]*)", block[:100])
            if statute:
                section = "USC " + statute[0].split()[0] + ":" + statute[1]
            first = (section in assigned or bool(statute)) and section not in seen
            seen.add(section)
            # Priority: recovered lists, one introduction per selected section,
            # then operative tests, lists and duties before lexical relevance.
            # Keep the definition and operative test alongside its exceptions.
            # Counts may be written in words and share no digits with the question.
            operative = bool(re.search(
                r"\b(?:presum\w*|means|defined as|not later than|no (?:more|less) than|"
                r"more than|fewer than|at least|exceeds?|within|no earlier than)\b",
                block, re.IGNORECASE
            ))
            rule = bool(re.match(r"^\W*(?:\d+\s+CFR\s*)?§\s*\d+\.\d+", block))
            duty = bool(re.search(r"\b(?:must|shall|required|provides that)\b", block, re.IGNORECASE))
            enumerated = bool(re.search(r"\((?:iii|3|C)\)", block)) and bool(re.search(r"\((?:ii|2|B)\)", block))
            score = (restored, first, rule and operative, scoped or duty or (rule and enumerated), relevance + 2 * rule, -order)
            candidates.append((score, idx, order, block))

    kept = [[] for _ in packets]
    free = char_limit - len("\n\n".join(filter(None, [headings, *headers])))
    # Primary law gets most space. Reserve room for manuals and overlapping law.
    weights = (37, 37, 9, 17)
    reserved = [free * w // 100 for w in weights]
    deferred = []
    for candidate in sorted(candidates, key=lambda c: c[0], reverse=True):
        _, idx, order, block = candidate
        cost = len(block) + 2
        if cost <= reserved[idx]:
            kept[idx].append((order, block))
            reserved[idx] -= cost
            free -= cost
        else:
            deferred.append(candidate)
    for _, idx, order, block in deferred:
        cost = len(block) + 2
        if cost <= free:
            kept[idx].append((order, block))
            free -= cost

    # If a track consists of one indivisible oversize quotation, prefer an
    # observable overrun to silently dropping the entire source.
    return [header + "\n" + "\n\n".join(b for _, b in sorted(items)) if items else original
            for header, items, original in zip(headers, kept, packets)]


def collect_excerpts(
    corpus_dir: Path, question: str, tracks: list[dict[str, Any]], selected: list[dict[str, Any]]
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Retrieve every track's source text. The same plan and index always give the same text."""
    docs = tuple(dict.fromkeys(hit["doc"] for hit in selected))
    interpretations = matching_interpretations(corpus_dir, docs, question)
    raw_by_track, spans = retrieve_tracks(corpus_dir, tracks, selected, interpretations=interpretations)
    # Always include recent_rulemakings_2024_2026.md in track 4 if not already present
    rm_path = corpus_dir / "exam_manuals/recent_rulemakings_2024_2026.md"
    if (
        rm_path.exists()
        and raw_by_track
        and "recent_rulemakings_2024_2026.md" not in raw_by_track[-1]
    ):
        raw_by_track[-1] = (
            raw_by_track[-1]
            + "\n\n=== corpus/exam_manuals/recent_rulemakings_2024_2026.md ===\n"
            + rm_path.read_text(encoding="utf-8")
        ).strip()
    return raw_by_track, spans, interpretations


def source_catalog(corpus_dir: Path) -> list[tuple[grounding.Excerpt, dict[str, Any]]]:
    """Identify every indexed section and document, with the chunk that opens it."""
    db = corpus_dir / ".corpus_index.sqlite"
    if not db.exists():
        return []
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT MIN(id), path, heading FROM chunks GROUP BY path, heading ORDER BY MIN(id)")
        return [
            (grounding.identify(path, heading), {"id": cid, "path": path, "heading": heading})
            for cid, path, heading in rows
        ]


def authority_text(
    corpus_dir: Path, catalog: list[tuple[grounding.Excerpt, dict[str, Any]]], authority: str, *, max_chars: int | None = None
) -> str | None:
    """Look up a cited section by title, number and paragraph, never by search rank.

    None means the corpus does not hold it. A whole part or manual returns "": it is
    held, but only search can pick the relevant passages.
    """
    found = [row for source, row in catalog if grounding.is_source(authority, source)]
    if not found:
        return None
    cites = legal_lint.find_citations(authority)
    if not cites or cites[0].is_part or cites[0].et_seq:
        return ""
    with closing(sqlite3.connect(corpus_dir / ".corpus_index.sqlite")) as conn:
        conn.row_factory = sqlite3.Row
        chunks = conn.execute(
            "SELECT * FROM chunks WHERE path = ? AND id >= ? ORDER BY id",
            (found[0]["path"], found[0]["id"]),
        ).fetchall()
    # Center a long section's window on the cited paragraph, and keep it small enough
    # that one section does not use up the room for the others.
    limit = 12000 if cites[0].pins else 22000
    if max_chars is not None:
        limit = min(limit, max_chars)
    for chunk in map(dict, chunks):
        if cites[0].kind == "CFR":
            if chunk["heading"].startswith("§") and chunk["heading"] != found[0]["heading"]:
                break
            chunk["heading"] = found[0]["heading"]  # embedded figure, same section
        expanded, _ = expand_chunk_text(corpus_dir, chunk, full_section=True, max_section_chars=limit)
        if any(grounding.supplies(authority, s) for s in grounding.parse_excerpts(expanded, corpus_dir.parent)):
            return expanded
        if "[FULL SECTION] ===" in expanded:
            break
    return None


def required_authorities(
    plan: dict[str, Any], tracks: list[dict[str, Any]], question: str, corpus_dir: Path
) -> list[dict[str, Any]]:
    """List every authority the plan or the question calls for, and whether the corpus holds it.

    Older plans have no required_authorities list, so citations in the queries and
    requests for documents that do not exist count too.
    """
    catalog = source_catalog(corpus_dir)
    paths = [source.path.lower() for source, _ in catalog]
    named: list[tuple[str, int]] = []

    def require(text: Any, track: Any, only_citations: bool = False) -> None:
        if not isinstance(text, str) or not text.strip():
            return
        text = " ".join(text.replace("_", " ").split())
        cites = legal_lint.find_citations(text)
        division = re.search(r"\b((?i:appendix|supplement)) ([A-Z]{1,3})\b", text)
        names = [str(c) for c in cites] or ([] if only_citations else [text[:80]])
        if cites and division and cites[0].kind == "CFR" and cites[0].title:
            part = f"{cites[0].title} CFR Part {cites[0].section.split('.')[0]}"
            names = [name for name in names if name != part] + [f"{part}, {division[1].title()} {division[2]}"]
        named.extend((name, int(track) if track in (1, 2, 3, 4) else 4) for name in names)

    listed = plan.get("required_authorities")
    for item in listed if isinstance(listed, list) else []:
        if isinstance(item, dict):
            require(item.get("citation"), item.get("track"))
        else:
            require(item, 4)
    docs = plan.get("primary_docs")
    requested = [(doc, 2) for doc in docs] if isinstance(docs, list) else []
    for n, track in enumerate(tracks, start=1):
        queries = track.get("queries") or []
        for words in (track.get("name"), track.get("focus"), *(q.get("query") for q in queries)):
            require(words, n, only_citations=True)
        requested += [(q.get("doc"), n) for q in queries]
    for doc, n in requested:
        if isinstance(doc, str) and not any(doc.strip().lower() in path for path in paths):
            require(doc, n)
    require(question, 4, only_citations=True)

    required: dict[str, dict[str, Any]] = {}
    for authority, track in named:
        titles = {source.title for source, _ in catalog if grounding.is_source(authority, source)}
        if authority.startswith("§") and len(titles) == 1:  # "§ 1006.6" in a query
            authority = f"{titles.pop()} CFR {authority}"
        if authority not in required:
            held = authority_text(corpus_dir, catalog, authority) is not None
            required[authority] = {"authority": authority, "track": track, "in_corpus": held}
    # With § 1692c(b) listed as missing, "§ 1692c is missing" adds nothing.
    absent = {name: cite for name, need in required.items() if not need["in_corpus"]
              for cite in legal_lint.find_citations(name)[:1] if name == str(cite)}
    for name, cite in absent.items():
        if any(cite.covers(other) for o, other in absent.items() if o != name and o in required):
            del required[name]
    return list(required.values())


def supply_required(corpus_dir: Path, required: list[dict[str, Any]], raw_by_track: list[str],
                    audit: list[dict[str, Any]] | None = None) -> list[str]:
    """Reserve each Scout's own additions first, then use spare slots for whole excerpts."""
    raw = list(raw_by_track)
    catalog = source_catalog(corpus_dir)
    supplied = [s for text in raw for s in grounding.parse_excerpts(text, corpus_dir.parent)]
    room = [REQUIRED_TEXT_CHARS] * len(raw)
    pending = []

    def place(need, text, idx):
        addition = ("\n\n" if raw[idx] else "") + text
        if len(addition) > room[idx]:
            return False
        raw[idx] += addition
        room[idx] -= len(addition)
        supplied.extend(grounding.parse_excerpts(text, corpus_dir.parent))
        if audit is not None:
            audit.append(dict(authority=need["authority"], assigned=need["track"], track=idx + 1,
                              chars=len(addition), status="added"))
        return True

    for need in required:
        if not need.get("in_corpus") or any(grounding.supplies(need["authority"], s) for s in supplied):
            continue
        text = authority_text(corpus_dir, catalog, need["authority"])
        if text and not place(need, text, need["track"] - 1):
            pending.append((need, text))
    for need, text in pending:
        if any(grounding.supplies(need["authority"], s) for s in supplied):
            continue
        choices = sorted(range(len(room)), key=room.__getitem__, reverse=True)
        if any(place(need, text, i) for i in choices):
            continue
        # Use a smaller exact section window only if the named paragraph still resolves.
        cites = legal_lint.find_citations(need["authority"])
        if cites and cites[0].pins and room[choices[0]] > 200:
            window = authority_text(corpus_dir, catalog, need["authority"], max_chars=room[choices[0]] - 200)
            if window and place(need, window, choices[0]):
                continue
        if audit is not None:
            audit.append(dict(authority=need["authority"], assigned=need["track"], status="budget"))
    return raw


def scout_checklist(
    idx: int, required: list[dict[str, Any]], sources: list[list[grounding.Excerpt]]
) -> list[tuple[str, list[str]]]:
    """List the required authorities a Scout holds, with their excerpt IDs, and those nobody has, with none."""
    checklist = []
    for need in required:
        holders = [[s.id for s in own if grounding.supplies(need["authority"], s)] for own in sources]
        assigned = need["track"] == idx + 1
        if holders[idx] and (assigned or not holders[need["track"] - 1]):
            checklist.append((need["authority"], holders[idx]))
        elif assigned and not any(holders):
            checklist.append((need["authority"], []))
    return checklist


class ScoutRequest(NamedTuple):
    system: str
    user: str
    excerpts: str  # the source text exactly as shown; the answer is read against this


def scout_request(
    question: str,
    track: dict[str, Any],
    excerpts: str,
    checklist: list[tuple[str, list[str]]] | tuple[()] = (),
    assigned: list[str] | tuple[()] = (),
    max_words: int = DEFAULT_SCOUT_MAX_WORDS,
) -> ScoutRequest:
    """Write one Scout's request. Every argument is saved in scout_N_input.json.

    `excerpts` may carry labels from an earlier run. `assigned` lists section headings to
    read in full.
    """
    raw = grounding.strip_labels(excerpts)
    sources = grounding.parse_excerpts(raw)
    shown = grounding.label_excerpts(raw, sources, numbered=True)
    name, focus = track.get("name", ""), track.get("focus", "")
    needs = [
        f"- {authority}: " + (f"in {', '.join(ids)}" if ids
                              else f"{grounding.SOURCE_NOT_FOUND}. Choose nothing in its place.")
        for authority, ids in checklist
    ]
    required = "Required authorities:\n" + "\n".join(needs) + "\n\n" if needs else ""
    ids = [source.id for source in sources if source.heading in assigned]
    coverage = f"Read these excerpts in full, even outside the topic: {', '.join(ids)}\n\n" if ids else ""
    return ScoutRequest(
        SCOUT_SYSTEM.format(scout_max_words=max_words),
        f"Question:\n{question}\n\nTrack topic: {name} — {focus}\n"
        "A planner wrote this topic before the excerpts were retrieved. It may name law that is not in them.\n\n"
        f"{required}{coverage}Raw Corpus Excerpts:\n{shown}\n\n"
        "Return only the JSON object, with addresses printed above.",
        shown,
    )


def build_evidence(
    question: str,
    raw_by_track: list[str],
    spans: list[dict[str, Any]],
    scout_outputs: list[str],
    required: list[dict[str, Any]],
    *,
    scout_max_words: int = DEFAULT_SCOUT_MAX_WORDS,
    root: Path | None = None,
    sources: list[list[grounding.Excerpt]] | None = None,
    numbered: bool | None = None,
) -> tuple[str, dict[str, Any]]:
    """Turn raw Scout outputs into the Drafter's evidence. This calls no model.

    `raw_by_track` is the text each Scout was shown. If its passages are numbered, the
    outputs are read as selections; if not, as typed quotations from an earlier run.
    `root` is the folder that contains corpus/. A live run passes `sources`, parsed before
    the Scouts were called, so nothing is read from disk again. Returns the evidence and a
    record of what was confirmed, refused, dropped by packing, or never found.
    """
    shown_by_track, raw_by_track = raw_by_track, [grounding.strip_labels(text) for text in raw_by_track]
    sources = sources or [grounding.parse_excerpts(raw, root) for raw in raw_by_track]
    if numbered is None:  # older saved inputs lack a format field
        numbered = any(map(grounding.TAG_RE.search, shown_by_track))
    if numbered and shown_by_track != [
        grounding.label_excerpts(raw, own, numbered=True) for raw, own in zip(raw_by_track, sources)
    ]:
        raise ValueError("the addresses in these excerpts do not match their passages")
    read = grounding.select_packet if numbered else grounding.ground_packet
    required = list(required)
    confirmed: list[tuple[str, grounding.Quote]] = []
    packets, tracks = [], []
    for idx, output in enumerate(scout_outputs):
        packet = read(sources[idx], output)
        own_spans = [span for span in spans if span["track"] == idx + 1]
        completed, _ = complete_qualified_lists(raw_by_track[idx], own_spans, packet.text)
        blocks: list[tuple[str, list[grounding.Quote]]] = []
        restored, rejected = [], list(packet.rejected)
        for passage in filter(None, completed.removesuffix(packet.text).split("\n\n")):
            pin, _, words = passage.partition("\n")
            if quote := grounding.confirm_passage(sources[idx], pin, words):
                blocks.append((grounding.with_provenance(passage, quote), [quote]))
                restored.append(pin)
            else:
                rejected.append({"text": passage[:200], "reason": "a restored list the source does not confirm"})
        lists = [quote for _, quotes in blocks for quote in quotes]
        for block in packet.blocks:
            if not (numbered and any(all(whole.contains(quote) for quote in block.quotes) for whole in lists)):
                blocks.append((str(block), block.quotes))
        confirmed += [(text, quote) for text, quotes in blocks for quote in quotes]
        for authority in packet.missing:
            if all(need["authority"] != authority for need in required):
                required.append({"authority": authority, "track": idx + 1})
        nothing = "No quotation from these excerpts was confirmed." if sources[idx] else "No relevant excerpts retrieved."
        if packet.abstained:
            nothing = "Nothing in these excerpts was chosen as relevant. That does not show that no rule applies."
        text = "\n\n".join(block for block, _ in blocks) or f"({nothing})"
        packets.append(f"### Scout {idx + 1}: {TRACK_TITLES[idx]}\n{text}")
        tracks.append({
            "verified": len(packet.quotes), "restored_lists": restored,
            "rejected": rejected, "missing": packet.missing, "packet_words": len(text.split()),
            "abstained": packet.abstained,
        })

    # A gap is judged by what survives packing, and the list of gaps takes room itself.
    headings, target, note = citation_headings(spans), 40 * scout_max_words, ""
    everything = [source for own in sources for source in own]
    for _ in range(4):
        packed = pack_evidence(question, "\n\n".join(filter(None, [headings, note])), packets, spans, target)
        kept = "\n\n".join(packed)
        checked = grounding.coverage(required, everything, [quote for block, quote in confirmed if block in kept])
        previous, note = note, grounding.coverage_note(checked)
        if note == previous:
            break
    evidence = "\n\n".join(filter(None, [headings, note, *packed]))
    return evidence, {
        "required_authorities": checked,
        "tracks": tracks,
        "packets": packets,
        "dropped_by_packing": list(dict.fromkeys(quote.cite for block, quote in confirmed if block not in kept)),
        "evidence_chars": len(evidence),
        "before_packing_chars": len("\n\n".join(filter(None, [headings, note, *packets]))),
        "packing_target_chars": target,
        "packed_chars": [len(text) for text in packed],
    }


def replay_evidence(
    question: str, trace: dict[str, Any], scout_outputs: list[str], corpus_dir: Path = ROOT / "corpus",
    *, excerpts: list[str],
) -> tuple[str, dict[str, Any]]:
    """Replay captured Scout inputs in track order. Never run retrieval again.

    Pass the exact Raw Corpus Excerpts blocks (scout_N_raw.md; empty for a skipped
    track). Runs from before passages were numbered replay as typed quotations. For older
    traces without digests, the caller must authenticate the captures.
    """
    plan = trace["stages"]["planner"]
    if len(plan["tracks"]) != len(plan["queries"]):
        raise ValueError("incomplete Scout plan")
    tracks = [{"name": name, "queries": plan["queries"][i]} for i, name in enumerate(plan["tracks"])]
    if len(excerpts) != len(tracks) or len(scout_outputs) != len(tracks):
        raise ValueError("expected one input and output per Scout track")
    expected = trace["stages"]["retrieval"].get("excerpt_sha256")
    if expected is not None and expected != [hashlib.sha256(text.encode()).hexdigest() for text in excerpts]:
        raise ValueError("Scout excerpts differ from the recorded inputs")
    above = trace["stages"]["retrieval"].get("text_above")
    sources = None
    if above is not None:  # the run kept everything, so the corpus is not read again
        if len(above) != len(tracks):
            raise ValueError("incomplete Scout source context")
        parsed = [grounding.parse_excerpts(text) for text in excerpts]
        sources = [[s._replace(above=texts.get(s.id, s.above)) for s in own] for own, texts in zip(parsed, above)]
    spans = trace["selected_sections"]
    required = trace.get("required_authorities")
    if required is None:
        required = required_authorities({}, [] if plan.get("fallback") else tracks, question, corpus_dir)
    words = trace.get("config", {}).get("scout_max_words", DEFAULT_SCOUT_MAX_WORDS)
    return build_evidence(
        question, excerpts, spans, scout_outputs, required, scout_max_words=words, root=corpus_dir.parent, sources=sources,
        numbered=trace["stages"]["retrieval"].get("numbered_passages"),
    )


def check_memo(memo: str, evidence: str, corpus_dir: Path, label: str = "<memo>") -> dict[str, Any]:
    """Lint a memo, and fail any citation that its own evidence does not support.

    The linter alone passes a real provision that the Drafter was never shown.
    """
    report = legal_lint.lint_text(memo, label, corpus_dir, "general")
    linted = {(item["line"], item["citation"]) for item in report["unverified_citations"]}
    outside = [
        item for item in grounding.unsupported_citations(memo, evidence)
        if (item["line"], item["citation"]) not in linted
    ]
    if outside:
        report["unverified_citations"] += outside
        report["status"] = "FAIL"
    # A citation tagged as unverified must not be counted as verified either.
    plain = re.sub(r"\[unverified[^\]\n]*\]", "", memo, flags=re.IGNORECASE)
    unsupported = {item["citation"] for item in grounding.unsupported_citations(plain, evidence)}
    report["verified_citations"] = [c for c in report["verified_citations"] if c not in unsupported]
    report["verified_citations_count"] = len(report["verified_citations"])
    return report


def run_pipeline(
    question: str,
    pool: EndpointPool,
    *,
    corpus_dir: Path = ROOT / "corpus",
    scratch_dir: Path | None = None,
    parallel_draft: bool = False,
    review_mode: str = "ordinary",
    planner_max_tokens: int = DEFAULT_PLANNER_MAX_TOKENS,
    scout_max_tokens: int = DEFAULT_SCOUT_MAX_TOKENS,
    drafter_max_tokens: int | None = None,
    scout_max_words: int = DEFAULT_SCOUT_MAX_WORDS,
    draft_max_words: int = DEFAULT_DRAFT_MAX_WORDS,
) -> tuple[str, dict[str, Any]]:
    if review_mode == "atomic" and parallel_draft:
        raise ValueError("atomic review uses issue drafts; omit --parallel-draft")
    t_total = time.monotonic()
    effective_drafter_max_tokens = (
        drafter_max_tokens
        if drafter_max_tokens is not None
        else (
            DEFAULT_PARALLEL_DRAFTER_MAX_TOKENS
            if parallel_draft
            else DEFAULT_DRAFTER_MAX_TOKENS
        )
    )
    effective_repair_max_tokens = (
        drafter_max_tokens
        if drafter_max_tokens is not None
        else DEFAULT_DRAFTER_MAX_TOKENS
    )
    trace: dict[str, Any] = {
        "parallel_draft": parallel_draft,
        "config": {
            "review_mode": review_mode,
            "planner_max_tokens": planner_max_tokens,
            "scout_max_tokens": scout_max_tokens,
            "drafter_max_tokens": effective_drafter_max_tokens,
            "repair_max_tokens": effective_repair_max_tokens,
            "scout_max_words": scout_max_words,
            "draft_max_words": draft_max_words,
        },
        "stages": {},
    }
    if scratch_dir:
        scratch_dir.mkdir(parents=True, exist_ok=True)

    drafter_system = DRAFTER_SYSTEM.format(draft_max_words=draft_max_words)
    parallel_drafter_a_system = PARALLEL_DRAFTER_A_SYSTEM.format(
        draft_max_words=draft_max_words
    )
    parallel_drafter_b_system = PARALLEL_DRAFTER_B_SYSTEM.format(
        draft_max_words=draft_max_words
    )

    # Stage 1a: Fast Planner (high max_tokens so thinking tokens never truncate JSON)
    index_md = (
        (corpus_dir / "INDEX.md").read_text(encoding="utf-8")
        if (corpus_dir / "INDEX.md").exists()
        else ""
    )
    previews = catalog_previews(corpus_dir, index_md)
    planner_ep = pool.pick("planner")
    plan_txt, plan_meta = pool.chat(
        planner_ep,
        PLANNER_SYSTEM,
        f"Corpus catalog:\n{index_md[:6000]}\nSingle-section previews:\n{previews}\n\nQuestion:\n{question}",
        temperature=0.0,
        max_tokens=planner_max_tokens,
    )
    tracks, primary_docs, used_fallback = _parse_plan_json(plan_txt, question, index_md)
    required = required_authorities(
        _json_object(plan_txt), [] if used_fallback else tracks, question, corpus_dir
    )
    trace["stages"]["planner"] = {
        **plan_meta,
        "primary_docs": primary_docs,
        "queries": [t["queries"] for t in tracks],
        "tracks": [t.get("name", "") for t in tracks],
        "fallback": used_fallback,
    }

    # Stage 1b: Select from real CFR headings only; fall back to hybrid on failure.
    toc = section_toc(corpus_dir, primary_docs)
    selected, selector_meta = select_sections(pool, question, toc, planner_max_tokens)
    trace["stages"]["section_selector"] = {**selector_meta, "toc_size": len(toc)}

    # Stage 2: Exact CFR text plus hybrid commentary, statutes, manuals and cross-regime hits.
    t0 = time.monotonic()
    raw_by_track, trace["selected_sections"], interpretations = collect_excerpts(
        corpus_dir, question, tracks, selected
    )
    # Search can miss a required source or cut it off, so check what was really supplied.
    trace["required_packing"] = []
    raw_by_track = supply_required(corpus_dir, required, raw_by_track, trace["required_packing"])
    sources = [grounding.parse_excerpts(raw, corpus_dir.parent) for raw in raw_by_track]
    cases = []
    for idx, track in enumerate(tracks):
        assigned = [h["heading"] for h in selected if h["track"] == idx + 1]
        if assigned and idx == selected[0]["track"] - 1:
            assigned.extend(h["heading"] for h in interpretations)
        cases.append({
            "question": question,
            "track": {"name": track.get("name", ""), "focus": track.get("focus", "")},
            "excerpts": raw_by_track[idx],
            "checklist": scout_checklist(idx, required, sources),
            "assigned": assigned,
            "max_words": scout_max_words,
        })
    requests = [scout_request(**case) for case in cases]
    trace["stages"]["retrieval"] = {
        "numbered_passages": True,
        "excerpt_sha256": [hashlib.sha256(request.excerpts.encode()).hexdigest() for request in requests],
        # For an excerpt that opens mid-section, what a replay needs to cite its paragraphs.
        "text_above": [{source.id: source.above for source in own if source.above} for own in sources],
        "elapsed_s": round(time.monotonic() - t0, 2),
        "raw_chars": [len(x) for x in raw_by_track],
        "matching_headings": [h["heading"] for h in interpretations],
    }

    # Stage 3: 4 Parallel Scouts (split evenly across Q and M)
    t0 = time.monotonic()

    def _run_scout(idx: int) -> tuple[str, dict[str, Any]]:
        if not raw_by_track[idx].strip():
            return "", {"skipped": True}
        ep = pool.pick("scouts", idx=idx)
        request = requests[idx]
        if scratch_dir:
            case = json.dumps(cases[idx], ensure_ascii=False, indent=2)
            (scratch_dir / f"scout_{idx + 1}_input.json").write_text(case, encoding="utf-8")
            (scratch_dir / f"scout_{idx + 1}_raw.md").write_text(request.excerpts, encoding="utf-8")
        out, meta = pool.chat(
            ep, request.system, request.user, temperature=0.1, max_tokens=scout_max_tokens
        )
        if scratch_dir:
            (scratch_dir / f"scout_{idx + 1}_original.md").write_text(out, encoding="utf-8")
        return out, {**meta, "words": len(out.split()), "output": out}

    with ThreadPoolExecutor(max_workers=len(tracks)) as ex:
        scout_results = list(ex.map(_run_scout, range(len(tracks))))
    # Only words copied from a Scout's own excerpts go further, with a list of what is missing.
    evidence_packet, record = build_evidence(
        question, [request.excerpts for request in requests], trace["selected_sections"],
        [out for out, _ in scout_results], required, scout_max_words=scout_max_words, sources=sources, numbered=True,
    )
    trace["required_authorities"] = record["required_authorities"]
    if scratch_dir:
        for n, packet in enumerate(record["packets"], start=1):
            (scratch_dir / f"scout_{n}.md").write_text(packet.partition("\n")[2], encoding="utf-8")
        (scratch_dir / "evidence.md").write_text(evidence_packet, encoding="utf-8")
    trace["stages"]["scouts"] = {
        "elapsed_s": round(time.monotonic() - t0, 2),
        "calls": [{**meta, **checked} for (_, meta), checked in zip(scout_results, record["tracks"])],
        "dropped_by_packing": record["dropped_by_packing"],
        **{key: value for key, value in record.items() if key.endswith("_chars")},
    }

    # Stage 4: Zero-Context Fresh Drafter (single or optional --parallel-draft)
    t0 = time.monotonic()
    drafter_user = f"Question:\n{question}\n\nVerified Verbatim Evidence Packets:\n{evidence_packet}"
    if review_mode == "atomic":
        def ask(stage, system, user):
            role = "drafter" if stage.startswith("issue") else "repair"
            return pool.chat(pool.pick(role), system, user, temperature=0.0,
                             max_tokens=effective_drafter_max_tokens if role == "drafter"
                             else effective_repair_max_tokens)

        research = atomic_review.Research(question, evidence_packet, ask)
        research.plan()
        if not research.trace["tasks"]:
            raise RuntimeError("Atomic planning failed; no memo issued: " +
                               research.trace["failures"]["partner"])
        research.supplement(atomic_review.exact_lookup(sys.modules[__name__], corpus_dir))
        evidence_packet = atomic_review.expanded_packet(research, grounding)
        research.solve()
        draft_md = atomic_review.assembled(research.trace["answers"])
        trace["stages"]["drafter"] = {
            "elapsed_s": round(time.monotonic() - t0, 2), "mode": "atomic",
            "calls": [data["meta"] for key, data in research.trace["calls"].items() if key.startswith("issue")],
        }
        if scratch_dir:
            (scratch_dir / "expanded_evidence.md").write_text(evidence_packet, encoding="utf-8")
    elif parallel_draft:
        ep_a = pool.pick("parallel_drafters", idx=0)
        ep_b = pool.pick("parallel_drafters", idx=1)
        with ThreadPoolExecutor(max_workers=2) as ex:
            fut_a = ex.submit(
                pool.chat,
                ep_a,
                parallel_drafter_a_system,
                drafter_user,
                temperature=0.1,
                max_tokens=effective_drafter_max_tokens,
            )
            fut_b = ex.submit(
                pool.chat,
                ep_b,
                parallel_drafter_b_system,
                drafter_user,
                temperature=0.1,
                max_tokens=effective_drafter_max_tokens,
            )
            part_a, meta_a = fut_a.result()
            part_b, meta_b = fut_b.result()
        draft_md = f"{part_a.strip()}\n\n{part_b.strip()}\n"
        trace["stages"]["drafter"] = {
            "elapsed_s": round(time.monotonic() - t0, 2),
            "mode": "parallel",
            "calls": [meta_a, meta_b],
        }
    else:
        ep_d = pool.pick("drafter")
        draft_md, meta_d = pool.chat(
            ep_d,
            drafter_system,
            drafter_user,
            temperature=0.1,
            max_tokens=effective_drafter_max_tokens,
        )
        draft_md = draft_md.strip() + "\n"
        trace["stages"]["drafter"] = {
            "elapsed_s": round(time.monotonic() - t0, 2),
            "mode": "single",
            "calls": [meta_d],
        }

    if scratch_dir:
        (scratch_dir / "draft_before_review.md").write_text(draft_md, encoding="utf-8")

    draft_md = review_and_lint(
        question, draft_md, evidence_packet, pool, trace, corpus_dir, scratch_dir,
        draft_max_words, effective_repair_max_tokens, review_mode,
        research if review_mode == "atomic" else None,
    )
    trace["total_elapsed_s"] = round(time.monotonic() - t_total, 2)
    return draft_md, trace


def review_and_lint(
    question: str,
    draft_md: str,
    evidence_packet: str,
    pool: EndpointPool,
    trace: dict[str, Any],
    corpus_dir: Path,
    scratch_dir: Path | None,
    draft_max_words: int,
    effective_repair_max_tokens: int,
    review_mode: str = "ordinary",
    research: atomic_review.Research | None = None,
) -> str:
    """Decide the original issues from source evidence, then check the final memo."""
    t0 = time.monotonic()
    if review_mode == "atomic":
        if research is None or question != research.question or draft_md != atomic_review.assembled(research.trace["answers"]):
            raise ValueError("atomic review requires matching issue drafts")
        if evidence_packet != atomic_review.expanded_packet(research, grounding):
            raise ValueError("atomic evidence changed")
        draft_md = atomic_review.finish(
            research, draft_md, lambda text: check_memo(text, evidence_packet, corpus_dir)["status"] == "PASS"
        )
        review_meta = research.trace
    elif review_mode == "ordinary":
        ep_rev = pool.pick("repair")
        reviewer_system = REVIEWER_SYSTEM.format(draft_max_words=draft_max_words)
        review_user = (
            f"Question:\n{question}\n\n"
            f"Draft Memo to Audit & Fix:\n{draft_md}\n\n"
            f"Verified Verbatim Evidence Packets:\n{evidence_packet}"
        )
        reviewed_md, review_meta = pool.chat(
            ep_rev, reviewer_system, review_user, temperature=0.1, max_tokens=effective_repair_max_tokens
        )
        if reviewed_md.strip():
            draft_md = reviewed_md.strip() + "\n"
    else:
        ep_rev = pool.pick("repair")

        def ask(stage, system, data):
            text, meta = pool.chat(
                ep_rev, system, json.dumps(data, ensure_ascii=False),
                temperature=0.0, max_tokens=effective_repair_max_tokens,
            )
            return (text if meta.get("finish_reason") in (None, "stop") else ""), meta

        def passes(text):
            return check_memo(text, evidence_packet, corpus_dir)["status"] == "PASS"

        original = check_memo(draft_md, evidence_packet, corpus_dir)
        issues = {k: original[k] for k in ("unverified_citations", "placeholders")}
        draft_md, review_meta = targeted_review.review(
            review_mode, question, draft_md, evidence_packet, issues, ask, passes
        )
    trace["stages"]["reviewer"] = {
        "elapsed_s": round(time.monotonic() - t0, 2),
        **review_meta,
    }

    # Stage 5: legal_lint.py gate and evidence check + optional 1-shot citation repair
    t0 = time.monotonic()
    lint_report = check_memo(draft_md, evidence_packet, corpus_dir, "<direct-pipeline>")
    legal_lint.append_lint_trace(corpus_dir, lint_report)
    repaired = False
    repair_meta = None
    if review_mode == "ordinary" and lint_report["status"] == "FAIL" and (
        lint_report["unverified_citations"] or lint_report["placeholders"]
    ):
        ep_r = pool.pick("repair")
        issues = json.dumps(
            {
                "unverified_citations": lint_report["unverified_citations"],
                "placeholders": lint_report["placeholders"],
            },
            indent=2,
        )
        repair_user = (
            f"Linter Errors to Fix:\n{issues}\n\n"
            f"Current Draft:\n{draft_md}\n\n"
            f"Verified Verbatim Evidence:\n{evidence_packet}"
        )
        fixed_md, repair_meta = pool.chat(
            ep_r,
            REPAIR_SYSTEM,
            repair_user,
            temperature=0.0,
            max_tokens=effective_repair_max_tokens,
        )
        if fixed_md.strip():
            draft_md = fixed_md.strip() + "\n"
            repaired = True
            lint_report = check_memo(draft_md, evidence_packet, corpus_dir, "<direct-pipeline-repaired>")
            legal_lint.append_lint_trace(corpus_dir, lint_report)

    # Whatever the models left unsupported or undisclosed is labeled, never passed off as
    # verified. The status still reports the memo as the models wrote it.
    draft_md, marked = grounding.mark_unverified(
        draft_md, evidence_packet, lint_report["unverified_citations"]
    )
    draft_md, disclosed = grounding.disclose_gaps(draft_md, evidence_packet)

    if scratch_dir:
        (scratch_dir / "draft.md").write_text(draft_md, encoding="utf-8")

    trace["stages"]["lint"] = {
        "elapsed_s": round(time.monotonic() - t0, 2),
        "status": lint_report["status"],
        "verified_citations": lint_report["verified_citations_count"],
        "unverified_citations": lint_report["unverified_citations"],
        "marked_unverified": marked,
        "disclosed_gaps": disclosed,
        "repaired": repaired,
        "repair_meta": repair_meta,
    }
    return draft_md


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Direct-to-llama-server parallel FinTech legal pipeline."
    )
    parser.add_argument("question", nargs="?", help="Legal/product question text")
    parser.add_argument("--question-file", type=Path, help="Read question from file")
    parser.add_argument(
        "--models-config",
        type=Path,
        default=DEFAULT_MODELS_YAML,
        help="Path to models.yaml",
    )
    parser.add_argument(
        "--planner",
        help="Override planner endpoint(s), comma-separated (e.g. speedy or q,m)",
    )
    parser.add_argument(
        "--scouts", help="Override scout endpoint(s), comma-separated (e.g. q,m)"
    )
    parser.add_argument(
        "--drafter", help="Override drafter endpoint(s), comma-separated (e.g. q or m)"
    )
    parser.add_argument(
        "--parallel-draft",
        action="store_true",
        help="Split drafting across 2 parallel Fresh Drafters",
    )
    parser.add_argument(
        "--drafter-max-tokens",
        type=int,
        default=None,
        help=f"Max tokens for Drafter and Repair (default: {DEFAULT_DRAFTER_MAX_TOKENS} single / {DEFAULT_PARALLEL_DRAFTER_MAX_TOKENS} per side in --parallel-draft)",
    )
    parser.add_argument(
        "--scout-max-tokens",
        type=int,
        default=DEFAULT_SCOUT_MAX_TOKENS,
        help=f"Max tokens per Scout call (default: {DEFAULT_SCOUT_MAX_TOKENS})",
    )
    parser.add_argument(
        "--planner-max-tokens",
        type=int,
        default=DEFAULT_PLANNER_MAX_TOKENS,
        help=f"Max tokens for Planner call (default: {DEFAULT_PLANNER_MAX_TOKENS})",
    )
    parser.add_argument(
        "--scout-max-words",
        type=int,
        default=DEFAULT_SCOUT_MAX_WORDS,
        help=f"Target max words per Scout packet (default: {DEFAULT_SCOUT_MAX_WORDS})",
    )
    parser.add_argument(
        "--draft-max-words",
        type=int,
        default=DEFAULT_DRAFT_MAX_WORDS,
        help=f"Target max words for the drafted memo (default: {DEFAULT_DRAFT_MAX_WORDS})",
    )
    parser.add_argument(
        "--scratch-dir",
        type=Path,
        help="Optional directory to save scout_*.md and draft.md",
    )
    parser.add_argument(
        "--trace-out", type=Path, help="Optional path to save timing/usage JSON trace"
    )
    parser.add_argument("--review-mode", choices=("ordinary", "patch", "split", "atomic"), default="ordinary",
                        help="Full review, patches, separate editor, or scoped research and issue drafts")
    parser.add_argument(
        "--engine",
        choices=("legacy", "local"),
        default="local",
        help="Pipeline engine: 6-stage local engine (default, schema_version 2.0) or legacy 4-scout",
    )
    parser.add_argument(
        "--neutrino-pool",
        default=None,
        help="Optional NEUTRINO_POOL override for --engine local (url|slots|api_key,...)",
    )
    args = parser.parse_args()

    q = (
        args.question_file.read_text(encoding="utf-8").strip()
        if args.question_file
        else (args.question or "").strip()
    )
    if not q:
        parser.error("Provide a question argument or --question-file")

    if args.engine == "local":
        import local_pipeline

        lpool = local_pipeline.ResilientEndpointPool.from_env(
            args.neutrino_pool, models_yaml=args.models_config
        )
        result = local_pipeline.run_local_pipeline(q, lpool, corpus_dir=ROOT / "corpus")
        if args.trace_out:
            args.trace_out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        sys.stdout.write(result["memo_markdown"])
        return 0

    cfg = parse_models_yaml(args.models_config)
    pool = EndpointPool(cfg)
    pool.override_role("planner", args.planner)
    pool.override_role("scouts", args.scouts)
    pool.override_role("drafter", args.drafter)
    if args.drafter and args.parallel_draft:
        pool.override_role("parallel_drafters", args.drafter)

    answer, trace = run_pipeline(
        q,
        pool,
        scratch_dir=args.scratch_dir,
        parallel_draft=args.parallel_draft,
        review_mode=args.review_mode,
        planner_max_tokens=args.planner_max_tokens,
        scout_max_tokens=args.scout_max_tokens,
        drafter_max_tokens=args.drafter_max_tokens,
        scout_max_words=args.scout_max_words,
        draft_max_words=args.draft_max_words,
    )
    if args.trace_out:
        args.trace_out.write_text(json.dumps(trace, indent=2), encoding="utf-8")
    sys.stdout.write(answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
