#!/usr/bin/env python3
"""Fail-closed parsers, deterministic authority slicing, commentary-hyphen lint,
and guarded LINE <N>: repair engine for RegTest's local pipeline (v2.0).

Key safety invariants (LOCAL_PIPELINE_SPEC.md v2.0):
  - Malformed, truncated, or multi-verdict review/verification replies ALWAYS
    return `verdict = "indeterminate"` (never silently passing as "clean" or "false_alarm").
  - Invalid subsection letters in SPLIT-18 output are rejected (never widening to
    an entire section silently); malformed plans set `plan_fallback = True`.
  - Guarded `LINE <N>:` patches verify reviewed draft SHA-256 hash, restrict edits
    strictly to reviewer-authorized line numbers, and compare individual lint error sets.
  - Stage 5 verifier slices require all ¶N to be in range, extract citations ONLY
    from flagged memo paragraphs (title-aware), and fail closed if commentary exceeds budget.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any, Callable

THINK_RE = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)
UNCLOSED_THINK_RE = re.compile(r"<think>[\s\S]*$", re.IGNORECASE)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
LINE_PATCH_RE = re.compile(r"^\s*LINE\s+(\d+)\s*:\s?(.*)$", re.IGNORECASE)
PARA_REF_RE = re.compile(r"¶\s*(\d+)")
VERDICT_LINE_RE = re.compile(r"(?m)^\s*VERDICT\s*:\s*(.+?)\s*$")
STRICT_LINE_TOKEN_RE = re.compile(
    r"^(?:LINE\s+)?(\d+)(?:\s*-\s*(?:LINE\s+)?(\d+))?(?:\s*\(\s*AFTER\s*\))?$",
    re.IGNORECASE,
)
STRICT_LINES_RE = re.compile(
    r"^\s*(?:LINE\s+)?\d+(?:\s*-\s*(?:LINE\s+)?\d+)?(?:\s*\(\s*AFTER\s*\))?"
    r"(?:\s*,\s*(?:LINE\s+)?\d+(?:\s*-\s*(?:LINE\s+)?\d+)?(?:\s*\(\s*AFTER\s*\))?)*\s*$",
    re.IGNORECASE,
)
BAD_COMMENT_HYPHEN_RE = re.compile(
    r"\bcomments?\s+(\d+\([a-z]\)(?:\([a-z0-9]+\))*)\((\d+)\)(?!(?:\([a-z0-9]+\))*-\d)", re.IGNORECASE
)
BAD_COMMENT_MID_HYPHEN_RE = re.compile(
    r"\bcomments?\s+(?:\d+\.)?(\d+\([a-z]\)(?:\([a-z0-9]+\))*)-(\d+)((?:\([a-z0-9]+\))+-\d+)", re.IGNORECASE
)
PREREQ_SUBSEC_HEADING_RE = re.compile(
    r"^\([a-z]{1,2}\)\s*\*?(?:definitions?|conditions?|scope|coverage|applicability|general\s+rule)\b",
    re.IGNORECASE,
)
# Title-aware CFR / USC citation extractor for Stage 5 memo excerpts
TITLED_SEC_REF_RE = re.compile(
    r"(?:(?P<cfr_title>\d{1,2})\s+C\.?\s?F\.?\s?R\.?\s*§+\s*(?P<cfr_sec>\d+\.\d+[A-Za-z0-9-]*)"
    r"|(?P<usc_title>\d{1,2})\s+U\.?\s?S\.?\s?C\.?\s*§?\s*(?P<usc_sec>\d+[A-Za-z0-9–-]+)"
    r"|(?<![A-Za-z0-9])§+\s*(?P<bare_sec>\d+\.\d+[A-Za-z0-9-]*))",
    re.IGNORECASE,
)


def strip_think(text: str) -> str:
    cleaned = THINK_RE.sub("", text or "")
    cleaned = UNCLOSED_THINK_RE.sub("", cleaned)
    return cleaned.strip()


def extract_json_object(text: str) -> dict[str, Any] | None:
    cleaned = strip_think(text)
    m = JSON_FENCE_RE.search(cleaned)
    raw = m.group(1).strip() if m else cleaned
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        obj = json.loads(raw[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def parse_selector_output(
    text: str,
    valid_ids: set[str],
    max_selected: int = 4,
) -> dict[str, Any]:
    """Parse Stage 1 Controlling-Authority Selector JSON strictly against valid_ids."""
    obj = extract_json_object(text)
    if not obj or not isinstance(obj.get("selected"), list):
        return {
            "selected": [],
            "missing_authorities": [],
            "fallback": True,
            "reason": "unparseable selector JSON",
        }
    selected: list[str] = []
    rejected: list[str] = []
    for item in obj["selected"]:
        if not isinstance(item, str):
            continue
        aid = item.strip()
        if aid in valid_ids:
            if aid not in selected and len(selected) < max_selected:
                selected.append(aid)
        else:
            rejected.append(aid)
    missing = [
        str(x).strip()
        for x in (obj.get("missing_authorities") or [])
        if isinstance(x, str) and str(x).strip()
    ]
    if not selected:
        return {
            "selected": [],
            "missing_authorities": missing,
            "rejected": rejected,
            "fallback": True,
            "reason": "no valid authority_ids selected",
        }
    return {
        "selected": selected,
        "missing_authorities": missing,
        "rejected": rejected,
        "fallback": False,
        "reason": None,
    }


def _norm_letter(raw: str) -> str:
    s = raw.strip().lower()
    if s.startswith("(") and s.endswith(")") and s.count("(") == 1:
        return s[1:-1].strip()
    # Extract leading top-level subsection letter from nested paths like "(c)(2)" or "c(2)(i)"
    m = re.match(r"^\(?([a-z]{1,2})\)?(?:\([0-9a-zA-Z]+\))+$", s)
    if m:
        return m.group(1)
    return s.strip("()")


def parse_split_plan(
    text: str,
    available_outline: dict[str, list[str]],
    max_issues: int = 6,
) -> dict[str, Any]:
    """Fail-closed SPLIT-18 JSON parser.

    Rejects invalid subsection letters rather than widening to the whole section.
    """
    obj = extract_json_object(text)
    if not obj or not isinstance(obj.get("issues"), list) or not obj["issues"]:
        return {
            "issues": [],
            "plan_fallback": True,
            "rejected_subsections": [],
            "reason": "unparseable or empty split plan JSON",
        }

    alias_map: dict[str, str] = {}
    sec_counts: dict[str, int] = {}
    prefix_counts: dict[str, int] = {}
    for aid in available_outline:
        alias_map[aid.lower()] = aid
        if ":" in aid:
            prefix, sec = aid.split(":", 1)
            sec_counts[sec.lower()] = sec_counts.get(sec.lower(), 0) + 1
            prefix_counts[prefix.lower()] = prefix_counts.get(prefix.lower(), 0) + 1
            if prefix.endswith("cfr"):
                title = prefix[:-3]
                alias_map[f"{title} cfr § {sec}".lower()] = aid
                alias_map[f"{title} cfr {sec}".lower()] = aid
            elif prefix.endswith("usc"):
                title = prefix[:-3]
                alias_map[f"{title} u.s.c. § {sec}".lower()] = aid
                alias_map[f"{title} usc {sec}".lower()] = aid
    for aid in available_outline:
        if ":" in aid:
            prefix, sec = aid.split(":", 1)
            if sec_counts.get(sec.lower()) == 1:
                alias_map[sec.lower()] = aid
                alias_map[f"§ {sec.lower()}"] = aid
            if prefix_counts.get(prefix.lower()) == 1:
                alias_map[prefix.lower()] = aid

    parsed_issues: list[dict[str, Any]] = []
    seen_sigs: set[tuple[tuple[str, tuple[str, ...]], ...]] = set()
    rejected_subsections: list[dict[str, str]] = []

    for item in obj["issues"]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        question = str(item.get("question") or "").strip()
        sec_map = item.get("sections")
        if not title or not question or not isinstance(sec_map, dict):
            continue

        clean_sections: dict[str, list[str]] = {}
        for raw_sec, raw_letters in sec_map.items():
            if not isinstance(raw_sec, str):
                continue
            key = re.sub(r"\s+", " ", raw_sec.strip()).lower()
            aid = alias_map.get(key)
            if not aid:
                rejected_subsections.append({"section": raw_sec, "reason": "unknown authority"})
                continue
            valid_letters = set(available_outline.get(aid) or [])
            if not isinstance(raw_letters, list):
                rejected_subsections.append({"section": aid, "reason": "invalid letter list"})
                continue
            if not valid_letters:
                clean_sections[aid] = []
                continue
            kept: list[str] = []
            for rl in raw_letters:
                if not isinstance(rl, str):
                    continue
                letter = _norm_letter(rl)
                if letter in valid_letters:
                    if letter not in kept:
                        kept.append(letter)
                else:
                    rejected_subsections.append({"section": aid, "letter": rl, "reason": "invalid subsection"})
            if kept:
                clean_sections[aid] = kept

        if not clean_sections:
            continue
        sig = tuple(sorted((k, tuple(sorted(v))) for k, v in clean_sections.items()))
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)
        parsed_issues.append({
            "issue_id": f"issue_{len(parsed_issues) + 1}",
            "title": title,
            "question": question,
            "sections": clean_sections,
        })
        if len(parsed_issues) >= max_issues:
            break

    if not parsed_issues:
        return {
            "issues": [],
            "plan_fallback": True,
            "rejected_subsections": rejected_subsections,
            "reason": "no valid issues after strict outline validation",
        }

    return {
        "issues": parsed_issues,
        "plan_fallback": False,
        "rejected_subsections": rejected_subsections,
        "reason": None,
    }


def _parse_finding_blocks(text: str) -> list[dict[str, str]]:
    """Parse plain-text FINDING blocks into dicts of lowercase keys.

    Accepts harmless formatting variants of the block header (e.g., `FINDING`,
    `FINDING 1`, `FINDING:`, `**FINDING 1:**`, `### FINDING`) and optional
    markdown bolding or leading bullets on field labels (`**SEVERITY:**`,
    `- LINES:`), while remaining fail-closed on missing required fields.
    """
    blocks = re.split(
        r"(?m)^\s*(?:#{1,4}\s*)?(?:\*{1,2})?FINDING(?:\s+\d+)?\s*:?\s*(?:\*{1,2})?\s*:?\s*$",
        text,
    )
    findings: list[dict[str, str]] = []
    field_re = re.compile(
        r"^(?:[-*•]\s+)?(?:\*{1,2})?([A-Z_]+)(?:\*{1,2})?\s*:\s*(?:\*{1,2})?(.*)$"
    )
    for block in blocks[1:]:
        entry: dict[str, str] = {}
        cur_key: str | None = None
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            m = field_re.match(line)
            if m:
                cur_key = m.group(1).lower()
                val = m.group(2).strip()
                if val.endswith("**") and not val.startswith("**"):
                    val = val[:-2].strip()
                entry[cur_key] = val
            elif cur_key:
                entry[cur_key] = (entry[cur_key] + " " + line).strip()
        if entry:
            findings.append(entry)
    return findings


def parse_review_findings(text: str, finish_reason: str | None = None) -> dict[str, Any]:
    """Fail-closed REVIEW-21 parser.

    Requires exactly ONE unambiguous VERDICT line. NEVER returns 'clean' on
    malformed, truncated, multi-verdict, or empty-finding NEEDS_FIX replies.
    """
    if finish_reason == "length":
        return {"verdict": "indeterminate", "findings": [], "reason": "truncated output"}
    cleaned = strip_think(text)
    if not cleaned:
        return {"verdict": "indeterminate", "findings": [], "reason": "empty review reply"}

    verdicts = [v.strip().upper() for v in VERDICT_LINE_RE.findall(cleaned)]
    if len(verdicts) != 1 or verdicts[0] not in ("CLEAN", "NEEDS_FIX"):
        return {
            "verdict": "indeterminate",
            "findings": [],
            "reason": f"expected single exact CLEAN/NEEDS_FIX verdict, found {verdicts}",
        }

    verdict_raw = verdicts[0]
    findings = _parse_finding_blocks(cleaned)

    if verdict_raw == "CLEAN":
        if findings:
            return {
                "verdict": "indeterminate",
                "findings": findings,
                "reason": "contradictory CLEAN verdict with FINDING blocks",
            }
        return {"verdict": "clean", "findings": [], "reason": None}

    valid: list[dict[str, Any]] = []
    for f in findings:
        sev = f.get("severity", "").lower()
        if sev not in ("unsafe", "minor"):
            return {
                "verdict": "indeterminate",
                "findings": [],
                "reason": f"malformed FINDING block: invalid or missing SEVERITY ({f.get('severity', '')!r})",
            }
        if not f.get("problem") or not f.get("fix"):
            return {
                "verdict": "indeterminate",
                "findings": [],
                "reason": "malformed FINDING block: missing required PROBLEM or FIX",
            }
        raw_lines = f.get("lines", "").strip()
        lines_list: list[int] = []
        if raw_lines:
            if not STRICT_LINES_RE.match(raw_lines):
                return {
                    "verdict": "indeterminate",
                    "findings": [],
                    "reason": f"malformed LINES field: {raw_lines!r}",
                }
            parsed_nums: set[int] = set()
            for part in raw_lines.split(","):
                part = part.strip()
                m_tok = STRICT_LINE_TOKEN_RE.match(part)
                if not m_tok:
                    return {
                        "verdict": "indeterminate",
                        "findings": [],
                        "reason": f"malformed LINES field: {raw_lines!r}",
                    }
                lo = int(m_tok.group(1))
                if m_tok.group(2) is not None:
                    hi = int(m_tok.group(2))
                    if lo < 1 or hi < lo or (hi - lo) > 200:
                        return {
                            "verdict": "indeterminate",
                            "findings": [],
                            "reason": f"invalid LINES range: {part!r}",
                        }
                    parsed_nums.update(range(lo, hi + 1))
                else:
                    if lo < 1:
                        return {
                            "verdict": "indeterminate",
                            "findings": [],
                            "reason": f"invalid LINE number: {part!r}",
                        }
                    parsed_nums.add(lo)
            lines_list = sorted(parsed_nums)
        valid.append({
            "severity": sev,
            "lines": lines_list,
            "rule": f.get("rule", ""),
            "problem": f["problem"],
            "fix": f["fix"],
        })
    if not valid:
        return {
            "verdict": "indeterminate",
            "findings": [],
            "reason": "VERDICT: NEEDS_FIX had zero parseable FINDING blocks",
        }
    return {"verdict": "needs_fix", "findings": valid, "reason": None}


def parse_contradiction_candidates(text: str, finish_reason: str | None = None) -> dict[str, Any]:
    """Fail-closed CONTRADICTION-23 spotter parser (single verdict; strips blind `fix`)."""
    if finish_reason == "length":
        return {"verdict": "indeterminate", "candidates": [], "reason": "truncated output"}
    cleaned = strip_think(text)
    if not cleaned:
        return {"verdict": "indeterminate", "candidates": [], "reason": "empty spotter reply"}

    verdicts = [v.upper() for v in VERDICT_LINE_RE.findall(cleaned)]
    if len(verdicts) != 1 or verdicts[0] not in ("CLEAN", "NEEDS_FIX"):
        return {
            "verdict": "indeterminate",
            "candidates": [],
            "reason": f"expected single CLEAN/NEEDS_FIX verdict, found {verdicts}",
        }

    verdict_raw = verdicts[0]
    blocks = _parse_finding_blocks(cleaned)
    if verdict_raw == "CLEAN":
        if blocks:
            return {"verdict": "indeterminate", "candidates": [], "reason": "CLEAN with findings"}
        return {"verdict": "clean", "candidates": [], "reason": None}

    candidates: list[dict[str, Any]] = []
    for b in blocks:
        if not b.get("problem"):
            continue
        paras = [int(n) for n in PARA_REF_RE.findall(b.get("paragraphs", ""))]
        candidates.append({
            "paragraphs": paras,
            "paragraphs_raw": b.get("paragraphs", ""),
            "problem": b["problem"],
        })
    if not candidates:
        return {
            "verdict": "indeterminate",
            "candidates": [],
            "reason": "VERDICT: NEEDS_FIX had zero parseable candidate blocks",
        }
    return {"verdict": "needs_fix", "candidates": candidates, "reason": None}


def parse_verification(text: str, finish_reason: str | None = None) -> dict[str, Any]:
    """Fail-closed VERIFY-24 isolated verifier parser.

    Requires exactly ONE unambiguous VERDICT line. NEVER returns 'false_alarm'
    on malformed, truncated, multi-verdict, or incomplete GENUINE replies.
    """
    if finish_reason == "length":
        return {"verdict": "indeterminate", "reason": "truncated output"}
    cleaned = strip_think(text)
    if not cleaned:
        return {"verdict": "indeterminate", "reason": "empty verifier reply"}

    verdicts = [v.upper() for v in VERDICT_LINE_RE.findall(cleaned)]
    if len(verdicts) != 1 or verdicts[0] not in ("FALSE_ALARM", "GENUINE"):
        return {
            "verdict": "indeterminate",
            "reason": f"expected single FALSE_ALARM/GENUINE verdict, found {verdicts}",
        }

    verdict_raw = verdicts[0]
    fields: dict[str, str] = {}
    cur_key: str | None = None
    field_re = re.compile(r"^([A-Z_]+)\s*:\s*(.*)$")
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        fm = field_re.match(line)
        if fm:
            cur_key = fm.group(1).lower()
            fields[cur_key] = fm.group(2).strip()
        elif cur_key:
            fields[cur_key] = (fields[cur_key] + " " + line).strip()

    if verdict_raw == "FALSE_ALARM":
        if not fields.get("reason"):
            return {"verdict": "indeterminate", "reason": "FALSE_ALARM missing REASON"}
        return {"verdict": "false_alarm", "reason": fields["reason"]}

    if not fields.get("problem") or not fields.get("fix"):
        return {
            "verdict": "indeterminate",
            "reason": "VERDICT: GENUINE missing required PROBLEM or FIX",
        }
    return {
        "verdict": "genuine",
        "paragraphs": [int(n) for n in PARA_REF_RE.findall(fields.get("paragraphs", ""))],
        "rule": fields.get("rule", ""),
        "problem": fields["problem"],
        "fix": fields["fix"],
        "reason": None,
    }


COMMENT_PINPOINT_RE = re.compile(
    r"\bcomments?\s+(?:\d+\.)?(\d+\([a-z]{1,2}\)(?:\([a-z0-9]+\))*)-(\d+)\b",
    re.IGNORECASE,
)
COMMENT_HEADING_PATH_RE = re.compile(
    r"^(?:[A-Z0-9IVXLC]+\.\s+)?(?:Paragraph\s+|Section\s+|§\s*)?(?:\d+\.)?(\d+\([a-z]{1,2}\)(?:\([a-z0-9]+\))*)(?=$|[\s.,;:—–-])",
    re.IGNORECASE,
)


COMMENT_HEADER_PART_RE = re.compile(r"^###\s+\d+cfr:(\d+)\.", re.IGNORECASE)


def _index_commentary_pinpoints(
    known_corpus_text: str,
) -> tuple[dict[tuple[str, str], set[str]], dict[str, set[str]]]:
    """Index Supplement I commentary headings and their direct numbered comment items.

    Returns `(part_heading_to_nums, section_to_parts)`, where `part_heading_to_nums`
    maps `(part, path)` (e.g. `('1005', '11(a)')`) to sets of direct numbered
    comment strings like `{'1', '2'}`, preventing cross-part collisions (e.g. 1005.11 vs 1026.11).
    """
    part_heading_to_nums: dict[tuple[str, str], set[str]] = {}
    section_to_parts: dict[str, set[str]] = {}
    cur_path: str | None = None
    cur_part: str = ""
    in_commentary = False

    for raw_line in known_corpus_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("### "):
            in_commentary = ("#supp-i" in stripped.lower() or "#appendix-e" in stripped.lower())
            pm = COMMENT_HEADER_PART_RE.match(stripped)
            cur_part = pm.group(1) if pm else ""
            cur_path = None
            continue
        if not in_commentary:
            continue

        htext: str | None = None
        m_md = re.match(r"^#{2,5}\s+(.+?)\s*$", stripped)
        if m_md:
            htext = m_md.group(1).strip()
        else:
            m_it = re.match(r"^\*([^*\n]{2,180})\*\s*$", stripped)
            if m_it:
                htext = m_it.group(1).strip()
        if htext:
            hm = COMMENT_HEADING_PATH_RE.match(htext)
            if hm:
                cur_path = hm.group(1).lower()
                part_heading_to_nums.setdefault((cur_part, cur_path), set())
                sec_prefix = cur_path.split("(", 1)[0]
                section_to_parts.setdefault(sec_prefix, set()).add(cur_part)
            else:
                cur_path = None
            continue

        if cur_path is not None:
            nm = re.match(r"^(\d+)\.\s+", stripped)
            if nm:
                part_heading_to_nums[(cur_part, cur_path)].add(nm.group(1))
    return part_heading_to_nums, section_to_parts


def check_commentary_hyphens(
    text: str,
    *,
    known_corpus_text: str | None = None,
) -> list[dict[str, Any]]:
    """Deterministic Supplement I commentary-hyphen and pinpoint-hierarchy lint.

    1. Flags trailing-parenthesis commentary citations without a hyphen before
       the comment number (e.g., `comment 8(a)(3)`, `comment 38(d)(2)`,
       `comment 17(b)(1)(2)`), while allowing valid hyphenated pinpoints like
       `comment 13(d)(1)-5` or `comment 11(b)(1)-1`.
    2. When `known_corpus_text` includes official commentary for a cited section,
       verifies that each hyphenated commentary pinpoint (`comment 11(a)-3`)
       actually exists under that exact commentary heading (keyed by CFR part
       so sections sharing a short number across parts never collide).
    """
    hits: list[dict[str, Any]] = []
    part_heading_to_nums: dict[tuple[str, str], set[str]] = {}
    section_to_parts: dict[str, set[str]] = {}
    if known_corpus_text:
        part_heading_to_nums, section_to_parts = _index_commentary_pinpoints(known_corpus_text)

    for idx, line in enumerate(text.splitlines(), start=1):
        for m in BAD_COMMENT_HYPHEN_RE.finditer(line):
            prefix, num = m.group(1), m.group(2)
            hits.append({
                "line": idx,
                "citation": m.group(0),
                "reason": f"malformed commentary pinpoint (use {prefix}-{num})",
            })
        for m in BAD_COMMENT_MID_HYPHEN_RE.finditer(line):
            prefix, num, tail = m.group(1), m.group(2), m.group(3)
            hits.append({
                "line": idx,
                "citation": m.group(0),
                "reason": f"malformed commentary pinpoint (use {prefix}({num}){tail})",
            })
        if section_to_parts:
            line_parts = set(re.findall(r"\b(\d{3,4})\.\d+", line))
            for m in COMMENT_PINPOINT_RE.finditer(line):
                path_raw, num = m.group(1), m.group(2)
                path = path_raw.lower()
                sec_prefix = path.split("(", 1)[0]
                cand_parts = section_to_parts.get(sec_prefix)
                if not cand_parts:
                    continue
                # Narrow to explicit part(s) on this line if any match; otherwise check all indexed parts
                explicit = re.search(r"\b(\d{3,4})\." + re.escape(sec_prefix) + r"\(", m.group(0))
                if explicit and explicit.group(1) in cand_parts:
                    target_parts = {explicit.group(1)}
                elif line_parts & cand_parts:
                    target_parts = line_parts & cand_parts
                else:
                    target_parts = cand_parts
                if any(num in part_heading_to_nums.get((p, path), set()) for p in target_parts):
                    continue
                matched_parts_with_heading = [p for p in sorted(target_parts) if (p, path) in part_heading_to_nums]
                if matched_parts_with_heading:
                    p0 = matched_parts_with_heading[0]
                    valid_nums = part_heading_to_nums[(p0, path)]
                    child_path = f"{path}({num})"
                    if (p0, child_path) in part_heading_to_nums and part_heading_to_nums[(p0, child_path)]:
                        first_child_num = sorted(part_heading_to_nums[(p0, child_path)], key=int)[0]
                        suggestion = f"check {child_path}-{first_child_num}"
                    else:
                        suggestion = (
                            f"heading {path_raw} has no direct comment -{num}"
                            if not valid_nums
                            else f"heading {path_raw} only has comments {sorted(valid_nums, key=int)}"
                        )
                    hits.append({
                        "line": idx,
                        "citation": m.group(0),
                        "reason": f"commentary pinpoint not found in supplied commentary ({suggestion})",
                    })
    return hits


COMMENT_AS_SEC_CITE_RE = re.compile(
    r"(?<!comment\s)(?<!comments\s)(?:\b\d{1,2}\s+C\.?\s?F\.?\s?R\.?\s*)?§+\s*(\d{3,4})\.(\d+[a-z]?)\(([a-z]{1,2})\)((?:\([a-z0-9]+\))*)\((\d+)\)",
    re.IGNORECASE,
)


def normalize_commentary_hyphens(text: str) -> str:
    """Deterministically repair mechanical Supplement I commentary-hyphen typos.

    Fixes `comment 8(e)(2)` -> `comment 8(e)-2` and `comment 38(d)-2(ii)-1` ->
    `comment 38(d)(2)(ii)-1` without touching legal substance or valid pinpoints.
    """
    if not text:
        return text

    def _fix_trailing(m: re.Match[str]) -> str:
        lead = m.group(0)[: m.start(1) - m.start(0)]
        return f"{lead}{m.group(1)}-{m.group(2)}"

    def _fix_mid(m: re.Match[str]) -> str:
        lead = m.group(0)[: m.start(1) - m.start(0)]
        return f"{lead}{m.group(1)}({m.group(2)}){m.group(3)}"

    fixed = BAD_COMMENT_MID_HYPHEN_RE.sub(_fix_mid, text)
    fixed = BAD_COMMENT_HYPHEN_RE.sub(_fix_trailing, fixed)
    return fixed


def normalize_commentary_section_citations(
    text: str,
    known_corpus_text: str | None,
    is_invalid_cfr_fn: Callable[[str], bool],
) -> str:
    """Rewrite malformed `§ PART.SEC(sub)(N)` commentary citations to `comment SEC(sub)-N`
    ONLY when:
      1. `(PART, SEC(sub))` has direct numbered comment `N` in `known_corpus_text`, AND
      2. `is_invalid_cfr_fn(match)` confirms the original string is NOT a valid CFR subsection.

    Never touches valid CFR subsections or non-existent commentary numbers.
    """
    if not text or not known_corpus_text:
        return text
    part_heading_to_nums, _ = _index_commentary_pinpoints(known_corpus_text)
    if not part_heading_to_nums:
        return text

    cache: dict[str, bool] = {}

    def _replace(m: re.Match[str]) -> str:
        raw = m.group(0)
        part = m.group(1)
        sec = m.group(2)
        ltr = m.group(3)
        mid = m.group(4) or ""
        num = m.group(5)
        path_key = f"{sec}({ltr}){mid}".lower()
        if num not in part_heading_to_nums.get((part, path_key), set()):
            return raw
        if raw not in cache:
            cache[raw] = bool(is_invalid_cfr_fn(raw))
        if not cache[raw]:
            return raw
        return f"comment {sec}({ltr}){mid}-{num}"

    return COMMENT_AS_SEC_CITE_RE.sub(_replace, text)


TRAILING_INCOMPLETE_CITE_RE = re.compile(
    r"(?:§\s*\d*\.?|C\.?\s?F\.?\s?R\.?\s*§?|U\.?\s?S\.?\s?C\.?\s*§?)$",
    re.IGNORECASE,
)


def detect_draft_truncation_or_loop(
    text: str,
    finish_reason: str | None = None,
) -> tuple[bool, str | None]:
    """Deterministically detect truncated or repetition-looped Stage 3 sub-issue drafts."""
    if finish_reason == "length":
        return True, "finish_reason=length"
    cleaned = (text or "").strip()
    if not cleaned:
        return True, "empty draft"

    non_empty = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    counts: dict[str, int] = {}
    dup_total = 0
    for ln in non_empty:
        if len(ln) < 25:
            continue
        prev = counts.get(ln, 0)
        counts[ln] = prev + 1
        if prev >= 1:
            dup_total += 1
        if counts[ln] >= 4:
            return True, f"repetition loop (line repeated {counts[ln]} times)"
    if dup_total >= 6:
        return True, f"repetition loop ({dup_total} duplicate lines)"

    last_line = non_empty[-1]
    if TRAILING_INCOMPLETE_CITE_RE.search(last_line):
        return True, f"mid-citation cutoff ({last_line[-30:]!r})"
    if not last_line.startswith("#") and not last_line.startswith("|"):
        tail_ch = last_line.rstrip("*_`\"'”’")[-1:] if last_line.rstrip("*_`\"'”’") else ""
        if tail_ch and tail_ch not in ".!?:)]}":
            return True, f"mid-sentence cutoff ({last_line[-30:]!r})"
    return False, None


def apply_guarded_line_patch(
    draft: str,
    expected_draft_hash: str,
    authorized_lines: set[int],
    patch_text: str,
    lint_error_keys_fn: Callable[[str], set[tuple[int, str, str]]],
    *,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    """Apply `LINE <N>: <replacement>` edits with strict safety guards:
      1. Rejects truncated repair output (`finish_reason == "length"`).
      2. Draft SHA-256 must match `expected_draft_hash` (bound to reviewed draft).
      3. `authorized_lines` must be non-empty and EVERY edited line must be in it.
      4. Individual lint error set after patch must introduce ZERO new lint errors.
    """
    if finish_reason == "length":
        return {
            "draft": draft,
            "accepted": False,
            "reason": "repair output truncated (finish_reason=length)",
            "edits": [],
        }
    if not authorized_lines:
        return {
            "draft": draft,
            "accepted": False,
            "reason": "empty authorized line set (fail-closed)",
            "edits": [],
        }

    actual_hash = hashlib.sha256(draft.encode("utf-8")).hexdigest()
    if actual_hash != expected_draft_hash:
        return {
            "draft": draft,
            "accepted": False,
            "reason": "draft hash mismatch (stale edit rejected)",
            "edits": [],
        }

    lines = draft.splitlines()
    edits: list[tuple[int, str]] = []
    seen_edit_lines: set[int] = set()
    for raw_line in strip_think(patch_text).splitlines():
        m = LINE_PATCH_RE.match(raw_line)
        if not m:
            continue
        lineno = int(m.group(1))
        replacement = m.group(2)
        if not replacement.strip():
            return {
                "draft": draft,
                "accepted": False,
                "reason": f"blank replacement for line {lineno} rejected (fail-closed)",
                "edits": [],
            }
        if lineno in seen_edit_lines:
            return {
                "draft": draft,
                "accepted": False,
                "reason": f"duplicate edit for line {lineno} rejected (fail-closed)",
                "edits": [],
            }
        seen_edit_lines.add(lineno)
        edits.append((lineno, replacement))

    if not edits:
        return {
            "draft": draft,
            "accepted": False,
            "reason": "no parseable LINE <N>: edits",
            "edits": [],
        }

    for lineno, _ in edits:
        if lineno < 1 or lineno > len(lines):
            return {
                "draft": draft,
                "accepted": False,
                "reason": f"line {lineno} out of bounds (1..{len(lines)})",
                "edits": [],
            }
        if lineno not in authorized_lines:
            return {
                "draft": draft,
                "accepted": False,
                "reason": f"line {lineno} not in authorized edit set {sorted(authorized_lines)}",
                "edits": [],
            }

    before_errors = lint_error_keys_fn(draft)
    candidate_lines = list(lines)
    applied: list[dict[str, Any]] = []
    noop_lines: list[int] = []
    for lineno, replacement in edits:
        orig = candidate_lines[lineno - 1]
        orig_indent = orig[: len(orig) - len(orig.lstrip(" \t"))]
        if orig_indent and not replacement.startswith((" ", "\t")):
            replacement = orig_indent + replacement
        if replacement == orig:
            noop_lines.append(lineno)
            continue
        candidate_lines[lineno - 1] = replacement
        applied.append({"line": lineno, "original": orig, "replacement": replacement})

    if not applied:
        return {
            "draft": draft,
            "accepted": False,
            "reason": "no-op edit (replacement identical to original)",
            "noop_lines": noop_lines,
            "edits": [],
        }

    candidate_draft = "\n".join(candidate_lines) + ("\n" if draft.endswith("\n") else "")
    after_errors = lint_error_keys_fn(candidate_draft)
    introduced = after_errors - before_errors
    if introduced:
        return {
            "draft": draft,
            "accepted": False,
            "reason": f"patch introduced {len(introduced)} new lint error(s)",
            "introduced_errors": sorted(introduced),
            "edits": applied,
        }

    return {
        "draft": candidate_draft,
        "accepted": True,
        "reason": "ok",
        "noop_lines": noop_lines,
        "edits": applied,
    }


def parse_omission_findings(text: str, finish_reason: str | None = None) -> dict[str, Any]:
    """Fail-closed OMISSION-25 parser supporting explicit INSERT_AFTER line anchors.

    Requires exactly ONE VERDICT line (`COMPLETE` or `MISSING_OBLIGATIONS`).
    """
    if finish_reason == "length":
        return {"verdict": "indeterminate", "omissions": [], "reason": "truncated output"}
    cleaned = strip_think(text)
    if not cleaned:
        return {"verdict": "indeterminate", "omissions": [], "reason": "empty omission reply"}

    verdicts = [v.strip().upper() for v in VERDICT_LINE_RE.findall(cleaned)]
    if len(verdicts) != 1 or verdicts[0] not in ("COMPLETE", "MISSING_OBLIGATIONS"):
        return {
            "verdict": "indeterminate",
            "omissions": [],
            "reason": f"expected single COMPLETE/MISSING_OBLIGATIONS verdict, found {verdicts}",
        }

    blocks = re.split(
        r"(?m)^\s*(?:#{1,4}\s*)?(?:\*{1,2})?OMISSION(?:\s+\d+)?\s*:?\s*(?:\*{1,2})?\s*:?\s*$",
        cleaned,
    )
    field_re = re.compile(
        r"^(?:[-*•]\s+)?(?:\*{1,2})?([A-Z_]+)(?:\*{1,2})?\s*:\s*(?:\*{1,2})?(.*)$"
    )
    raw_omissions: list[dict[str, str]] = []
    for block in blocks[1:]:
        entry: dict[str, str] = {}
        cur_key: str | None = None
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            m = field_re.match(line)
            if m:
                cur_key = m.group(1).lower()
                val = m.group(2).strip()
                if val.endswith("**") and not val.startswith("**"):
                    val = val[:-2].strip()
                entry[cur_key] = val
            elif cur_key:
                entry[cur_key] = (entry[cur_key] + " " + line).strip()
        if entry:
            raw_omissions.append(entry)

    if verdicts[0] == "COMPLETE":
        if raw_omissions:
            return {
                "verdict": "indeterminate",
                "omissions": [],
                "reason": "contradictory COMPLETE verdict with OMISSION blocks",
            }
        return {"verdict": "complete", "omissions": [], "reason": None}

    valid: list[dict[str, Any]] = []
    for o in raw_omissions:
        raw_after = str(o.get("insert_after", "")).strip()
        m_num = re.match(r"^(?:LINE\s+)?(\d+)$", raw_after, re.IGNORECASE)
        if not m_num:
            return {
                "verdict": "indeterminate",
                "omissions": [],
                "reason": f"malformed INSERT_AFTER field: {raw_after!r}",
            }
        insert_after = int(m_num.group(1))
        missing_el = str(o.get("missing_element") or "").strip()
        add_text = str(o.get("add_text") or "").strip()
        if not missing_el or not add_text:
            return {
                "verdict": "indeterminate",
                "omissions": [],
                "reason": "malformed OMISSION block: missing MISSING_ELEMENT or ADD_TEXT",
            }
        valid.append({
            "rule": str(o.get("rule") or "").strip(),
            "insert_after": insert_after,
            "missing_element": missing_el,
            "add_text": add_text,
        })
    if not valid:
        return {
            "verdict": "indeterminate",
            "omissions": [],
            "reason": "VERDICT: MISSING_OBLIGATIONS had zero parseable OMISSION blocks",
        }
    return {"verdict": "missing_obligations", "omissions": valid, "reason": None}


def apply_guarded_line_insertion(
    draft: str,
    expected_draft_hash: str,
    insertions: list[dict[str, Any]],
    lint_error_keys_fn: Callable[[str], set[tuple[int, str, str]]],
) -> dict[str, Any]:
    """Insert verified missing-obligation text after authorized line anchors.

    Checks draft SHA-256, bounds (`0 <= insert_after <= len(lines)`), non-empty
    `add_text`, and zero newly introduced lint errors.
    """
    actual_hash = hashlib.sha256(draft.encode("utf-8")).hexdigest()
    if actual_hash != expected_draft_hash:
        return {
            "draft": draft,
            "accepted": False,
            "reason": "draft hash mismatch (stale insertion rejected)",
            "insertions": [],
        }
    if not insertions:
        return {"draft": draft, "accepted": False, "reason": "no insertions provided", "insertions": []}

    lines = draft.splitlines()
    valid_ins: list[tuple[int, str, dict[str, Any]]] = []
    for ins in insertions:
        idx = int(ins.get("insert_after", -1))
        add_text = str(ins.get("add_text") or "").strip()
        if idx < 0 or idx > len(lines):
            return {
                "draft": draft,
                "accepted": False,
                "reason": f"insert_after {idx} out of bounds (0..{len(lines)})",
                "insertions": [],
            }
        if not add_text:
            return {
                "draft": draft,
                "accepted": False,
                "reason": "empty add_text rejected (fail-closed)",
                "insertions": [],
            }
        valid_ins.append((idx, add_text, ins))

    before_errors = {(c, r) for (_ln, c, r) in lint_error_keys_fn(draft)}
    candidate_lines = list(lines)
    applied: list[dict[str, Any]] = []
    # Insert from bottom to top so earlier line numbers remain stable
    for idx, add_text, ins in sorted(valid_ins, key=lambda x: x[0], reverse=True):
        candidate_lines.insert(idx, add_text)
        applied.append({
            "insert_after": idx,
            "inserted_line": idx + 1,
            "rule": str(ins.get("rule") or ""),
            "missing_element": str(ins.get("missing_element") or ""),
            "add_text": add_text,
        })
    applied.reverse()

    candidate_draft = "\n".join(candidate_lines) + ("\n" if draft.endswith("\n") else "")
    after_errors = {(c, r) for (_ln, c, r) in lint_error_keys_fn(candidate_draft)}
    introduced = after_errors - before_errors
    if introduced:
        return {
            "draft": draft,
            "accepted": False,
            "reason": f"insertion introduced {len(introduced)} new lint error(s)",
            "introduced_errors": sorted(introduced),
            "insertions": applied,
        }
    return {
        "draft": candidate_draft,
        "accepted": True,
        "reason": "ok",
        "insertions": applied,
    }


def _slice_commentary_for_subsections(
    interp_body: str,
    section: str,
    letters: list[str],
) -> tuple[str, bool]:
    """When specific subsections (e.g., ['b']) are requested, extract general
    section-level commentary plus matching subsection commentary blocks from
    Supplement I / Appendix E (supporting both Markdown `###` headings and
    italicized `*9(a) ...*` / `*Paragraph 9(a)(1).*` headings).

    Returns `(sliced_body, was_subsection_scoped)`. Falls back to full commentary
    `(interp_body, False)` if no subsection headings match.
    """
    if not letters or not interp_body:
        return interp_body, False
    lines = interp_body.splitlines()
    short_sec = section.split(".")[-1] if "." in section else section
    target_letters = {l.lower() for l in letters}

    sub_heading_re = re.compile(
        rf"^(?:[A-Z0-9IVXLC]+\.\s+)?(?:Paragraph\s+|Section\s+|§\s*)?(?:\b{re.escape(section)}|\b{re.escape(short_sec)})?\s*\(([a-z]{{1,2}})\)",
        re.IGNORECASE,
    )

    sub_starts: list[tuple[int, str, str]] = []  # (line_idx, heading_text, matched_letter)
    for idx, ln in enumerate(lines):
        if idx == 0:
            continue
        stripped = ln.strip()
        htext: str | None = None
        m_md = re.match(r"^(#{2,5})\s+(.+?)\s*$", stripped)
        if m_md:
            htext = m_md.group(2).strip()
        else:
            m_it = re.match(r"^\*([^*\n]{2,180})\*\s*$", stripped)
            if m_it:
                htext = m_it.group(1).strip()
        if not htext:
            continue
        hm = sub_heading_re.match(htext)
        if hm:
            sub_starts.append((idx, htext, hm.group(1).lower()))

    if not sub_starts:
        return interp_body, False

    matched_blocks: list[str] = []
    for i, (s_idx, _htext, letter) in enumerate(sub_starts):
        e_idx = sub_starts[i + 1][0] if i + 1 < len(sub_starts) else len(lines)
        if letter in target_letters:
            matched_blocks.append("\n".join(lines[s_idx:e_idx]).strip())

    if not matched_blocks:
        return interp_body, False

    # Preserve section header AND any general section-level commentary preceding the first subsection heading
    preamble = "\n".join(lines[: sub_starts[0][0]]).strip()
    if preamble:
        return preamble + "\n\n" + "\n\n".join(matched_blocks), True
    return "\n\n".join(matched_blocks), True


def split_commentary_into_parts(body: str, max_part_chars: int = 55000) -> list[str]:
    """Split an oversized commentary block along its Markdown/italicized sub-headings
    into balanced parts, each fitting within `max_part_chars` (preserving the top header).
    """
    if not body or len(body) <= max_part_chars:
        return [body] if body else []
    lines = body.splitlines()
    sub_starts: list[int] = []
    for idx, ln in enumerate(lines):
        if idx <= 2:
            continue
        stripped = ln.strip()
        if re.match(r"^#{2,5}\s+", stripped) or re.match(r"^\*[^*\n]{2,180}\*\s*$", stripped):
            sub_starts.append(idx)
    if len(sub_starts) < 2:
        return [body]

    header = "\n".join(lines[: sub_starts[0]]).strip()
    header_prefix = (header + "\n\n") if header else ""
    blocks: list[str] = []
    for i, s_idx in enumerate(sub_starts):
        e_idx = sub_starts[i + 1] if i + 1 < len(sub_starts) else len(lines)
        blk = "\n".join(lines[s_idx:e_idx]).strip()
        if blk:
            blocks.append(blk)

    parts: list[str] = []
    cur: list[str] = []
    cur_len = len(header_prefix)
    for blk in blocks:
        add_len = len(blk) + 2
        if cur and cur_len + add_len > max_part_chars:
            parts.append(header_prefix + "\n\n".join(cur))
            cur = [blk]
            cur_len = len(header_prefix) + len(blk)
        else:
            cur.append(blk)
            cur_len += add_len
    if cur:
        parts.append(header_prefix + "\n\n".join(cur))
    return parts if len(parts) >= 2 else [body]


LETTERED_DEF_START_RE = re.compile(
    r"(?m)^\s*(?:##+\s*)?\([a-z]{1,2}\)\s+(?:\*([^*\n]{2,70})\*|\"([^\"\n]{2,70})\"|\u201c([^\u201d\n]{2,70})\u201d|([A-Z][^.\n]{1,60}?)(?:\.|\s+means\b))"
)
DEF_ITEM_START_RE = re.compile(
    r"(?m)^\s*(?:##+\s*)?\((?:[a-z]{1,2}|\d{1,3})\)\s+(?:\*([^*\n]{2,70})\*|\"([^\"\n]{2,70})\"|\u201c([^\u201d\n]{2,70})\u201d|([A-Z][^.\n]{1,60}?)(?:\.|\s+means\b))"
)
DEF_EXCLUSION_LABEL_RE = re.compile(
    r"\b(?:exclusions?|exceptions?|limitations?|not\s+includ|does\s+not\s+include|coverage|small\s+value)\b",
    re.IGNORECASE,
)


def _norm_defined_term(raw_term: str) -> str:
    return re.sub(r"\s+means\b.*", "", raw_term, flags=re.IGNORECASE).strip(" .,:;").lower()


def _extract_defined_terms(def_body: str) -> set[str]:
    terms: set[str] = set()
    if not def_body or not def_body.strip():
        return terms
    matches = list(LETTERED_DEF_START_RE.finditer(def_body)) or list(DEF_ITEM_START_RE.finditer(def_body))
    for m in matches:
        raw_term = next((g for g in m.groups() if g), "")
        if raw_term:
            norm = _norm_defined_term(raw_term)
            if len(norm) >= 3:
                terms.add(norm)
    return terms


def _narrow_definitions_body(
    def_body: str,
    reference_text_low: str,
    *,
    exclude_terms: set[str] | None = None,
) -> tuple[str, bool]:
    """Narrow a multi-item definitions section/subsection to only the defined terms
    that actually appear in `reference_text_low` (and are not superseded by
    `exclude_terms` from a specialized subpart definitions section).

    Preserves nested numbered sub-paragraphs (such as `(1) General definition.`
    and `(2) Exclusions from coverage.`) inside their parent lettered definition
    so narrowing never strips coverage exclusions or thresholds.
    """
    if not def_body or not def_body.strip():
        return def_body, False
    # Split at top-level lettered definitions when present so nested (1)/(2) and Roman-numeral
    # (i)/(ii)/(iii) exclusions stay attached to their parent definition.
    raw_lettered = list(LETTERED_DEF_START_RE.finditer(def_body))
    lettered_matches: list[re.Match[str]] = []
    prev_lbl = ""
    for m in raw_lettered:
        lbl_m = re.search(r"\(([a-z]{1,2})\)", m.group(0))
        lbl = lbl_m.group(1) if lbl_m else ""
        is_roman_sub = (
            lbl in ("ii", "iii", "iv", "vi", "vii", "viii", "ix", "xi", "xii")
            or (lbl == "i" and prev_lbl != "h")
            or (lbl == "v" and prev_lbl == "iv")
        )
        if is_roman_sub:
            continue
        lettered_matches.append(m)
        prev_lbl = lbl
    matches = lettered_matches if lettered_matches else list(DEF_ITEM_START_RE.finditer(def_body))
    if not matches:
        return def_body, False

    def _term_excluded(raw_term: str) -> bool:
        if not exclude_terms:
            return False
        term = _norm_defined_term(raw_term)
        if term in exclude_terms:
            return True
        if term.endswith("s") and len(term) >= 4 and term[:-1] in exclude_terms:
            return True
        if (term + "s") in exclude_terms:
            return True
        return False

    def _term_appears(raw_term: str) -> bool:
        term = _norm_defined_term(raw_term)
        if len(term) < 3:
            return True
        if term in reference_text_low:
            return True
        if term.endswith("s") and len(term) >= 4 and term[:-1] in reference_text_low:
            return True
        return False

    if len(matches) == 1:
        raw_term = next((g for g in matches[0].groups() if g), "")
        if raw_term and (_term_excluded(raw_term) or not _term_appears(raw_term)):
            return "", True
        return def_body, False

    kept: list[str] = []
    prev_kept = False
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(def_body)
        raw_term = next((g for g in m.groups() if g), "")
        is_exclusion_followup = (not lettered_matches) and prev_kept and bool(raw_term) and bool(DEF_EXCLUSION_LABEL_RE.search(raw_term))
        if not raw_term or is_exclusion_followup or (not _term_excluded(raw_term) and _term_appears(raw_term)):
            kept.append(def_body[start:end].strip())
            prev_kept = True
        else:
            prev_kept = False

    if not kept:
        return "", True
    if len(kept) == len(matches):
        return def_body, False

    first_line = def_body.splitlines()[0].strip()
    header = first_line + "\n\n" if first_line.startswith("#") else ""
    return header + "\n\n".join(kept), True


def slice_issue_packet(
    conn: sqlite3.Connection,
    issue_sections: dict[str, list[str]],
    bundles: dict[str, dict[str, Any]],
    max_chars: int = 25000,
    *,
    include_other_siblings: bool = True,
    include_commentary: bool = True,
) -> dict[str, Any]:
    """Deterministically slice primary subsections + subsection-scoped commentary +
    applicable definitions + applicable prerequisite scope.

    Every applicable component is required and deduplicated by authority_id.
    Empty required bodies or any budget overflow record the authority in `omitted`
    and set `over_budget = True` so Stage 2 blocks (never silently omitted).
    """
    parts: list[str] = []
    used_ids: list[str] = []
    seen_ids: set[str] = set()
    evidence_records: list[dict[str, Any]] = []
    omitted: list[str] = []
    truncated = False
    total = 0

    def _try_append(
        aid: str,
        source_type: str,
        heading: str,
        doc_path: str,
        s_line: int,
        e_line: int,
        body: str,
        *,
        parent_authority_id: str | None = None,
        attached_via: str | None = None,
    ) -> bool:
        nonlocal total
        if aid in seen_ids:
            return True
        if not body or not body.strip():
            if aid not in omitted:
                omitted.append(aid)
            return False
        block = f"### {aid} | {heading}\n{body}"
        cost = len(block) + 2
        if total + cost > max_chars:
            if aid not in omitted:
                omitted.append(aid)
            return False
        seen_ids.add(aid)
        parts.append(block)
        used_ids.append(aid)
        rec: dict[str, Any] = {
            "authority_id": aid,
            "source_type": source_type,
            "document_path": doc_path,
            "start_line": s_line,
            "end_line": e_line,
            "chars": len(body),
            "content_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "excerpt": body[:300],
        }
        if parent_authority_id:
            rec["parent_authority_id"] = parent_authority_id
        if attached_via:
            rec["attached_via"] = attached_via
        evidence_records.append(rec)
        total += cost
        return True

    for aid, letters in issue_sections.items():
        bundle = bundles.get(aid)
        if not bundle:
            if aid not in omitted:
                omitted.append(aid)
            continue
        primary = bundle["primary"]
        if letters:
            for letter in letters:
                sub_id = f"{aid}({letter})"
                row = conn.execute(
                    """
                    SELECT source_type, heading, document_path, start_line, end_line, body
                    FROM authorities WHERE authority_id = ?
                    """,
                    (sub_id,),
                ).fetchone()
                if row:
                    _try_append(sub_id, row[0], row[1], row[2], row[3], row[4], row[5])
                else:
                    if sub_id not in omitted:
                        omitted.append(sub_id)


        else:
            _try_append(
                aid,
                str(primary["source_type"]),
                str(primary["heading"]),
                str(primary["document_path"]),
                int(primary["start_line"]),
                int(primary["end_line"]),
                str(primary["body"]),
            )

        # Auto-attach linked official interpretations (subsection-scoped with distinct evidence ID).
        # Part-level appendices (no section number before `#`, e.g., preemption tables) are best-effort
        # when unscoped and oversized so they never block unrelated subsection slices.
        for interp in (bundle.get("interpretations") or [] if include_commentary else []):
            raw_interp_body = str(interp["body"])
            body, was_scoped = _slice_commentary_for_subsections(
                raw_interp_body, str(primary["section"]), letters
            )
            base_interp_id = str(interp["authority_id"])
            is_part_level_appendix = "#" in base_interp_id and "." not in base_interp_id.split("#", 1)[0]
            scoped_id = (
                f"{base_interp_id}:{','.join(sorted(l.lower() for l in letters))}"
                if was_scoped and letters
                else base_interp_id
            )
            if is_part_level_appendix and not was_scoped and raw_interp_body.strip():
                cand_block = f"### {scoped_id} | {interp['heading']}\n{body}"
                if total + len(cand_block) + 2 > max_chars:
                    continue
            if not _try_append(
                scoped_id,
                "official_interpretation",
                str(interp["heading"]),
                str(interp["document_path"]),
                int(interp["start_line"]),
                int(interp["end_line"]),
                body,
                parent_authority_id=base_interp_id if was_scoped else None,
            ):
                truncated = True

        # Auto-attach applicable prerequisite scopes (REQUIRED — omission or empty body blocks)
        for pscope in bundle.get("prerequisite_scopes") or []:
            _try_append(
                str(pscope["authority_id"]),
                "regulation",
                str(pscope["heading"]),
                str(pscope["document_path"]),
                int(pscope["start_line"]),
                int(pscope["end_line"]),
                str(pscope["body"]),
            )

        # Auto-attach applicable local definitions (REQUIRED — empty body blocks).
        # Prioritize specialized same-subpart definitions first and demote/exclude
        # colliding general part-wide definitions of the exact same term while
        # preserving non-colliding general definitions (avoiding blanket suppression).
        sliced_primary_low = "\n".join(parts).lower()
        primary_doc = str(primary.get("document_path") or "")
        raw_local_defs = list(bundle.get("local_definitions") or [])
        same_doc_defs = [d for d in raw_local_defs if str(d.get("document_path") or "") == primary_doc]
        part_general_defs = [d for d in raw_local_defs if str(d.get("document_path") or "") != primary_doc]

        general_terms_all: set[str] = set()
        for gd in part_general_defs:
            general_terms_all.update(_extract_defined_terms(str(gd.get("body") or "")))

        specialized_terms: set[str] = set()
        for def_row in same_doc_defs:
            raw_def_body = str(def_row["body"])
            if not raw_def_body.strip():
                _try_append(
                    str(def_row["authority_id"]),
                    "regulation",
                    str(def_row["heading"]),
                    str(def_row["document_path"]),
                    int(def_row["start_line"]),
                    int(def_row["end_line"]),
                    raw_def_body,
                )
                continue
            def_body, was_narrowed = _narrow_definitions_body(raw_def_body, sliced_primary_low)
            if was_narrowed and not def_body.strip():
                continue
            def_terms = _extract_defined_terms(def_body)
            specialized_terms.update(def_terms)
            if part_general_defs and (def_terms & general_terms_all):
                def_body = (
                    "[Specialized subpart definition — governs over general part-wide definitions for this term.]\n"
                    + def_body
                )
            def_id = str(def_row["authority_id"])
            scoped_def_id = f"{def_id}:narrowed" if was_narrowed else def_id
            _try_append(
                scoped_def_id,
                "regulation",
                str(def_row["heading"]),
                str(def_row["document_path"]),
                int(def_row["start_line"]),
                int(def_row["end_line"]),
                def_body,
                parent_authority_id=def_id if was_narrowed else None,
            )

        for def_row in part_general_defs:
            raw_def_body = str(def_row["body"])
            if not raw_def_body.strip():
                _try_append(
                    str(def_row["authority_id"]),
                    "regulation",
                    str(def_row["heading"]),
                    str(def_row["document_path"]),
                    int(def_row["start_line"]),
                    int(def_row["end_line"]),
                    raw_def_body,
                )
                continue
            def_body, was_narrowed = _narrow_definitions_body(
                raw_def_body, sliced_primary_low, exclude_terms=specialized_terms or None
            )
            if was_narrowed and not def_body.strip():
                continue
            def_id = str(def_row["authority_id"])
            scoped_def_id = f"{def_id}:narrowed" if was_narrowed else def_id
            _try_append(
                scoped_def_id,
                "regulation",
                str(def_row["heading"]),
                str(def_row["document_path"]),
                int(def_row["start_line"]),
                int(def_row["end_line"]),
                def_body,
                parent_authority_id=def_id if was_narrowed else None,
            )

        # After all required components are secured, best-effort attach within-section
        # prerequisite/definition subsections, governing siblings, and explicitly
        # cross-referenced operative subsections (1-hop, cycle-safe, explicit provenance,
        # never displacing required primary/commentary/definitions).
        if letters:
            req_letters_set = {l.lower() for l in letters}
            req_primary_text = "\n".join(
                p for p in parts if any(p.startswith(f"### {aid}({rl}) ") for rl in req_letters_set)
            )
            ref_letters: list[str] = []
            for rm in re.finditer(r"\bparagraphs?\s+\(([a-z]{1,2})\)", req_primary_text, re.IGNORECASE):
                rl = rm.group(1).lower()
                if rl not in req_letters_set and rl not in ref_letters:
                    ref_letters.append(rl)
            ref_letters_set = set(ref_letters)

            siblings = conn.execute(
                """
                SELECT authority_id, paragraph_path, source_type, heading, document_path, start_line, end_line, body
                FROM authorities
                WHERE parent_id = ?
                ORDER BY start_line
                """,
                (aid,),
            ).fetchall()
            prereq_sibs = []
            gov_sibs = []
            xref_sibs = []
            other_sibs = []
            for sib in siblings:
                sib_id, sib_path, s_type, s_head, s_doc, s_sl, s_el, s_body = sib
                sib_ltr = str(sib_path or "").strip("()").lower()
                if not sib_ltr or sib_ltr in req_letters_set or sib_id in seen_ids:
                    continue
                body_str = str(s_body or "")
                if not body_str.strip():
                    continue
                first_line = body_str.splitlines()[0].strip()
                if PREREQ_SUBSEC_HEADING_RE.search(first_line):
                    prereq_sibs.append((sib, None))
                elif any(
                    re.search(rf"\bparagraphs?\s+\({re.escape(rl)}\)", body_str[:300], re.IGNORECASE)
                    for rl in req_letters_set
                ):
                    gov_sibs.append((sib, "governing_sibling"))
                elif sib_ltr in ref_letters_set:
                    xref_sibs.append((sib, "same_section_xref"))
                else:
                    other_sibs.append((sib, None))
            sib_pool = prereq_sibs + gov_sibs + xref_sibs + (other_sibs if include_other_siblings else [])
            for (sib_id, _sib_path, s_type, s_head, s_doc, s_sl, s_el, s_body), via in sib_pool:
                body_str = str(s_body or "")
                cand_block = f"### {sib_id} | {s_head}\n{body_str}"
                if total + len(cand_block) + 2 <= max_chars:
                    _try_append(sib_id, s_type, s_head, s_doc, s_sl, s_el, body_str, attached_via=via)

            # Best-effort attach commentary for sibling subsections explicitly cross-referenced
            # (e.g., `paragraph (g)`) by the requested subsection(s), when within slice budget.
            if ref_letters and include_commentary:
                for interp in bundle.get("interpretations") or []:
                    base_interp_id = str(interp["authority_id"])
                    for rl in ref_letters:
                        ref_body, was_scoped = _slice_commentary_for_subsections(
                            str(interp["body"]), str(primary["section"]), [rl]
                        )
                        if not was_scoped:
                            continue
                        ref_id = f"{base_interp_id}:ref:{rl}"
                        cand_block = f"### {ref_id} | {interp['heading']}\n{ref_body}"
                        if ref_id not in seen_ids and total + len(cand_block) + 2 <= max_chars:
                            _try_append(
                                ref_id,
                                "official_interpretation",
                                str(interp["heading"]),
                                str(interp["document_path"]),
                                int(interp["start_line"]),
                                int(interp["end_line"]),
                                ref_body,
                                parent_authority_id=base_interp_id,
                                attached_via="same_section_xref_commentary",
                            )

        # Best-effort 1-hop same-part cross-section operative subsection attachment
        # (e.g., `§ 1026.9(g)` explicitly routed to from `§ 1026.55(b)`), cycle-safe via seen_ids.
        p_title = str(primary.get("title") or "")
        p_part = str(primary.get("part") or "")
        p_sec = str(primary.get("section") or "")
        if p_title and p_part:
            src_text = "\n".join(
                p for p in parts if p.startswith(f"### {aid} ") or p.startswith(f"### {aid}(")
            )
            xref_targets: list[str] = []
            for xm in re.finditer(
                rf"§+\s*({re.escape(p_part)}\.\d+[A-Za-z0-9-]*)\s*\(([a-z]{{1,2}})\)",
                src_text,
                re.IGNORECASE,
            ):
                x_sec, x_ltr = xm.group(1), xm.group(2).lower()
                if x_sec.lower() == p_sec.lower():
                    continue
                cand_sub_id = f"{p_title}cfr:{x_sec}({x_ltr})"
                if cand_sub_id not in seen_ids and cand_sub_id not in xref_targets:
                    xref_targets.append(cand_sub_id)
            xref_cap = min(max_chars, 50000)
            xref_added_chars = 0
            for x_sub_id in xref_targets[:4]:
                xrow = conn.execute(
                    """
                    SELECT source_type, heading, document_path, start_line, end_line, body
                    FROM authorities WHERE authority_id = ?
                    """,
                    (x_sub_id,),
                ).fetchone()
                if not xrow or not str(xrow[5] or "").strip():
                    continue
                x_block = f"### {x_sub_id} | {xrow[1]}\n{xrow[5]}"
                if len(x_block) > 8000 or xref_added_chars + len(x_block) > 12000:
                    continue
                if total + len(x_block) + 2 <= xref_cap:
                    if _try_append(
                        x_sub_id, xrow[0], xrow[1], xrow[2], xrow[3], xrow[4], xrow[5],
                        attached_via="same_part_xref",
                    ):
                        xref_added_chars += len(x_block)

    text = "\n\n".join(parts)
    over_budget = len(text) > max_chars or truncated or bool(omitted)
    return {
        "text": text,
        "chars": len(text),
        "authority_ids": used_ids,
        "evidence_records": evidence_records,
        "truncated": truncated,
        "omitted": omitted,
        "over_budget": over_budget,
    }


def build_verifier_slice(
    memo: str,
    candidate: dict[str, Any],
    bundles: dict[str, dict[str, Any]],
    max_chars: int = 20000,
    *,
    issue_provenance: list[dict[str, Any]] | None = None,
    issue_slices_by_id: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build bounded isolated verifier slice for Stage 5.

    Fail-closed rules:
      - ALL referenced ¶N must be valid (never silently ignores out-of-range ¶N).
      - Citations are extracted ONLY from the flagged memo paragraphs (never from
        the spotter's ungrounded `problem` text).
      - Title-aware matching: rejects ambiguous untitled citations across multiple titles.
      - Never silently omits oversized linked commentary; falls back to the exact
        pre-budgeted `issue_provenance` slice when provided, otherwise returns
        `indeterminate` if primary + linked commentary exceeds `max_chars`.
    """
    paras = candidate.get("paragraphs") or []
    if not paras:
        return {
            "status": "indeterminate",
            "reason": "candidate missing explicit ¶N paragraph references",
        }

    raw_lines = memo.splitlines()
    non_empty_map: list[tuple[int, str]] = [
        (lineno, l) for lineno, l in enumerate(raw_lines, start=1) if l.strip()
    ]
    out_of_range = [p for p in paras if p < 1 or p > len(non_empty_map)]
    if out_of_range:
        return {
            "status": "indeterminate",
            "reason": f"flagged paragraph indices {out_of_range} out of range (1..{len(non_empty_map)})",
        }

    unique_paras = sorted(set(paras))
    flagged_excerpts = [f"¶{p}: {non_empty_map[p - 1][1]}" for p in unique_paras]
    flagged_line_nums = [non_empty_map[p - 1][0] for p in unique_paras]
    memo_excerpt = "\n".join(flagged_excerpts)

    def _split_slice_blocks(stext: str) -> list[tuple[str, str]]:
        """Split a rendered slice into (header_line, full_block) pairs."""
        blocks: list[tuple[str, str]] = []
        cur_header = ""
        cur_lines: list[str] = []
        for ln in stext.splitlines():
            if ln.startswith("### "):
                if cur_lines:
                    blocks.append((cur_header, "\n".join(cur_lines).strip()))
                cur_header = ln.strip()
                cur_lines = [ln]
            else:
                cur_lines.append(ln)
        if cur_lines:
            blocks.append((cur_header, "\n".join(cur_lines).strip()))
        return [(h, b) for h, b in blocks if b]

    def _provenance_fallback(reason: str) -> dict[str, Any]:
        if not issue_provenance or not issue_slices_by_id:
            return {"status": "indeterminate", "reason": reason}
        dedup_blocks: list[tuple[str, str]] = []
        seen_headers: set[str] = set()
        matched_aids: list[str] = []
        seen_iids: set[str] = set()
        for ln in flagged_line_nums:
            for prov in issue_provenance:
                if int(prov["start_line"]) <= ln <= int(prov["end_line"]):
                    iid = str(prov["issue_id"])
                    if iid in seen_iids:
                        continue
                    stext = issue_slices_by_id.get(iid, "")
                    if not stext:
                        continue
                    seen_iids.add(iid)
                    for hdr, blk in _split_slice_blocks(stext):
                        key = hdr or blk[:120]
                        if key not in seen_headers:
                            seen_headers.add(key)
                            dedup_blocks.append((hdr, blk))
                    for a in prov.get("authority_ids") or []:
                        if a not in matched_aids:
                            matched_aids.append(a)
        if not dedup_blocks:
            return {"status": "indeterminate", "reason": reason}

        combined = "\n\n".join(blk for _, blk in dedup_blocks)
        if len(memo_excerpt) + len(combined) <= max_chars:
            return {
                "status": "ready",
                "memo_excerpt": memo_excerpt,
                "rule_excerpt": combined,
                "authority_ids": matched_aids,
                "chars": len(memo_excerpt) + len(combined),
            }

        # Commentary-preserving split: keep controlling primary blocks + non-overlapping
        # commentary chunks across sub-slices so neither primary text nor commentary is dropped.
        primary_blocks = [
            blk for hdr, blk in dedup_blocks
            if "#supp-i" not in hdr.lower() and "#appendix-e" not in hdr.lower() and "#appendix-f" not in hdr.lower()
        ]
        comm_blocks = [
            blk for hdr, blk in dedup_blocks
            if "#supp-i" in hdr.lower() or "#appendix-e" in hdr.lower() or "#appendix-f" in hdr.lower()
        ]
        primary_prefix = "\n\n".join(primary_blocks)
        base_cost = len(memo_excerpt) + (len(primary_prefix) + 2 if primary_prefix else 0)
        if not comm_blocks or base_cost >= max_chars:
            # Split all deduplicated blocks sequentially if primary alone fills the budget
            all_blocks = [blk for _, blk in dedup_blocks]
            if any(len(memo_excerpt) + len(blk) > max_chars for blk in all_blocks):
                return {
                    "status": "indeterminate",
                    "reason": f"provenance verifier slice block exceeds {max_chars:,}-char budget",
                }
            sub_slices: list[dict[str, Any]] = []
            cur_blks: list[str] = []
            cur_len = len(memo_excerpt)
            for blk in all_blocks:
                add = len(blk) + (2 if cur_blks else 0)
                if cur_blks and cur_len + add > max_chars:
                    rex = "\n\n".join(cur_blks)
                    sub_slices.append({
                        "memo_excerpt": memo_excerpt,
                        "rule_excerpt": rex,
                        "authority_ids": list(matched_aids),
                        "chars": len(memo_excerpt) + len(rex),
                    })
                    cur_blks = [blk]
                    cur_len = len(memo_excerpt) + len(blk)
                else:
                    cur_blks.append(blk)
                    cur_len += add
            if cur_blks:
                rex = "\n\n".join(cur_blks)
                sub_slices.append({
                    "memo_excerpt": memo_excerpt,
                    "rule_excerpt": rex,
                    "authority_ids": list(matched_aids),
                    "chars": len(memo_excerpt) + len(rex),
                })
        else:
            # Each sub-slice carries primary_prefix + a subset of commentary blocks within max_chars
            if any(base_cost + len(cb) > max_chars for cb in comm_blocks):
                return {
                    "status": "indeterminate",
                    "reason": f"provenance verifier commentary block exceeds {max_chars:,}-char budget",
                }
            sub_slices = []
            cur_comms: list[str] = []
            cur_len = base_cost
            for cb in comm_blocks:
                add = len(cb) + (2 if cur_comms else 0)
                if cur_comms and cur_len + add > max_chars:
                    rex = (primary_prefix + "\n\n" + "\n\n".join(cur_comms)) if primary_prefix else "\n\n".join(cur_comms)
                    sub_slices.append({
                        "memo_excerpt": memo_excerpt,
                        "rule_excerpt": rex,
                        "authority_ids": list(matched_aids),
                        "chars": len(memo_excerpt) + len(rex),
                    })
                    cur_comms = [cb]
                    cur_len = base_cost + len(cb)
                else:
                    cur_comms.append(cb)
                    cur_len += add
            if cur_comms:
                rex = (primary_prefix + "\n\n" + "\n\n".join(cur_comms)) if primary_prefix else "\n\n".join(cur_comms)
                sub_slices.append({
                    "memo_excerpt": memo_excerpt,
                    "rule_excerpt": rex,
                    "authority_ids": list(matched_aids),
                    "chars": len(memo_excerpt) + len(rex),
                })

        if len(sub_slices) == 1:
            return {"status": "ready", **sub_slices[0]}
        return {
            "status": "split",
            "memo_excerpt": memo_excerpt,
            "slices": sub_slices,
            "authority_ids": matched_aids,
            "chars": max(s["chars"] for s in sub_slices),
        }

    # Extract citations ONLY from flagged memo excerpts (NOT candidate["problem"])
    cited_refs: list[tuple[str | None, str, str]] = []  # (title_or_None, kind, section)
    for m in TITLED_SEC_REF_RE.finditer(memo_excerpt):
        if m.group("cfr_sec"):
            ref = (m.group("cfr_title"), "regulation", m.group("cfr_sec").replace("–", "-"))
        elif m.group("usc_sec"):
            ref = (m.group("usc_title"), "statute", m.group("usc_sec").replace("–", "-"))
        else:
            ref = (None, "regulation", m.group("bare_sec").replace("–", "-"))
        if ref not in cited_refs:
            cited_refs.append(ref)

    if not cited_refs:
        return _provenance_fallback("no explicit section citation found in flagged memo paragraphs")

    matched_bundles: list[tuple[str, dict[str, Any]]] = []
    seen_aids: set[str] = set()
    for ref_title, ref_kind, ref_sec in cited_refs:
        hits = [
            (aid, b)
            for aid, b in bundles.items()
            if str(b["primary"]["section"]).lower() == ref_sec.lower()
            and str(b["primary"].get("source_type", "regulation")) == ref_kind
            and (ref_title is None or str(b["primary"].get("title", "")) == ref_title)
        ]
        if ref_title is None and len({b["primary"]["title"] for _, b in hits}) > 1:
            return {
                "status": "indeterminate",
                "reason": f"ambiguous untitled citation § {ref_sec} matches multiple titles",
            }
        for aid, b in hits:
            if aid not in seen_aids:
                seen_aids.add(aid)
                matched_bundles.append((aid, b))

    if not matched_bundles:
        return _provenance_fallback(f"cited sections {cited_refs} not present in loaded bundles")

    rule_parts: list[str] = []
    matched_ids: list[str] = []
    total_chars = len(memo_excerpt)
    for aid, bundle in matched_bundles:
        block = f"### {aid} | {bundle['primary']['heading']}\n{bundle['primary']['body']}"
        if total_chars + len(block) > max_chars:
            return _provenance_fallback(f"verifier slice primary text exceeds {max_chars:,}-char budget")
        rule_parts.append(block)
        matched_ids.append(aid)
        total_chars += len(block)
        for interp in bundle.get("interpretations") or []:
            iblock = f"### {interp['authority_id']} | {interp['heading']}\n{interp['body']}"
            if total_chars + len(iblock) > max_chars:
                return _provenance_fallback(
                    f"verifier slice commentary {interp['authority_id']} exceeds {max_chars:,}-char budget"
                )
            rule_parts.append(iblock)
            total_chars += len(iblock)

    return {
        "status": "ready",
        "memo_excerpt": memo_excerpt,
        "rule_excerpt": "\n\n".join(rule_parts),
        "authority_ids": matched_ids,
        "chars": total_chars,
    }


