#!/usr/bin/env python3
"""Deterministic surgical patcher for Post-Draft Red-Team Critic audits.

Separates legal reasoning (LLM) from text editing, formatting preservation,
citation-preservation diffing, stale-term propagation checks, section-coverage
accounting, orphaned-unverified-cite detection, and objective lint verification.

Given `draft_text` and a list of surgical `patches`, `apply_memo_patches`:
1. Applies each patch by exact substring match (with a unique whitespace-
   normalized fallback), leaving all untouched tables, headings, lists, and
   citations byte-for-byte intact.
2. Flags `NOT_FOUND` or `AMBIGUOUS` patches deterministically without silently
   dropping or rewriting surrounding text.
3. Greps the entire patched memo for `stale_terms` supplied on any patch; if a
   stale claim survives elsewhere, marks that patch `PARTLY_FIXED` with exact
   line numbers and excerpts instead of `FIXED`.
4. Scans the entire patched memo for any `provision` cited on a patch (e.g.
   `328.102(b)(5)(iv)` or `330.5(b)(1)`) and returns every remaining occurrence
   so the reviewer can verify cross-section consistency.
5. Computes a normalized Citation Diff (`added`, `removed`, `preserved_count`)
   so bare vs. titled citations (`§ 303.243(b)` vs. `12 CFR § 303.243(b)`) do
   not register as false additions.
6. Computes a Section Coverage Table across BOTH Markdown (`#..####`) and
   plain/bold numbered section headings (`0. BOTTOM LINE`, `2.2 ...`, `**3. ...**`),
   labeling untouched sections `UNCHANGED (not patched)` so untouched sections
   are never mistaken for substantively audited sections.
7. Detects orphaned citations inside a closing `Unverified Authorities` block
   that never appear anywhere in the memo body above it.
8. Normalizes header status (`Status: Final`, `**Status**: Final`, or table
   cell `| Status | Final |` -> `Draft — Pending Counsel Verification`) when
   unverified/counsel-check tags exist, and strips stale `Lint: PASS` lines if
   lint fails.
9. Runs `legal_lint.lint_text()` on the patched memo when `corpus_dir` exists
   and `skip_lint` is False.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import legal_lint

# Match Markdown headings (#..####), bold numbered headings (**3. Title**),
# plain subsection headings (2.2 Title), or ALL-CAPS numbered headings (0. BOTTOM LINE).
_HEADING_RE = re.compile(
    r"^(?:"
    r"(#{1,4})\s+(.+?)\s*$"
    r"|\*\*(\d+(?:\.\d+)*\.?\s+[^*\n]{2,110})\*\*\s*$"
    r"|(\d+\.\d+(?:\.\d+)*\.?\s+[A-Z][^\n]{1,110})\s*$"
    r"|(\d+\.\s+[A-Z][A-Z0-9\s/&,—–()-]{2,100})\s*$"
    r")",
    re.MULTILINE,
)
_UNVERIFIED_TAG_RE = re.compile(
    r"\[(?:UNVERIFIED|COUNSEL\s+VERIFY|COUNSEL\s+CHECK)[^\]]*\]",
    re.IGNORECASE,
)
_UNVERIFIED_BLOCK_RE = re.compile(
    r"(?im)^(?:#{1,4}\s+|\*{0,2}\d*\.?\s*)unverified\s+authorities[^\n]*$"
)
_STATUS_FINAL_INLINE_RE = re.compile(
    r"(?im)^(\*{0,2}Status\*{0,2}\s*:?\*{0,2}\s*\*{0,2})\bFinal\b(\*{0,2}[^\n]*)$"
)
_STATUS_FINAL_TABLE_RE = re.compile(
    r"(?im)^(\|\s*\*{0,2}Status\*{0,2}\s*\|\s*\*{0,2})\bFinal\b(\*{0,2}\s*\|.*)$"
)
_STATUS_FINAL_HEADER_ANYWHERE_RE = re.compile(
    r"(?i)(\b\*{0,2}Status\*{0,2}\s*:\*{0,2}\s*\*{0,2})\bFinal\b(\*{0,2}(?:\s*[—–-]\s*analysis\s+stage\s+complete)?)"
)
_LINT_PASS_RE = re.compile(
    r"(?im)^(\*{0,2}Lint(?:\s+Status)?\*{0,2}\s*:?\*{0,2}\s*)\bPASS\b([^\n]*)$"
)


def _line_number_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _find_all_exact(text: str, needle: str) -> List[int]:
    if not needle:
        return []
    positions: List[int] = []
    start = 0
    while True:
        idx = text.find(needle, start)
        if idx < 0:
            break
        positions.append(idx)
        start = idx + max(1, len(needle))
    return positions


def _find_whitespace_normalized(text: str, needle: str) -> List[Tuple[int, int]]:
    """Match `needle` allowing flexible horizontal whitespace/newline runs."""
    tokens = [re.escape(tok) for tok in needle.split()]
    if not tokens:
        return []
    pat = re.compile(r"\s+".join(tokens))
    return [(m.start(), m.end()) for m in pat.finditer(text)]


def _extract_sections(text: str) -> List[Tuple[str, str]]:
    """Return ordered `(heading, body)` pairs for Markdown and numbered section headings."""
    matches = []
    for m in _HEADING_RE.finditer(text):
        line = m.group(0).strip()
        if line.startswith("|"):
            continue
        matches.append(m)
    if not matches:
        return [("(Document)", text)]
    sections: List[Tuple[str, str]] = []
    if matches[0].start() > 0:
        preamble = text[: matches[0].start()]
        if preamble.strip():
            sections.append(("(Header / Preamble)", preamble))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        if m.group(1):
            heading = f"{m.group(1)} {m.group(2).strip()}"
        else:
            raw = m.group(3) or m.group(4) or m.group(5) or m.group(0)
            heading = raw.strip().strip("*").strip()
        sections.append((heading, text[m.start() : end]))
    return sections


def _canonical_cite_signature(c: legal_lint.Citation) -> Tuple[str, str, Tuple[str, ...]]:
    """Title-agnostic normalized signature `(kind, section_lower, pins)` for diffing."""
    sec = f"part {c.section.lower()}" if c.is_part else c.section.lower()
    return (c.kind, sec, c.pins)


def _format_cite_display(c: legal_lint.Citation) -> str:
    pins = "".join(f"({p})" for p in c.pins)
    if c.is_part:
        return f"{c.title} CFR Part {c.section}".strip()
    prefix = f"{c.title} {c.kind} " if c.title else ""
    return f"{prefix}§ {c.section.lower()}{pins}"


def _extract_cite_map(text: str) -> Dict[str, str]:
    """Map canonical title-agnostic cite key -> preferred display string (titled preferred)."""
    mapping: Dict[str, str] = {}
    for c in legal_lint.find_citations(text):
        sig = _canonical_cite_signature(c)
        key = f"{sig[0]}|{sig[1]}|{''.join(f'({p})' for p in sig[2])}"
        disp = _format_cite_display(c)
        # Prefer titled display over bare display when both appear
        if key not in mapping or (c.title and not mapping[key][0].isdigit()):
            mapping[key] = disp
    for cm in legal_lint.COMMENT_CITE_RE.finditer(text):
        prefix_low = cm.group("prefix").lower()
        k = f"COMMENT|{prefix_low}-{cm.group('num')}"
        mapping[k] = f"comment {prefix_low}-{cm.group('num')}"
        pos = cm.end()
        while cont := legal_lint.COMMENT_CONT_RE.match(text, pos):
            ck = f"COMMENT|{prefix_low}-{cont.group('num')}"
            mapping[ck] = f"comment {prefix_low}-{cont.group('num')}"
            pos = cont.end()
    return mapping


def _find_orphaned_unverified_citations(text: str) -> List[str]:
    """Return citations present ONLY in a closing Unverified Authorities block (not in body)."""
    m = _UNVERIFIED_BLOCK_RE.search(text)
    if not m:
        return []
    body_text = text[: m.start()]
    block_text = text[m.start() :]
    body_cites = legal_lint.find_citations(body_text)
    block_cites = legal_lint.find_citations(block_text)
    orphans: List[str] = []
    for bc in block_cites:
        covered_in_body = False
        for body_c in body_cites:
            if (
                bc.covers(body_c)
                or body_c.covers(bc)
                or bc._replace(title="").covers(body_c._replace(title=""))
                or body_c._replace(title="").covers(bc._replace(title=""))
            ):
                covered_in_body = True
                break
        if not covered_in_body:
            disp = _format_cite_display(bc)
            if disp not in orphans:
                orphans.append(disp)
    return orphans


def _grep_lines(text: str, needle: str, max_hits: int = 12) -> List[Dict[str, Any]]:
    """Case-insensitive substring search returning line numbers and clipped excerpts."""
    if not needle or not needle.strip():
        return []
    pat = re.compile(re.escape(needle.strip()), re.IGNORECASE)
    hits: List[Dict[str, Any]] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        if pat.search(line):
            hits.append({"line": idx, "excerpt": line.strip()[:180]})
            if len(hits) >= max_hits:
                break
    return hits


def _normalize_headers(
    text: str, lint_passed: Optional[bool]
) -> Tuple[str, List[str]]:
    """Prevent stale 'Status: Final' or 'Lint: PASS' claims after patching."""
    updates: List[str] = []
    out = text
    has_unverified = bool(_UNVERIFIED_TAG_RE.search(out))

    if has_unverified:
        if _STATUS_FINAL_INLINE_RE.search(out):
            out = _STATUS_FINAL_INLINE_RE.sub(
                r"\1Draft — Pending Counsel Verification", out, count=1
            )
            updates.append(
                "Updated header Status from 'Final' to 'Draft — Pending Counsel Verification' because unverified/counsel-check tags remain."
            )
        elif _STATUS_FINAL_TABLE_RE.search(out):
            out = _STATUS_FINAL_TABLE_RE.sub(
                r"\1Draft — Pending Counsel Verification\2", out, count=1
            )
            updates.append(
                "Updated table Status cell from 'Final' to 'Draft — Pending Counsel Verification' because unverified/counsel-check tags remain."
            )
        elif _STATUS_FINAL_HEADER_ANYWHERE_RE.search(out[:1500]):
            head = _STATUS_FINAL_HEADER_ANYWHERE_RE.sub(
                r"\1Draft — Pending Counsel Verification", out[:1500], count=1
            )
            out = head + out[1500:]
            updates.append(
                "Updated inline header Status from 'Final' to 'Draft — Pending Counsel Verification' because unverified/counsel-check tags remain."
            )

    if lint_passed is False and _LINT_PASS_RE.search(out):
        out = _LINT_PASS_RE.sub(r"\1FAIL (pending fixes)", out, count=1)
        updates.append(
            "Updated header Lint status from 'PASS' to 'FAIL (pending fixes)' because post-patch lint failed."
        )

    return out, updates


def apply_memo_patches(
    draft_text: str,
    patches: List[Dict[str, Any]],
    corpus_dir: Optional[Path] = None,
    mode: str = "general",
    skip_lint: bool = False,
) -> Dict[str, Any]:
    """Apply surgical patches to `draft_text` and return patched text + deterministic audit."""
    if not isinstance(draft_text, str):
        raise ValueError("draft_text must be a string")
    if not isinstance(patches, list):
        raise ValueError("patches must be a list of patch objects")

    before_sections = _extract_sections(draft_text)
    before_cites = _extract_cite_map(draft_text)

    working = draft_text
    patch_results: List[Dict[str, Any]] = []

    for idx, raw in enumerate(patches, start=1):
        if not isinstance(raw, dict):
            patch_results.append({
                "id": f"P{idx}",
                "status": "INVALID",
                "error": "patch entry must be an object with 'find' and 'replace'",
            })
            continue

        pid = str(raw.get("id") or f"P{idx}")
        section = str(raw.get("section") or "")
        find_str = raw.get("find")
        replace_str = raw.get("replace")
        replace_all = bool(raw.get("replace_all", False))
        stale_terms = raw.get("stale_terms") or []
        if isinstance(stale_terms, str):
            stale_terms = [stale_terms]
        provision = str(raw.get("provision") or "").strip()

        if not isinstance(find_str, str) or not find_str:
            patch_results.append({
                "id": pid,
                "section": section,
                "status": "INVALID",
                "error": "'find' must be a non-empty string",
            })
            continue
        if not isinstance(replace_str, str):
            patch_results.append({
                "id": pid,
                "section": section,
                "status": "INVALID",
                "error": "'replace' must be a string",
            })
            continue

        exact_hits = _find_all_exact(working, find_str)
        match_mode = "exact"
        spans: List[Tuple[int, int]] = [(pos, pos + len(find_str)) for pos in exact_hits]

        if not spans:
            norm_spans = _find_whitespace_normalized(working, find_str)
            if norm_spans:
                spans = norm_spans
                match_mode = "whitespace_normalized"

        if not spans:
            patch_results.append({
                "id": pid,
                "section": section,
                "status": "NOT_FOUND",
                "error": "target 'find' text not found in current memo (check exact wording or earlier patch overlap)",
                "find_preview": find_str[:120],
            })
            continue

        if len(spans) > 1 and not replace_all:
            patch_results.append({
                "id": pid,
                "section": section,
                "status": "AMBIGUOUS",
                "match_count": len(spans),
                "lines": [_line_number_at(working, s) for s, _ in spans],
                "error": "target 'find' matched multiple locations; include more surrounding context or set replace_all=true",
            })
            continue

        target_spans = spans if replace_all else [spans[0]]
        applied_lines = [_line_number_at(working, s) for s, _ in target_spans]
        for start, end in reversed(target_spans):
            working = working[:start] + replace_str + working[end:]

        patch_results.append({
            "id": pid,
            "section": section,
            "status": "FIXED",
            "match_mode": match_mode,
            "replacements": len(target_spans),
            "lines": applied_lines,
            "reason": str(raw.get("reason") or ""),
            "_stale_terms": [str(t) for t in stale_terms if str(t).strip()],
            "_provision": provision,
        })

    # Post-patch propagation checks across the ENTIRE patched memo
    stale_term_warnings: List[Dict[str, Any]] = []
    provision_occurrences: Dict[str, List[Dict[str, Any]]] = {}

    for pr in patch_results:
        terms = pr.pop("_stale_terms", [])
        prov = pr.pop("_provision", "")
        if pr["status"] == "FIXED" and terms:
            surviving: List[Dict[str, Any]] = []
            for term in terms:
                hits = _grep_lines(working, term)
                if hits:
                    surviving.append({"term": term, "hits": hits})
            if surviving:
                pr["status"] = "PARTLY_FIXED"
                pr["surviving_stale_terms"] = surviving
                stale_term_warnings.append({
                    "patch_id": pr["id"],
                    "surviving": surviving,
                })
        if prov:
            provision_occurrences[prov] = _grep_lines(working, prov, max_hits=20)

    # Run deterministic lint before finalizing header status (unless skip_lint=True)
    lint_report: Optional[Dict[str, Any]] = None
    lint_passed: Optional[bool] = None
    run_lint = (not skip_lint) and corpus_dir is not None and Path(corpus_dir).exists()
    if run_lint:
        lint_report = legal_lint.lint_text(working, "patched_memo", Path(corpus_dir), mode)
        lint_passed = lint_report["status"] == "PASS"

    working, header_updates = _normalize_headers(working, lint_passed)
    if header_updates and run_lint:
        lint_report = legal_lint.lint_text(working, "patched_memo", Path(corpus_dir), mode)

    # Normalized Citation Diff (bare vs. titled citations match same canonical key)
    after_cites = _extract_cite_map(working)
    added_keys = sorted(set(after_cites) - set(before_cites))
    removed_keys = sorted(set(before_cites) - set(after_cites))
    citation_diff = {
        "added": [after_cites[k] for k in added_keys],
        "removed": [before_cites[k] for k in removed_keys],
        "preserved_count": len(set(before_cites) & set(after_cites)),
    }

    orphaned_unverified = _find_orphaned_unverified_citations(working)

    # Deterministic Section Coverage Table (Markdown + plain/bold numbered headings)
    after_sections = _extract_sections(working)
    before_map = {h: body for h, body in before_sections}
    section_coverage: List[Dict[str, Any]] = []
    for heading, body in after_sections:
        prev = before_map.get(heading)
        if prev is None:
            sec_status = "ADDED"
        elif prev == body:
            sec_status = "UNCHANGED (not patched)"
        else:
            sec_status = "CHANGED"
        section_coverage.append({"heading": heading, "status": sec_status})
    after_headings = {h for h, _ in after_sections}
    for heading, _ in before_sections:
        if heading not in after_headings:
            section_coverage.append({"heading": heading, "status": "REMOVED"})

    summary = {
        "total_patches": len(patches),
        "fixed": sum(1 for r in patch_results if r["status"] == "FIXED"),
        "partly_fixed": sum(1 for r in patch_results if r["status"] == "PARTLY_FIXED"),
        "not_found": sum(1 for r in patch_results if r["status"] == "NOT_FOUND"),
        "ambiguous": sum(1 for r in patch_results if r["status"] == "AMBIGUOUS"),
        "invalid": sum(1 for r in patch_results if r["status"] == "INVALID"),
    }

    result: Dict[str, Any] = {
        "summary": summary,
        "patch_results": patch_results,
        "stale_term_warnings": stale_term_warnings,
        "provision_occurrences": provision_occurrences,
        "citation_diff": citation_diff,
        "orphaned_unverified_citations": orphaned_unverified,
        "section_coverage": section_coverage,
        "header_updates": header_updates,
        "patched_text": working,
    }
    if lint_report is not None:
        result["lint"] = {
            "status": lint_report["status"],
            "verified_citations_count": lint_report["verified_citations_count"],
            "unverified_tagged_count": lint_report["unverified_tagged_count"],
            "unverified_citations": lint_report["unverified_citations"],
            "placeholders": lint_report["placeholders"],
            "pipeline_leakage": lint_report["pipeline_leakage"],
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic surgical patcher for legal memos.")
    parser.add_argument("--draft", type=Path, required=True, help="Input draft Markdown file")
    parser.add_argument("--patches", type=Path, required=True, help="JSON file containing patch list")
    parser.add_argument("--out", type=Path, help="Optional path to write patched Markdown")
    parser.add_argument("--corpus", type=Path, default=Path("corpus"), help="Path to local corpus directory")
    parser.add_argument("--mode", choices=["general", "readiness"], default="general")
    parser.add_argument("--skip-lint", action="store_true", help="Skip legal_lint (for substantive-only pass)")
    args = parser.parse_args()

    draft_text = args.draft.read_text(encoding="utf-8")
    patches = json.loads(args.patches.read_text(encoding="utf-8"))
    if isinstance(patches, dict) and "patches" in patches:
        patches = patches["patches"]

    res = apply_memo_patches(
        draft_text,
        patches,
        corpus_dir=args.corpus,
        mode=args.mode,
        skip_lint=args.skip_lint,
    )
    if args.out:
        args.out.write_text(res["patched_text"], encoding="utf-8")
        res = {k: v for k, v in res.items() if k != "patched_text"}
        res["written_to"] = str(args.out)

    print(json.dumps(res, indent=2))
    lint_ok = res.get("lint", {}).get("status", "PASS") == "PASS"
    clean = (
        res["summary"]["not_found"] == 0
        and res["summary"]["ambiguous"] == 0
        and res["summary"]["invalid"] == 0
        and lint_ok
    )
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
