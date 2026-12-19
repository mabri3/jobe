#!/usr/bin/env python3
"""Deterministic Objective Gate linter for local reg-product-studio outputs.

Checks a generated Markdown analysis/memo against local primary texts in `corpus/`:
1. Verifies every C.F.R. / U.S.C. citation exists in `corpus/` (including
   subsection-level pin-cite validation inside primary eCFR sections, so a
   fabricated subsection like `§ 1005.10(e)(999)` deterministically FAILS)
   unless explicitly tagged `[UNVERIFIED — COUNSEL CHECK]` (or `[UNVERIFIED`).
2. Flags banned placeholder tokens (TODO, TBD, [INSERT...], FIXME).
3. Verifies required Launch Readiness sections when `--mode readiness` is passed.
4. Appends a compact audit entry to `corpus/.lint_trace.jsonl` (unless `--no-trace`).

Exit code 0 = PASS, 1 = FAIL.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import re
import sys
from pathlib import Path

CITATION_PATTERNS = [
    re.compile(
        r"(?:\b\d+\s+C\.?F\.?R\.?\s*(?:Part\s+\d+|§+\s*\d+\.\d+[a-z]?(?:\([a-zA-Z0-9]+\))*)"
        r"|§+\s*\d+\.\d+[a-z]?(?:\([a-zA-Z0-9]+\))*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b\d+\s+U\.?S\.?C\.?\s*§+\s*\d+[a-z0-9\-]*(?:\([a-zA-Z0-9]+\))*",
        re.IGNORECASE,
    ),
]

SECTION_HEADING_RE = re.compile(r"^#{2,5}\s+§+\s*(\d+\.\d+[a-z]?)\b", re.MULTILINE)
NEXT_MAJOR_HEADING_RE = re.compile(
    r"^#{1,5}\s+(?:§+\s*\d+\.\d+|Subpart\b|Appendix\b|Supplement\b)", re.MULTILINE
)
CFR_SEC_AND_SUBS_RE = re.compile(r"§+\s*(\d+\.\d+[a-z]?)((?:\([a-zA-Z0-9]+\))*)")
SUBSECTION_TOKEN_RE = re.compile(r"\(([a-zA-Z0-9]+)\)")
PLACEHOLDER_RE = re.compile(
    r"(\[TBD\]|\[INSERT[^\]]*\]|\bTODO\b|\bFIXME\b|\bXXX\b|<INSERT[^>]*>)",
    re.IGNORECASE,
)
REQUIRED_READINESS_HEADINGS = [
    "Ship Blockers",
    "Partner-Bank",
    "Engineering",
    "Open Counsel Decisions",
]
ROMAN_AMBIGUOUS = {"i", "v", "x"}


def load_corpus_data(corpus_dir: Path) -> tuple[str, list[str], dict[str, str]]:
    """Load full corpus text and an index of primary eCFR section blocks."""
    if not corpus_dir.exists():
        return "", [], {}
    chunks: list[str] = []
    files: list[str] = []
    section_index: dict[str, str] = {}

    for path in sorted(corpus_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".md", ".txt", ".json", ".xml", ".html"}:
            continue
        if path.name.lower() == "readme.md":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        chunks.append(text)
        files.append(str(path.relative_to(corpus_dir)))

        if path.suffix.lower() == ".md" and ("primary" in path.parts or "#### §" in text):
            matches = list(SECTION_HEADING_RE.finditer(text))
            for i, m in enumerate(matches):
                sec_num = m.group(1)
                start = m.start()
                end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
                next_major = NEXT_MAJOR_HEADING_RE.search(text, m.end(), end)
                if next_major:
                    end = next_major.start()
                block = text[start:end]
                section_index[sec_num] = (
                    section_index[sec_num] + "\n" + block if sec_num in section_index else block
                )

    return "\n".join(chunks), files, section_index


def slice_top_letter_paragraph(section_text: str, letter: str) -> str | None:
    """Return the text of top-level paragraph `(a)`..`(z)` inside a CFR section."""
    start_pat = re.compile(r"^\(" + re.escape(letter) + r"\)(?:\s|\()", re.MULTILINE)
    matches = list(start_pat.finditer(section_text))
    if not matches:
        return None
    m = matches[0]
    if letter in ROMAN_AMBIGUOUS and len(matches) > 1:
        prev_letter = chr(ord(letter) - 1)
        prev_m = re.search(r"^\(" + re.escape(prev_letter) + r"\)(?:\s|\()", section_text, re.MULTILINE)
        if prev_m:
            after_prev = [cand for cand in matches if cand.start() > prev_m.start()]
            if after_prev:
                m = after_prev[0]
    start, end = m.start(), len(section_text)
    for nxt in re.finditer(r"^\(([a-z])\)(?:\s|\()", section_text[m.end():], re.MULTILINE):
        ch = nxt.group(1)
        if ch in ROMAN_AMBIGUOUS:
            continue
        if ord(ch) > ord(letter):
            end = m.end() + nxt.start()
            break
    return section_text[start:end]


def verify_subsection_chain(
    sec_num: str, tokens: list[str], section_text: str
) -> tuple[bool, str | None]:
    """Verify each subsection marker in `tokens` exists sequentially in `section_text`."""
    if not tokens:
        return True, None
    search_text, remaining = section_text, tokens
    if len(tokens[0]) == 1 and "a" <= tokens[0] <= "z":
        scoped = slice_top_letter_paragraph(section_text, tokens[0])
        if scoped is None:
            return False, f"subsection ({tokens[0]}) not found in § {sec_num}"
        search_text, remaining = scoped, tokens[1:]

    cursor = 0
    for tok in remaining:
        pat = re.compile(
            r"(?:^|[\s—–\-*_()])\(\*?" + re.escape(tok) + r"\*?\)(?=$|[\s.,;:—–\-*_()])",
            re.MULTILINE,
        )
        m = pat.search(search_text, cursor)
        if not m:
            return False, f"subsection ({tok}) not found in § {sec_num}"
        cursor = m.end()
    return True, None


def verify_citation(
    citation: str, corpus_text: str, section_index: dict[str, str]
) -> tuple[bool, str | None]:
    """Verify a citation against primary CFR section blocks or general corpus text."""
    if not corpus_text:
        return False, "corpus is empty"
    sec_match = CFR_SEC_AND_SUBS_RE.search(citation)
    if sec_match:
        sec_num = sec_match.group(1)
        tokens = SUBSECTION_TOKEN_RE.findall(sec_match.group(2) or "")
        if sec_num in section_index:
            return (True, None) if not tokens else verify_subsection_chain(sec_num, tokens, section_index[sec_num])
        if citation.lower() in corpus_text.lower():
            return True, None
        if not tokens and sec_num in corpus_text:
            return True, None
        return False, f"section § {sec_num} not found in primary corpus"

    part_match = re.search(r"Part\s+(\d+)", citation, re.IGNORECASE)
    if part_match:
        if f"part {part_match.group(1)}" in corpus_text.lower():
            return True, None
        return False, f"Part {part_match.group(1)} not found in corpus"

    if citation.lower() in corpus_text.lower():
        return True, None
    usc_sec = re.search(r"§+\s*(\d+[a-z0-9\-]*)", citation, re.IGNORECASE)
    if usc_sec and usc_sec.group(1) in corpus_text:
        return True, None
    return False, "citation not found in corpus"


def append_lint_trace(corpus_dir: Path, report: dict) -> None:
    try:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "target": report["target"],
            "status": report["status"],
            "verified_count": report["verified_citations_count"],
            "unverified": [u["citation"] for u in report["unverified_citations"]],
            "placeholders": len(report["placeholders"]),
        }
        with (corpus_dir / ".lint_trace.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def lint_text(text: str, target_label: str, corpus_dir: Path, mode: str) -> dict:
    lines = text.splitlines()
    corpus_text, corpus_files, section_index = load_corpus_data(corpus_dir)
    unverified_citations: list[dict] = []
    verified_citations: list[str] = []
    placeholders: list[dict] = []

    for idx, line in enumerate(lines, start=1):
        for ph in PLACEHOLDER_RE.finditer(line):
            placeholders.append({"line": idx, "token": ph.group(0)})
        tagged_unverified = "[unverified" in line.lower()
        for pat in CITATION_PATTERNS:
            for m in pat.finditer(line):
                cite = m.group(0).strip()
                ok, reason = verify_citation(cite, corpus_text, section_index)
                if ok:
                    if cite not in verified_citations:
                        verified_citations.append(cite)
                elif not tagged_unverified:
                    entry = {"line": idx, "citation": cite}
                    if reason:
                        entry["reason"] = reason
                    unverified_citations.append(entry)

    missing_sections: list[str] = []
    if mode == "readiness":
        lower_text = text.lower()
        for heading in REQUIRED_READINESS_HEADINGS:
            if heading.lower() not in lower_text:
                missing_sections.append(heading)

    passed = not unverified_citations and not placeholders and not missing_sections
    return {
        "target": target_label,
        "mode": mode,
        "corpus_files_loaded": len(corpus_files),
        "indexed_cfr_sections": len(section_index),
        "verified_citations_count": len(verified_citations),
        "unverified_citations": unverified_citations,
        "placeholders": placeholders,
        "missing_sections": missing_sections,
        "status": "PASS" if passed else "FAIL",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic Objective Gate linter for legal/reg outputs.")
    parser.add_argument("target", nargs="?", type=Path, help="Markdown file to lint")
    parser.add_argument("--stdin", action="store_true", help="Read draft Markdown from stdin")
    parser.add_argument("--no-trace", action="store_true", help="Skip appending to corpus/.lint_trace.jsonl")
    parser.add_argument("--corpus", type=Path, default=Path("corpus"), help="Path to local corpus directory")
    parser.add_argument("--mode", choices=["general", "readiness"], default="general")
    args = parser.parse_args()

    if args.stdin:
        report = lint_text(sys.stdin.read(), "<stdin>", args.corpus, args.mode)
    else:
        if args.target is None or not args.target.exists():
            print(json.dumps({"status": "FAIL", "error": f"Target file not found: {args.target}"}, indent=2))
            return 1
        report = lint_text(args.target.read_text(encoding="utf-8"), str(args.target), args.corpus, args.mode)

    if not args.no_trace:
        append_lint_trace(args.corpus, report)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