LOCAL_DISCLAIMER_RE = re.compile(
    r"(?:not\s+(?:in|provided\s+in|included\s+in)\s+the\s+supplied\s+excerpt"
    r"|contains?\s+no\s+§"
    r"|does\s+not\s+(?:include|contain)\s+§"
    r"|not\s+answered\s+here"
    r"|cannot\s+be\s+(?:determined|answered)\s+from\s+(?:this|the\s+supplied)\s+excerpt)",
    re.IGNORECASE,
)
SEC_SUBSEC_CITE_RE = re.compile(
    r"§+\s*(\d+\.\d+(?:\([a-z0-9]+\))+)",
    re.IGNORECASE,
)
CONTRAST_SIGNAL_RE = re.compile(
    r"\b(?:no\s+disclosure|not\s+required|fewer\s+than|only\s+one|at\s+least|must|may\s+not|prohibited|required\s+to|exempt|does\s+not\s+apply)\b",
    re.IGNORECASE,
)


def reconcile_scope_disclaimers_with_coverage_map(
    issue_drafts: list[dict[str, Any]],
    *,
    unreviewed_sections: list[str] | None = None,
    unresolved_dependencies: list[dict[str, Any]] | None = None,
    authority_status_warnings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Maintain a memo-wide coverage map and remove ONLY redundant local excerpt
    disclaimers whose cited authority is supplied AND substantively answered
    elsewhere in the memo (and is not unavailable, unreviewed, or vacated/stayed).

    Preserves warnings whenever an authority is unavailable, partially supplied,
    or vacated/stayed.
    """
    unreviewed_low = " ".join(str(x).lower() for x in (unreviewed_sections or []))
    unresolved_low = " ".join(
        str(u.get("reference") or "").lower() for u in (unresolved_dependencies or [])
    )
    vacated_secs: set[str] = set()
    for w in authority_status_warnings or []:
        if str(w.get("status") or "").lower() in ("vacated", "stayed"):
            aid = str(w.get("authority_id") or "").lower()
            if ":" in aid:
                vacated_secs.add(aid.split(":", 1)[1].split("(", 1)[0])

    # Build memo-wide section coverage map: section -> set of issue_ids where supplied & answered
    supplied_in_issues: dict[str, set[str]] = {}
    answered_in_issues: dict[str, set[str]] = {}
    for item in issue_drafts:
        iid = str(item["issue_id"])
        for aid in item.get("authority_ids") or []:
            low = str(aid).lower()
            if ":" in low:
                sec = low.split(":", 1)[1].split("(", 1)[0].split("#", 1)[0]
                if sec:
                    supplied_in_issues.setdefault(sec, set()).add(iid)
        # Substantive lines (not local disclaimers) mentioning a section count as answered
        for ln in str(item.get("draft") or "").splitlines():
            if not ln.strip() or LOCAL_DISCLAIMER_RE.search(ln):
                continue
            for m in TITLED_SEC_REF_RE.finditer(ln):
                sec = (m.group("cfr_sec") or m.group("usc_sec") or m.group("bare_sec") or "").lower()
                if sec and iid in supplied_in_issues.get(sec, set()):
                    answered_in_issues.setdefault(sec, set()).add(iid)

    coverage_map: dict[str, str] = {}
    all_secs = set(supplied_in_issues) | vacated_secs
    for sec in sorted(all_secs):
        if sec in vacated_secs:
            coverage_map[sec] = "vacated_or_stayed"
        elif sec in unreviewed_low or sec in unresolved_low:
            coverage_map[sec] = "partially_supplied"
        elif answered_in_issues.get(sec):
            coverage_map[sec] = "supplied_and_answered"
        else:
            coverage_map[sec] = "supplied_unanswered"

    removed_disclaimers: list[dict[str, Any]] = []
    preserved_disclaimers: list[dict[str, Any]] = []
    for item in issue_drafts:
        iid = str(item["issue_id"])
        lines = str(item.get("draft") or "").splitlines()
        new_lines: list[str] = []
        changed = False
        for lineno, ln in enumerate(lines, start=1):
            if not LOCAL_DISCLAIMER_RE.search(ln):
                new_lines.append(ln)
                continue
            cited_secs: list[str] = []
            for m in TITLED_SEC_REF_RE.finditer(ln):
                sec = (m.group("cfr_sec") or m.group("usc_sec") or m.group("bare_sec") or "").lower()
                if sec and sec not in cited_secs:
                    cited_secs.append(sec)
            if not cited_secs:
                preserved_disclaimers.append({"issue_id": iid, "line": lineno, "reason": "no_explicit_section"})
                new_lines.append(ln)
                continue
            # Remove ONLY when NO cited section is unavailable/vacated/partial AND
            # at least one cited section is supplied_and_answered in ANOTHER issue.
            # (A local scope note may mention both its own section and the other issue's section.)
            no_risky_sec = all(
                coverage_map.get(sec) in ("supplied_and_answered", "supplied_unanswered")
                for sec in cited_secs
            )
            any_answered_elsewhere = any(
                coverage_map.get(sec) == "supplied_and_answered"
                and bool(answered_in_issues.get(sec, set()) - {iid})
                for sec in cited_secs
            )
            if no_risky_sec and any_answered_elsewhere:
                # Strip ONLY the redundant disclaimer sentence(s); preserve substantive instructions on the same line.
                lead_ws = ln[: len(ln) - len(ln.lstrip())] 
                body = ln.lstrip()
                sentences = re.split(r"(?<=[.!?])\s+", body)
                kept_sents = [s for s in sentences if s.strip() and not LOCAL_DISCLAIMER_RE.search(s)]
                changed = True
                if kept_sents:
                    new_lines.append(lead_ws + " ".join(kept_sents))
                    removed_disclaimers.append({
                        "issue_id": iid,
                        "line": lineno,
                        "sections": cited_secs,
                        "partial_sentence_strip": True,
                        "text": ln.strip()[:200],
                    })
                else:
                    removed_disclaimers.append({
                        "issue_id": iid,
                        "line": lineno,
                        "sections": cited_secs,
                        "partial_sentence_strip": False,
                        "text": ln.strip()[:200],
                    })
            else:
                preserved_disclaimers.append({
                    "issue_id": iid,
                    "line": lineno,
                    "sections": cited_secs,
                    "states": {sec: coverage_map.get(sec, "unavailable") for sec in cited_secs},
                })
                new_lines.append(ln)
        if changed:
            item["draft"] = "\n".join(new_lines).strip()

    return {
        "coverage_map": coverage_map,
        "removed_disclaimers": removed_disclaimers,
        "preserved_disclaimers": preserved_disclaimers,
    }


def group_same_subsection_paragraphs(
    memo: str,
    issue_provenance: list[dict[str, Any]],
    *,
    max_candidates: int = 5,
) -> list[dict[str, Any]]:
    """Group non-empty memo paragraphs from distinct sub-issues citing the exact
    same CFR subsection (e.g. `1005.18(b)(2)(ix)`) when they express contrasting
    or threshold/modality rules, nominating candidate pairs for Stage 5 verification.
    """
    raw_lines = memo.splitlines()
    non_empty: list[tuple[int, int, int, str]] = []  # (para_idx, raw_lineno, indent, text)
    pidx = 0
    for lineno, ln in enumerate(raw_lines, start=1):
        if ln.strip():
            pidx += 1
            indent = len(ln) - len(ln.lstrip(" \t"))
            non_empty.append((pidx, lineno, indent, ln.strip()))

    def _issue_for_line(lineno: int) -> str:
        for prov in issue_provenance:
            if int(prov["start_line"]) <= lineno <= int(prov["end_line"]):
                return str(prov["issue_id"])
        return ""

    issue_base_sec: dict[str, str] = {}
    for prov in issue_provenance:
        iid = str(prov.get("issue_id") or "")
        for aid in prov.get("authority_ids") or []:
            low = str(aid).lower()
            if ":" in low and "#" not in low:
                sec = low.split(":", 1)[1].split("(", 1)[0]
                if re.match(r"^\d+\.\d+[a-z0-9-]*$", sec):
                    issue_base_sec.setdefault(iid, sec)
                    break

    child_pin_re = re.compile(
        r"^(?:[-*•]\s+)?(?:\*\*)?\(([A-Za-z0-9]{1,4})\)(?:\*\*)?(?=\s|[:.)]|$)"
    )
    bare_subsec_re = re.compile(
        r"(?<![A-Za-z0-9§.])(\([a-z]{1,2}\)\(\d+\)(?:\([a-z0-9]+\))*)",
        re.IGNORECASE,
    )
    by_subsec: dict[str, list[tuple[int, str, str]]] = {}  # subsec -> [(para_idx, issue_id, text)]
    parent_stack: list[tuple[int, str]] = []  # (indent, subsec) within current issue
    last_subsec = ""
    prev_iid = ""
    for p_idx, lineno, indent, text in non_empty:
        iid = _issue_for_line(lineno)
        if iid != prev_iid:
            parent_stack = []
            last_subsec = ""
            prev_iid = iid
        if text.startswith("#"):
            parent_stack = []
            last_subsec = ""
            h_subs = [m.group(1).lower() for m in SEC_SUBSEC_CITE_RE.finditer(text) if m.group(1).count("(") >= 2]
            if h_subs:
                parent_stack.append((-1, h_subs[0]))
                last_subsec = h_subs[0]
            continue
        seen_in_para: set[str] = set()
        explicit_subs: list[str] = []
        for m in SEC_SUBSEC_CITE_RE.finditer(text):
            sub = m.group(1).lower()
            if sub.count("(") < 1 or sub in seen_in_para:
                continue
            seen_in_para.add(sub)
            explicit_subs.append(sub)
            by_subsec.setdefault(sub, []).append((p_idx, iid, text))
        base_sec = issue_base_sec.get(iid, "")
        if base_sec:
            for bm in bare_subsec_re.finditer(text):
                sub = f"{base_sec}{bm.group(1).lower()}"
                if sub in seen_in_para:
                    continue
                seen_in_para.add(sub)
                explicit_subs.append(sub)
                by_subsec.setdefault(sub, []).append((p_idx, iid, text))
        if explicit_subs:
            last_subsec = explicit_subs[0]
        cm = child_pin_re.match(text)
        inherited = ""
        if cm:
            tok = cm.group(1).lower()
            if last_subsec and last_subsec.endswith(f"({tok})"):
                inherited = last_subsec
            elif parent_stack:
                ancestors = [sub for ind, sub in parent_stack if ind < indent]
                if ancestors:
                    inherited = f"{ancestors[-1]}({tok})"
        if inherited:
            while parent_stack and parent_stack[-1][0] >= indent:
                parent_stack.pop()
            parent_stack.append((indent, inherited))
            if not explicit_subs:
                last_subsec = inherited
            if inherited not in seen_in_para:
                seen_in_para.add(inherited)
                by_subsec.setdefault(inherited, []).append((p_idx, iid, text))
        elif explicit_subs:
            while parent_stack and parent_stack[-1][0] >= indent:
                parent_stack.pop()
            parent_stack.append((indent, explicit_subs[0]))

    summary_para_re = re.compile(r"\b(?:bottom\s+line|conclusion|in\s+short|summary|overall)\b", re.IGNORECASE)
    exception_para_re = re.compile(
        r"\b(?:no\s+disclosure|not\s+required|fewer\s+than|may\s+not|does\s+not\s+apply|do\s+not\s+apply|except|only\s+if|unless|excluding|held\s+by\s+the)\b",
        re.IGNORECASE,
    )
    # Rank subsections with cross-issue occurrences and contrasting/conditional language
    scored: list[tuple[int, str, list[int]]] = []
    for sub, entries in by_subsec.items():
        distinct_issues = {iid for _, iid, _ in entries if iid}
        if len(distinct_issues) < 2:
            continue
        # Pick up to 1 highest-signal paragraph per distinct issue (prefer summary/exception paragraphs)
        chosen: list[tuple[int, str]] = []
        seen_iids: set[str] = set()
        ordered_entries = sorted(
            entries,
            key=lambda e: (
                0 if summary_para_re.search(e[2]) else (1 if exception_para_re.search(e[2]) else 2),
                e[0],
            ),
        )
        for p_idx, iid, text in ordered_entries:
            if iid in seen_iids:
                continue
            if CONTRAST_SIGNAL_RE.search(text) or summary_para_re.search(text):
                chosen.append((p_idx, text))
                seen_iids.add(iid)
        if len(chosen) < 2:
            continue
        has_summary = any(summary_para_re.search(t) for _, t in chosen)
        has_neg = any(exception_para_re.search(t) for _, t in chosen)
        has_pos = any(
            re.search(r"\b(?:must|disclose\s+that|required\s+to|only\s+one|may\s+reject)\b", t, re.I)
            for _, t in chosen
        )
        # Depth-1 subsections (e.g. 1026.9(h), 1005.18(d)) are nominated only when pairing a
        # Bottom-Line/Summary paragraph against a governing exception/limitation paragraph.
        if sub.count("(") < 2 and not (has_summary and has_neg):
            continue
        summary_count = sum(1 for _, t in chosen if summary_para_re.search(t))
        score = (
            (sub.count("(") * 10)
            + (50 if (has_summary and has_neg) else 0)
            + (35 if summary_count >= 2 else 0)
            + (20 if (has_neg and has_pos) else 0)
            + len(chosen)
        )
        chosen_sorted = sorted(chosen[:4], key=lambda x: x[0])
        scored.append((score, sub, [p for p, _ in chosen_sorted]))

    scored.sort(key=lambda x: (-x[0], x[1]))
    nominated: list[dict[str, Any]] = []
    seen_para_sets: set[tuple[int, ...]] = set()
    family_counts: dict[str, int] = {}
    for _score, sub, paras in scored:
        key = tuple(sorted(paras))
        if key in seen_para_sets:
            continue
        fam_m = re.match(r"^(\d+\.\d+\([^)]+\))", sub)
        fam = fam_m.group(1) if fam_m else sub
        if family_counts.get(fam, 0) >= 1:
            continue
        family_counts[fam] = family_counts.get(fam, 0) + 1
        seen_para_sets.add(key)
        nominated.append({
            "paragraphs": sorted(paras),
            "paragraphs_raw": ", ".join(f"¶{p}" for p in sorted(paras)),
            "subsection": sub,
            "problem": (
                f"Multiple sections state rules for § {sub} across paragraphs "
                f"{', '.join(f'¶{p}' for p in sorted(paras))}; verify whether they give "
                "conflicting operative instructions (e.g., threshold, count, or mandatory vs. no-disclosure branch)."
            ),
            "nominated_by": "same_subsection_grouper",
        })
        if len(nominated) >= max_candidates:
            break
    return nominated


def group_summary_override_paragraphs(
    memo: str,
    issue_provenance: list[dict[str, Any]],
    *,
    max_candidates: int = 2,
) -> list[dict[str, Any]]:
    """Pair `Bottom line:` / `Summary:` / `Conclusion:` paragraphs in one sub-issue
    against specialized-override or modified-form/notice paragraphs in a different
    sub-issue even when their cited CFR subsection numbers differ.
    """
    raw_lines = memo.splitlines()
    non_empty: list[tuple[int, int, str]] = []  # (para_idx, raw_lineno, text)
    pidx = 0
    for lineno, ln in enumerate(raw_lines, start=1):
        if ln.strip():
            pidx += 1
            non_empty.append((pidx, lineno, ln.strip()))

    def _issue_for_line(lineno: int) -> str:
        for prov in issue_provenance:
            if int(prov["start_line"]) <= lineno <= int(prov["end_line"]):
                return str(prov["issue_id"])
        return ""

    summary_re = re.compile(
        r"\b(?:bottom\s+line|conclusion|in\s+short|summary|overall|answer\s+to\s+the\b|the\s+only\s+(?:fee|error|disclosure)\w*\s+(?:disclosure|rule|notice)(?:\s+\w+)?\s+in\s+the\s+excerpt)\b",
        re.IGNORECASE,
    )
    form_ref_re = re.compile(
        r"\b(?:model\s+(?:form|clause)\s+[a-z0-9-]+(?:\([a-z0-9]+\))?|appendix\s+[a-z](?:-\d+(?:\([a-z0-9]+\))?)?)\b",
        re.IGNORECASE,
    )
    override_signal_re = re.compile(
        r"\b(?:instead\s+of|in\s+lieu\s+of|in\s+place\s+of|modified\s+(?:model|form|notice|version|language|error)|"
        r"alternative\s+(?:to|method|form|disclosure|notice)|displaces?|supersedes?|governs?\s+over|"
        r"rather\s+than|only\s+if|must\s+also|account\s+held\s+by|first\s+in\s+a\s+series)\b",
        re.IGNORECASE,
    )
    domain_anchor_re = re.compile(
        r"\b(?:model|form|appendix|error|notice|receipt|delay|history|periodic|statement|"
        r"fee|cancel\w*|prepaid|telephone|preauthorized|scheduled|alternative)\b",
        re.IGNORECASE,
    )

    summary_paras: list[tuple[int, str, str, set[str], set[str]]] = []
    override_paras: list[tuple[int, str, str, set[str], set[str]]] = []

    for p_idx, lineno, text in non_empty:
        if text.startswith("#"):
            continue
        iid = _issue_for_line(lineno)
        if not iid:
            continue
        anchors = {m.group(0).lower()[:6] for m in domain_anchor_re.finditer(text)}
        if not anchors:
            continue
        forms = {re.sub(r"\s+", " ", m.group(0).lower()) for m in form_ref_re.finditer(text)}
        if summary_re.search(text):
            summary_paras.append((p_idx, iid, text, anchors, forms))
        if override_signal_re.search(text) or forms:
            override_paras.append((p_idx, iid, text, anchors, forms))

    scored: list[tuple[int, int, int, str]] = []
    seen_pairs: set[tuple[int, int]] = set()
    for sp_idx, s_iid, s_txt, s_anchors, s_forms in summary_paras:
        for op_idx, o_iid, o_txt, o_anchors, o_forms in override_paras:
            if s_iid == o_iid or sp_idx == op_idx:
                continue
            pair = (min(sp_idx, op_idx), max(sp_idx, op_idx))
            if pair in seen_pairs:
                continue
            shared = s_anchors & o_anchors
            if len(shared) < 2 and not (s_forms and o_forms and s_forms != o_forms):
                continue
            has_form_conflict = bool(s_forms and o_forms and not (s_forms & o_forms))
            has_override = bool(override_signal_re.search(o_txt))
            if not (has_form_conflict or (has_override and len(shared) >= 2)):
                continue
            score = (80 if has_form_conflict else 0) + (25 if has_override else 0) + len(shared) * 10
            seen_pairs.add(pair)
            reason_tag = "model-form/appendix override" if has_form_conflict else "summary-vs-override condition"
            scored.append((score, pair[0], pair[1], reason_tag))

    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    nominated: list[dict[str, Any]] = []
    used_summary: set[int] = set()
    for _score, p1, p2, reason_tag in scored:
        if p1 in used_summary and p2 in used_summary:
            continue
        used_summary.add(p1)
        used_summary.add(p2)
        nominated.append({
            "paragraphs": [p1, p2],
            "paragraphs_raw": f"¶{p1}, ¶{p2}",
            "subsection": reason_tag,
            "problem": (
                f"Paragraphs ¶{p1} and ¶{p2} from different sections may conflict on a {reason_tag} "
                "(for example, a general model form, notice, or default rule in a summary vs. a specialized "
                "override, modified notice, or mandatory condition in another section)."
            ),
            "nominated_by": "summary_override_grouper",
        })
        if len(nominated) >= max_candidates:
            break
    return nominated
