#!/usr/bin/env python3
"""Deterministic Objective Gate linter for local reg-product-studio outputs.

Checks a generated Markdown analysis/memo against local primary texts in `corpus/`:
1. Verifies every C.F.R. / U.S.C. citation exists in `corpus/` under the same
   title and section (including subsection-level pin-cite validation inside
   primary sections, so a fabricated subsection like `§ 1005.10(e)(999)`
   deterministically FAILS) unless explicitly tagged
   `[UNVERIFIED — COUNSEL CHECK]` (or `[UNVERIFIED`). A bare number elsewhere in
   the corpus, such as a manual's page 1692, never verifies a citation.
2. Flags banned placeholder tokens (TODO, TBD, [INSERT...], FIXME).
3. Verifies required Launch Readiness sections when `--mode readiness` is passed.
4. Appends a compact audit entry to `corpus/.lint_trace.jsonl` (unless `--no-trace`).

Exit code 0 = PASS, 1 = FAIL.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

# A section number keeps its letters and suffix: § 888.10b-2 is not § 888.10b,
# and § 1681s-3 is not § 1681s.
CFR_NUM = r"\d+\.\d+(?:[a-z]{1,3}\d*)?(?:[-–]\d+[a-z]{0,2}(?!\.?\d)(?![a-z]))?"
USC_NUM = r"\d+[a-z]{0,3}(?:[-–]\d+[a-z]{0,2}(?![\da-z]))?(?![\da-z])"
PINS = r"(?:\(\*?[a-z0-9]+\*?\))*"
CITATION_RE = re.compile(
    r"(?:\b(?P<title>\d{1,2})\s+(?:C\.?\s?F\.?\s?R\.?\s*(?:(?:parts?|pts?\.?)\s*)?(?:§+\s*)?"
    rf"(?:(?P<cfr>{CFR_NUM})|(?P<part>\d+)(?!\.?\d))"
    rf"|U\.?\s?S\.?\s?C\.?(?:\s?A\.?)?\s*(?:§+\s*)?(?P<usc>{USC_NUM}))"
    rf"|§+\s*(?P<bare>{CFR_NUM}))(?P<pins>{PINS})",
    re.IGNORECASE,
)
CITATION_PATTERNS = [CITATION_RE]  # for callers that iterate over the patterns
LIST_SEPARATOR = r"(?:\s*(?:[,;&–-]|and\b|or\b|through\b|to\b|\([a-z0-9]{1,5}\)))+\s*(?:§+\s*)?"
LIST_ITEM_RE = {
    kind: re.compile(rf"{LIST_SEPARATOR}(?P<number>{number})(?P<pins>{PINS})", re.IGNORECASE)
    for kind, number in (("CFR", CFR_NUM), ("U.S.C.", USC_NUM))
}
SECTION_HEADINGS = {
    "CFR": re.compile(rf"^#{{2,5}}\s+§+\s*({CFR_NUM})(?!\w)", re.MULTILINE | re.IGNORECASE),
    "U.S.C.": re.compile(
        rf"^#{{1,5}}\s+(?:\d+\s+U\.?S\.?C\.?\s*)?§+\s*({USC_NUM})", re.MULTILINE | re.IGNORECASE
    ),
}
NEXT_MAJOR_HEADING_RE = re.compile(
    r"^#{1,5}\s+(?:§+\s*\d+\.\d+|Subpart\b|Appendix\b|Supplement\b)", re.MULTILINE
)
SUBSECTION_TOKEN_RE = re.compile(r"\((\*?[a-zA-Z0-9]+\*?)\)")
# Paragraph outline: (a)(1)(i)(A)(1)(i) in the C.F.R., (a)(1)(A)(i)(I)(aa) in the U.S. Code.
OUTLINE = {
    "CFR": ("a", "1", "i", "A", "*1*", "*i*"),
    "U.S.C.": ("a", "1", "A", "i", "I", "aa"),
}
ROMAN = {
    tens + ones: 10 * t + o
    for t, tens in enumerate(("", "x", "xx", "xxx", "xl", "l"))
    for o, ones in enumerate(("", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix"))
    if tens + ones
}
MARKER_RE = re.compile(r"[ \t]*\((\*?[A-Za-z0-9]{1,7}\*?)\)")
# "(c) *Business credit*—(1) *Definition.*" carries two markers on one line.
RUN_IN_HEADING_RE = re.compile(r"[ \t]*[“\"]?\*[^*\n]{1,300}\*[ \t.:—–]*(?=\()")
ET_SEQ_RE = re.compile(r"[\s,]*\*?et\.?\s+seq\b\.?", re.IGNORECASE)
PLACEHOLDER_RE = re.compile(
    r"(\[TBD\]|\[INSERT[^\]]*\]|\[(?:Current\s+)?Date\]|\bTODO\b|\bFIXME\b|\bXXX\b|<INSERT[^>]*>)",
    re.IGNORECASE,
)
PIPELINE_LEAKAGE_RE = re.compile(
    r"("
    r"\b(?:not\s+in|absent\s+from|missing\s+from|outside)\s+(?:this|the|our|local|primary)\s+corpus\b"
    r"|\bin\s+this\s+corpus\b"
    r"|\b(?:primary|local|retrieved)\s+corpus\b"
    r"|(?<!out-of-)\bcorpus\b"
    r"|\bthe\s+(?:loaded\s+text|prompt)\b"
    r"|\bthe\s+question\s+supplies\b"
    r"|\bnot\s+stated\s+in\s+the\s+(?:question|prompt)\b"
    r"|\bsearched[;:,]?\s*none\s+found\b"
    r"|\bno\s+(?:applicable\s+|parallel\s+|separate\s+|specific\s+)?(?:[a-z0-9-]+\s+){0,3}rules?\s+(?:was|were)\s+found\b"
    r"|\bnone\s+found\b"
    r"|\bnot\s+found\s+in\s+the\b"
    r"|\bnot\s+retrieved\b"
    r"|\bbranch\s+both\s+ways\b"
    r"|\bU\.?\s?S\.?\s?C\.?\s+hook\b"
    r"|\bcite\s+it\s+as\s+such\b"
    r"|\bdo\s+not\s+present\s+[^\n]{1,60}\bas\s+(?:currently\s+)?(?:enforceable|binding|in\s+effect)\b"
    r"|\blegal[- ]currency\s+status\s+checked\b"
    r"|\bcitation\s+verification\s+note\b"
    r"|\b(?:analysis|research|drafting|verification|lint)\s+stage\s+complete\b"
    r"|\bstage\s+[1-4]\s+(?:complete|output|gate|artifact)\b"
    r"|\b\d+\s+verified\s+citations?\b"
    r"|\b(?:legal_lint|lint_text|run_python|check_authority_status|get_primary_text|search_corpus|expand_one_hop|load_authority_bundle|apply_memo_patches)\b"
    r"|\b(?:linter|lint)\s+pass(?:ed)?\b"
    r")",
    re.IGNORECASE,
)
PART2_HEADING_RE = re.compile(r"^#{2,3}\s*Part\s*2\b", re.IGNORECASE)
NOT_STATED_RE = re.compile(r"\b(?:not\s+stated|not\s+retrieved)\b", re.IGNORECASE)
SEARCHED_NONE_RE = re.compile(r"\bsearched[;:,]?\s*none\s+found\b", re.IGNORECASE)
SEARCHED_PROOF_RE = re.compile(
    r"\bsearched[;:,]?\s*none\s+found\s*\([^)]*(?:\([a-z0-9]+\)|paragraphs?|entire\s+section)[^)]*\)",
    re.IGNORECASE,
)
EXTENSION_PREFIX_RE = re.compile(
    r"^(?:no\s+extension\s+in\s+rule|extension\s+applies|extension\s+does\s+not\s+apply|n/a)\b",
    re.IGNORECASE,
)
COMMENT_CITE_RE = re.compile(
    r"\bcomments?\s+(?:\d+\.)?(?P<prefix>\d+[a-z]?(?:\([a-z0-9]+\))+)-(?P<num>\d+)(?:\.[a-z0-9.]+)?\b",
    re.IGNORECASE,
)
COMMENT_CONT_RE = re.compile(
    r"(?:\s*/\s*-?|\s*(?:[,;&]|and\b|or\b)\s*-)(?P<num>\d+)(?:\.[a-z0-9.]+)?\b",
    re.IGNORECASE,
)
MALFORMED_COMMENT_CITE_RE = re.compile(
    r"\bcomments?\s+(?:\d+\.)?(?P<prefix>\d+[a-z]?(?:\([a-z0-9]+\))+)(?!-\d|\.[a-z0-9])",
    re.IGNORECASE,
)
REQUIRED_READINESS_HEADINGS = [
    "Ship Blockers",
    "Partner-Bank",
    "Engineering",
    "Open Counsel Decisions",
]
ROMAN_AMBIGUOUS = {"i", "v", "x"}


class Citation(NamedTuple):
    """One cited section or part. `title` is empty for a bare "§ 1005.6"."""

    kind: str  # "CFR" or "U.S.C."
    title: str
    section: str  # a CFR number without a dot is a whole part
    pins: tuple[str, ...]
    text: str
    start: int
    end: int
    et_seq: bool

    @property
    def is_part(self) -> bool:
        return self.kind == "CFR" and "." not in self.section

    @property
    def key(self) -> str:
        return f"{self.title} {self.kind} {self.section.lower()}"

    def covers(self, other: Citation) -> bool:
        """True if `other` is this provision or lies within it. With no title, any title fits."""
        if self.kind != other.kind or self.title not in ("", other.title):
            return False
        mine, theirs = self.section.lower(), other.section.lower()
        if self.is_part or (self.et_seq and self.kind == "CFR"):
            return theirs.split(".")[0] == mine.split(".")[0]
        if self.et_seq:
            return bool(re.match(rf"{mine}(?!\d)", theirs))
        return mine == theirs and other.pins[: len(self.pins)] == self.pins

    def __str__(self) -> str:
        if self.is_part:
            return f"{self.title} CFR Part {self.section}"
        source = f"{self.title} {self.kind} " if self.title else ""
        pins = "".join(f"({pin})" for pin in self.pins)
        return f"{source}§ {self.section}{pins}{' et seq.' if self.et_seq else ''}"


def _section_number(raw: str) -> str:
    """Normalize the dash and keep the start of a range: "1692-1692p", "1005.10-12".

    Letter-suffixed hyphenated rules (e.g., 17 CFR § 270.2a-7, § 270.3a-4, § 240.10b-5)
    are single rule identifiers, never numeric section ranges.
    """
    number = raw.replace("–", "-")
    m = re.fullmatch(r"((?:\d+\.)?(\d+))-(\d+)[a-z]*", number, re.IGNORECASE)
    return m[1] if m and int(m[3]) >= int(m[2]) else number


def pin_tokens(raw: str) -> tuple[str, ...]:
    return tuple(pin.strip("*") for pin in SUBSECTION_TOKEN_RE.findall(raw or ""))


def find_citations(text: str) -> list[Citation]:
    """Parse each C.F.R. and U.S.C. citation, including every section in "§§ 1681m, 1692c"."""
    found: list[Citation] = []
    pos = 0
    while m := CITATION_RE.search(text, pos):
        kind = "U.S.C." if m["usc"] else "CFR"
        title = m["title"] or ""
        first = m["usc"] or m["cfr"] or m["part"] or m["bare"]
        plural = "§§" in m[0]
        number, pins, start = first, m["pins"], m.start()
        while True:
            pos = m.end()
            section = _section_number(number)
            et_seq = ET_SEQ_RE.match(text, pos)
            end = et_seq.end() if et_seq else pos
            # "§§ 1692-1692p" means the whole act, as "§ 1692 et seq." does.
            whole_act = bool(et_seq) or (kind == "U.S.C." and section != number.replace("–", "-"))
            cite = Citation(kind, title, section, pin_tokens(pins), "", start, end, whole_act)
            listed = m.re is not CITATION_RE  # "1692c" alone would not say which title
            found.append(cite._replace(text=str(cite) if listed else m[0].strip()))
            item = LIST_ITEM_RE[kind].match(text, pos)
            if not item or cite.is_part:
                break
            # A following number is another section only if the list says so;
            # otherwise "§ 1681m, 60 days" would cite § 60.
            digits = [len(re.match(r"\d+", n)[0]) for n in (first, item["number"])]
            same_part = first.split(".")[0] == item["number"].split(".")[0]
            if not (plural and digits[0] == digits[1]) and not (kind == "CFR" and same_part):
                break
            m, number, pins, start = item, item["number"], item["pins"], item.start("number")
    return found


def _ordinal(style: str, token: str) -> int:
    """Place of `token` in one outline level, or 0 if it cannot belong to that level."""
    if style.startswith("*") != token.startswith("*"):
        return 0
    style, token = style.strip("*"), token.strip("*")
    if style == "1" or token.isdigit():
        return int(token) if style == "1" and token.isdigit() else 0
    if style.isupper() != token.isupper():
        return 0
    style, token = style.lower(), token.lower()
    if style == "i":
        return ROMAN.get(token, 0)
    if len(set(token)) != 1 or not token.isalpha():
        return 0
    letter = ord(token[0]) - ord("a") + 1
    if style == "aa":
        return letter if len(token) == 2 else 0
    return 26 * (len(token) - 1) + letter


def paragraph_paths(
    text: str, kind: str, from_start: bool = True
) -> list[tuple[int, int, tuple[str, ...]]]:
    """Return (start, end, full pin) for each paragraph marker, e.g. (120, 123, ("b", "1", "ii")).

    Each marker is read as the next item in the outline, which separates paragraph
    (i) after (h) from clause (i) under (h)(2). Text that starts mid-section has an
    unknown parent, shown as "?", so no pin can be confirmed until a new (a)-level
    paragraph begins.
    """
    levels = OUTLINE[kind]
    marks: list[tuple[int, int, str]] = []
    for line in re.finditer(r"^(?:#+[ \t]+)?(?=\()", text, re.MULTILINE):
        pos = line.end()
        while m := MARKER_RE.match(text, pos) or RUN_IN_HEADING_RE.match(text, pos):
            pos = m.end()
            if m.re is MARKER_RE:
                if not any(_ordinal(style, m[1]) for style in levels):
                    break  # "(TIN)" or another aside, not a paragraph marker
                marks.append((m.start(), pos, m[1]))

    def follows(depth: int, token: str, nxt: str) -> bool:
        sibling = _ordinal(levels[depth], nxt) == _ordinal(levels[depth], token) + 1
        return sibling or (depth + 1 < len(levels) and _ordinal(levels[depth + 1], nxt) == 1)

    path: tuple[str, ...] = () if from_start else ("?",)
    found = []
    for n, (start, end, token) in enumerate(marks):
        place = {d: _ordinal(style, token) for d, style in enumerate(levels) if _ordinal(style, token)}
        now = [_ordinal(levels[d], path[d]) if d < len(path) else 0 for d in range(len(levels))]
        expected = [d for d in place if d <= len(path) and place[d] == now[d] + 1]
        if len(expected) > 1:
            nxt = marks[n + 1][2] if n + 1 < len(marks) else ""
            likely = [d for d in reversed(expected) if nxt and follows(d, token, nxt)]
            depth = likely[0] if likely else expected[-1 if nxt else 0]
        elif expected:
            depth = expected[0]
        else:  # an unnumbered parent, or a gap where the source skips a number
            opened = [d for d in place if d > len(path) and place[d] == 1]
            skipped = [d for d in place if d < len(path) and place[d] > now[d] > 0]
            depth = opened[0] if opened else max(skipped or place)
        path = (path + ("",) * depth)[:depth] + (token,)
        found.append((start, end, tuple(pin.strip("*") for pin in path if pin)))
    return found


def source_title(path: Path) -> tuple[str, str]:
    """Read ("12", "CFR") or ("15", "U.S.C.") from a path like primary/12_cfr_1005_reg_e_efta/."""
    for name in reversed(path.parts):
        if m := re.match(r"(\d+)_(cfr|usc)_", name, re.IGNORECASE):
            return m[1], "CFR" if m[2].lower() == "cfr" else "U.S.C."
    return "", ""


def primary_sections(path: Path, text: str) -> list[tuple[str, str]]:
    """Split a primary source into ("12 CFR 1005.6", section text) pairs."""
    title, kind = source_title(path)
    if not title and (m := re.search(r"eCFR Title (\d+)", text[:400])):
        title, kind = m[1], "CFR"
    if not title or re.search("supplement|appendix", path.name, re.IGNORECASE):
        return []
    matches = list(SECTION_HEADINGS[kind].finditer(text))
    if kind == "U.S.C." and not matches:
        m = re.search(rf"_usc_({USC_NUM})$", path.stem, re.IGNORECASE)
        return [(f"{title} {kind} {m[1].lower()}", text)] if m else []
    sections = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        next_major = NEXT_MAJOR_HEADING_RE.search(text, m.end(), end)
        if next_major:
            end = next_major.start()
        number = m[1].lower().replace("–", "-")
        sections.append((f"{title} {kind} {number}", text[m.start() : end]))
    return sections


def index_official_comments(text: str) -> set[str]:
    """Extract valid Official Interpretation comment keys (e.g. '52(b)-5', '51(b)(1)(i)-1')."""
    keys: set[str] = set()
    current_sec = ""
    current_prefix = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = re.sub(r"^#+\s+", "", stripped).strip()
            sec_m = re.match(r"Section\s+\d+\.(\d+[a-z]?)\b", heading, re.IGNORECASE)
            if sec_m:
                current_sec = sec_m.group(1).lower()
                current_prefix = current_sec
                continue
            sub_full = re.match(r"(\d+[a-z]?(?:\([a-z0-9]+\))+)(?=\s|$)", heading, re.IGNORECASE)
            if sub_full:
                current_prefix = sub_full.group(1).lower()
                continue
            sub_rel = re.match(r"((?:\([a-z0-9]+\))+)(?:\s|$)", heading, re.IGNORECASE)
            if sub_rel and current_sec:
                current_prefix = f"{current_sec}{sub_rel.group(1).lower()}"
                continue
        else:
            # Handle Supplement I sub-headings like 'Paragraph 51(b)(1)(i).' or '*Paragraph (a)(2)(i).*'
            para_full = re.match(
                r"^\*?Paragraphs?\s+(\d+[a-z]?(?:\([a-z0-9]+\))+)(?=[\s.*]|$)",
                stripped,
                re.IGNORECASE,
            )
            if para_full:
                current_prefix = para_full.group(1).lower()
                continue
            para_rel = re.match(
                r"^\*?Paragraphs?\s+((?:\([a-z0-9]+\))+)(?=[\s.*]|$)",
                stripped,
                re.IGNORECASE,
            )
            if para_rel and current_sec:
                current_prefix = f"{current_sec}{para_rel.group(1).lower()}"
                continue
            # Handle italic sub-headings like '*(a) Misleading or inaccurate advertisements.*' (Part 1030 Supp. I)
            italic_rel = re.match(
                r"^\*((?:\([a-z0-9]+\))+)\s+[^*]+\*$",
                stripped,
                re.IGNORECASE,
            )
            if italic_rel and current_sec:
                current_prefix = f"{current_sec}{italic_rel.group(1).lower()}"
                continue
            if current_prefix:
                num_m = re.match(r"^(\d+)\.\s+", stripped)
                if num_m:
                    keys.add(f"{current_prefix}-{num_m.group(1)}")
    return keys


def load_corpus_data(corpus_dir: Path) -> tuple[str, list[str], dict[str, str], set[str]]:
    """Load full corpus text, primary section blocks, and Official Interpretation comment keys."""
    if not corpus_dir.exists():
        return "", [], {}, set()
    chunks: list[str] = []
    files: list[str] = []
    section_index: dict[str, str] = {}
    comment_index: set[str] = set()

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

        if path.suffix.lower() == ".md":
            if re.search("supplement", path.name, re.IGNORECASE):
                comment_index.update(index_official_comments(text))
            for key, block in primary_sections(path.relative_to(corpus_dir), text):
                section_index[key] = (
                    section_index[key] + "\n" + block if key in section_index else block
                )

    return "\n".join(chunks), files, section_index, comment_index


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


def _verify(cite: Citation, section_index: dict[str, str]) -> tuple[bool, str | None]:
    number = cite.section.lower()
    if cite.is_part:
        held = any(key.startswith(f"{cite.title} CFR {number}.") for key in section_index)
        if held:
            return True, None
        return False, f"{cite} not found in corpus"

    titles = sorted(key.split()[0] for key in section_index if key.endswith(f" {cite.kind} {number}"))
    if not cite.title and len(titles) > 1:
        return False, f"§ {cite.section} exists in {' and '.join(titles)} CFR; cite the title"
    title = cite.title or (titles[0] if titles else "")
    block = section_index.get(f"{title} {cite.kind} {number}")
    if block is not None:
        if not cite.pins:
            return True, None
        paths = [path for _, _, path in paragraph_paths(block, cite.kind)]
        if paths:
            for depth in range(1, len(cite.pins) + 1):
                if not any(path[:depth] == cite.pins[:depth] for path in paths):
                    label = f"§ {cite.section}" if cite.kind == "CFR" else f"{title} U.S.C. § {cite.section}"
                    return False, f"subsection ({cite.pins[depth - 1]}) not found in {label}"
            return True, None
        if cite.kind == "CFR":
            return verify_subsection_chain(cite.section, list(cite.pins), block)
        return False, f"subsection ({cite.pins[0]}) not found in {title} U.S.C. § {cite.section}"
    if titles:
        return False, f"§ {cite.section} is in {' and '.join(titles)} {cite.kind}, not {cite.title} {cite.kind}"
    if cite.kind == "CFR":
        return False, f"section § {cite.section} not found in primary corpus"
    return False, "citation not found in corpus"


def verify_citation(
    citation: str, corpus_text: str, section_index: dict[str, str]
) -> tuple[bool, str | None]:
    """Verify title, section and paragraph against indexed primary text."""
    if not corpus_text:
        return False, "corpus is empty"
    found = find_citations(citation)
    if not found:
        return False, "not a recognizable C.F.R. or U.S.C. citation"
    return _verify(found[0], section_index)


def append_lint_trace(corpus_dir: Path, report: dict) -> None:
    try:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "target": report["target"],
            "status": report["status"],
            "verified_count": report["verified_citations_count"],
            "unverified": [u["citation"] for u in report["unverified_citations"]],
            "placeholders": len(report["placeholders"]),
            "pipeline_leakage": len(report.get("pipeline_leakage", [])),
        }
        with (corpus_dir / ".lint_trace.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def untagged_citations(line: str, cites: list[Citation]) -> list[Citation]:
    """Walk backwards so a trailing tag can cover a citation list, but not another clause."""
    untagged, tagged, stop = [], False, len(line)
    for cite in sorted(cites, key=lambda c: c.start, reverse=True):
        after = line[cite.end : stop]
        in_list = re.fullmatch(r"[\s,;&]*(?:and|or)?[\s§]*", after)
        tagged = bool(re.match(r"[\s*.,:;)]*\[unverified\b", after, re.IGNORECASE)) or (tagged and bool(in_list))
        if not tagged:
            untagged.append(cite)
        stop = cite.start
    return untagged


def _covered_by_tagged(cite: Citation, tagged_cites: list[Citation]) -> bool:
    """True if any `[UNVERIFIED...]` tagged citation in the document covers `cite`."""
    for tagged in tagged_cites:
        if tagged.covers(cite):
            return True
        if not cite.title and tagged._replace(title="").covers(cite):
            return True
    return False


def suggest_comment_keys(
    raw_prefix: str,
    comment_index: set[str],
    *,
    explicit_num: str | None = None,
    max_results: int = 4,
) -> list[str]:
    """Return deterministic `comment <key>` suggestions from `comment_index`."""
    if not comment_index or not raw_prefix:
        return []
    m = re.match(r"^(?P<sec>\d+[a-z]?)(?P<pins>(?:\([a-z0-9]+\))+)$", raw_prefix.strip().lower())
    if not m:
        return []
    sec = m.group("sec")
    pins = re.findall(r"\(([a-z0-9]+)\)", m.group("pins"))
    suggestions: list[str] = []

    def _add(label: str) -> None:
        if label not in suggestions:
            suggestions.append(label)

    # Case 1: Malformed citation with no `-<num>` (e.g., `8(c)(2)(1)` -> `8(c)(2)-1`)
    if explicit_num is None and len(pins) >= 2:
        last = pins[-1]
        if last.isdigit():
            cand = f"{sec}{''.join(f'({p})' for p in pins[:-1])}-{last}"
            if cand in comment_index:
                _add(f"comment {cand}")
            else:
                base = f"{sec}{''.join(f'({p})' for p in pins[:-1])}("
                for key in sorted(comment_index):
                    if key.startswith(base) and key.endswith(f"-{last}"):
                        _add(f"comment {key}")
        elif len(pins) >= 3 and pins[-2].isdigit():
            cand = f"{sec}{''.join(f'({p})' for p in pins[:-2])}-{pins[-2]}"
            if cand in comment_index:
                _add(f"comment {cand}.{last}")

    # Case 2: Well-formed prefix with missing intermediate pin, e.g., `8(e)(1)-1` -> `8(e)(1)(i)-1`
    if explicit_num is not None:
        base_child = f"{raw_prefix.lower()}("
        for key in sorted(comment_index):
            if key.startswith(base_child) and key.endswith(f"-{explicit_num}"):
                _add(f"comment {key}")

    # Case 3: Fallback to closest matching keys under the same section/prefix
    if not suggestions:
        for depth in range(len(pins), 0, -1):
            pref = f"{sec}{''.join(f'({p})' for p in pins[:depth])}"
            matches = sorted(
                k for k in comment_index if k.startswith(f"{pref}-") or k.startswith(f"{pref}(")
            )
            if matches:
                for key in matches:
                    _add(f"comment {key}")
                    if len(suggestions) >= max_results:
                        break
                break

    return suggestions[:max_results]


def _parse_md_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in cells)


def validate_duty_table(lines: list[str]) -> list[dict]:
    """Validate Mandatory Duty Table cells: no 'not stated' in legal columns, strict Extension prefixes."""
    violations: list[dict] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if "|" in line and line.strip().startswith("|"):
            headers = _parse_md_row(line)
            h_low = [h.lower() for h in headers]
            has_duty = any("duty" in h for h in h_low)
            ext_idx = next((idx for idx, h in enumerate(h_low) if "extension" in h), None)
            if has_duty and ext_idx is not None:
                legal_cols: dict[int, str] = {}
                for idx, h in enumerate(h_low):
                    if any(k in h for k in ("deadline", "extension", "internal notice", "governance", "record retention")):
                        legal_cols[idx] = headers[idx]
                i += 1
                if i < len(lines) and _is_separator_row(_parse_md_row(lines[i])):
                    i += 1
                while i < len(lines) and lines[i].strip().startswith("|"):
                    row_num = i + 1
                    cells = _parse_md_row(lines[i])
                    if _is_separator_row(cells):
                        i += 1
                        continue
                    for col_idx, col_name in legal_cols.items():
                        if col_idx >= len(cells):
                            continue
                        val = cells[col_idx]
                        if NOT_STATED_RE.search(val):
                            violations.append({
                                "line": row_num,
                                "column": col_name,
                                "value": val[:120],
                                "reason": (
                                    "Do not write 'not stated' in a legal-requirement column; search the corpus first "
                                    "and write 'Searched, none found (<section and paragraphs checked>)' if no rule exists."
                                ),
                            })
                        elif SEARCHED_NONE_RE.search(val) and not SEARCHED_PROOF_RE.search(val):
                            violations.append({
                                "line": row_num,
                                "column": col_name,
                                "value": val[:120],
                                "reason": (
                                    "'Searched, none found' must name the specific paragraphs checked in parentheses "
                                    "(e.g., 'Searched, none found (31 CFR § 1010.306(a), § 1010.311 entire section)')."
                                ),
                            })
                    if ext_idx < len(cells):
                        ext_clean = re.sub(r'^[*_"`\s]+', "", cells[ext_idx]).strip()
                        if ext_clean and not EXTENSION_PREFIX_RE.match(ext_clean):
                            violations.append({
                                "line": row_num,
                                "column": headers[ext_idx],
                                "value": cells[ext_idx][:120],
                                "reason": (
                                    "Extension cell must begin with 'No extension in rule', "
                                    "'Extension applies — <deciding fact>', 'Extension does not apply — <deciding fact>', "
                                    "or 'N/A'."
                                ),
                            })
                    i += 1
                continue
            # Also enforce no paragraph ranges in Table 4 (Paragraph Sweep: | Section | Paragraph | Status |)
            has_section = any("section" in h for h in h_low)
            para_idx = next((idx for idx, h in enumerate(h_low) if "paragraph" in h), None)
            if has_section and para_idx is not None and not has_duty:
                i += 1
                if i < len(lines) and _is_separator_row(_parse_md_row(lines[i])):
                    i += 1
                while i < len(lines) and lines[i].strip().startswith("|"):
                    row_num = i + 1
                    cells = _parse_md_row(lines[i])
                    if _is_separator_row(cells):
                        i += 1
                        continue
                    if para_idx < len(cells):
                        pval = cells[para_idx]
                        if re.search(r"\([a-z0-9]+\)\s*(?:[-–—]|through|to)\s*\(?[a-z0-9]+\)?", pval, re.I):
                            violations.append({
                                "line": row_num,
                                "column": headers[para_idx],
                                "value": pval[:120],
                                "reason": (
                                    "Paragraph Sweep must have ONE ROW PER PARAGRAPH with NO ranges "
                                    "(do not combine paragraphs like '(c)–(f)')."
                                ),
                            })
                    i += 1
                continue
        i += 1
    return violations


_DOLLAR_RE = re.compile(r"\$(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{4,}(?:\.\d+)?)")
_NEG_TRIGGER_RE = re.compile(
    r"\b(?:not\s+triggered|no\s+(?:[a-z0-9-]+\s+){0,2}(?:filing|report|ctr|sar|notice|requirement)\s+(?:is\s+|was\s+)?required|does\s+not\s+apply|threshold\s+not\s+met)\b",
    re.IGNORECASE,
)
_TOTAL_CUE_RE = re.compile(r"\b(?:total(?:ing)?|aggregat(?:e|ed|ing)|combined|sum)\b", re.IGNORECASE)
_THRESH_CUE_RE = re.compile(r"\b(?:threshold|over|exceed(?:s|ing)?|more\s+than|at\s+least)\b", re.IGNORECASE)


def check_threshold_math(lines: list[str]) -> list[dict]:
    """Flag lines where a stated total exceeds a stated dollar threshold yet claims 'not triggered' / 'no ... required'."""
    violations: list[dict] = []
    for idx, line in enumerate(lines, start=1):
        if not _NEG_TRIGGER_RE.search(line):
            continue
        if not (_TOTAL_CUE_RE.search(line) and _THRESH_CUE_RE.search(line)):
            continue
        amounts = [float(m.group(1).replace(",", "")) for m in _DOLLAR_RE.finditer(line)]
        if len(amounts) < 2:
            continue
        if max(amounts) > min(amounts) and min(amounts) >= 1000:
            violations.append({
                "line": idx,
                "value": line.strip()[:160],
                "reason": (
                    f"Possible threshold-math contradiction: line states a higher dollar figure "
                    f"(${max(amounts):,.0f}) alongside a lower threshold (${min(amounts):,.0f}) while asserting "
                    f"no obligation/trigger."
                ),
            })
    return violations


def lint_text(text: str, target_label: str, corpus_dir: Path, mode: str) -> dict:
    lines = text.splitlines()
    corpus_text, corpus_files, section_index, comment_index = load_corpus_data(corpus_dir)
    unverified_citations: list[dict] = []
    verified_citations: list[str] = []
    placeholders: list[dict] = []
    pipeline_leakage: list[dict] = []
    table_violations: list[dict] = validate_duty_table(lines)
    math_violations: list[dict] = check_threshold_math(lines)
    unverified_tagged_count = 0

    # If the text contains an explicit "### Part 2" heading, apply client-facing
    # pipeline_leakage checks only from Part 2 onward so Part 1's own audit tables
    # (e.g., "Searched, none found (...)") do not trigger false positives.
    # Likewise, if the text is a Part-1-only table artifact (has a Duty Table and no
    # Part 2 / MEMORANDUM heading), skip client-facing leakage checks on the tables.
    part2_start_line = next(
        (idx for idx, ln in enumerate(lines, start=1) if PART2_HEADING_RE.match(ln.strip())),
        None,
    )
    has_duty_table = any(
        ln.strip().startswith("|") and "duty" in ln.lower() and "extension" in ln.lower()
        for ln in lines
    )
    has_memo_heading = any(re.search(r"(?:^|\*+)MEMORANDUM\b", ln, re.I) for ln in lines)
    check_leakage_from: int | None
    if part2_start_line is not None:
        check_leakage_from = part2_start_line
    elif has_duty_table and not has_memo_heading:
        check_leakage_from = None
    else:
        check_leakage_from = 1

    # Pre-pass: collect document-level `[UNVERIFIED...]` tagged citations/comments so a
    # consolidated Verification Block covers repeated inline mentions without tag spam.
    doc_tagged_cites: list[Citation] = []
    doc_tagged_comments: set[str] = set()
    for line in lines:
        all_cites = find_citations(line)
        if all_cites:
            untagged_starts = {c.start for c in untagged_citations(line, all_cites)}
            for c in all_cites:
                if c.start not in untagged_starts:
                    doc_tagged_cites.append(c)
        if comment_index:
            for cm in COMMENT_CITE_RE.finditer(line):
                prefix_low = cm.group("prefix").lower()
                keys = [f"{prefix_low}-{cm.group('num')}"]
                pos = cm.end()
                while cont := COMMENT_CONT_RE.match(line, pos):
                    keys.append(f"{prefix_low}-{cont.group('num')}")
                    pos = cont.end()
                if re.match(r"[\s*.,:;)]*\[unverified\b", line[pos : pos + 40], re.IGNORECASE):
                    doc_tagged_comments.update(keys)

    for idx, line in enumerate(lines, start=1):
        for ph in PLACEHOLDER_RE.finditer(line):
            placeholders.append({"line": idx, "token": ph.group(0)})
        if check_leakage_from is not None and idx >= check_leakage_from:
            for leak in PIPELINE_LEAKAGE_RE.finditer(line):
                pipeline_leakage.append({
                    "line": idx,
                    "token": leak.group(0),
                    "reason": "internal pipeline or corpus meta-language should not appear in client-facing output",
                })
        all_cites = find_citations(line)
        untagged = untagged_citations(line, all_cites)
        unverified_tagged_count += max(0, len(all_cites) - len(untagged))
        for found in reversed(untagged):
            cite = found.text
            ok, reason = _verify(found, section_index) if corpus_text else (False, "corpus is empty")
            if ok:
                if cite not in verified_citations:
                    verified_citations.append(cite)
            elif _covered_by_tagged(found, doc_tagged_cites):
                unverified_tagged_count += 1
            else:
                entry = {"line": idx, "citation": cite}
                if reason:
                    entry["reason"] = reason
                unverified_citations.append(entry)
        if comment_index:
            valid_comment_spans: list[tuple[int, int]] = []
            for cm in COMMENT_CITE_RE.finditer(line):
                prefix_raw = cm.group("prefix")
                prefix_low = prefix_raw.lower()
                items = [(f"{prefix_low}-{cm.group('num')}", cm.group(0).strip(), cm.group("num"))]
                pos = cm.end()
                while cont := COMMENT_CONT_RE.match(line, pos):
                    num = cont.group("num")
                    items.append((f"{prefix_low}-{num}", f"comment {prefix_raw}-{num}", num))
                    pos = cont.end()
                valid_comment_spans.append((cm.start(), pos))
                after = line[pos : pos + 40]
                if re.match(r"[\s*.,:;)]*\[unverified\b", after, re.IGNORECASE):
                    unverified_tagged_count += len(items)
                    continue
                for key, label, num in items:
                    if key in comment_index:
                        if label not in verified_citations:
                            verified_citations.append(label)
                    elif key in doc_tagged_comments:
                        unverified_tagged_count += 1
                    else:
                        entry = {
                            "line": idx,
                            "citation": label,
                            "reason": f"Official Interpretation comment '{key}' not found in corpus Supplement I",
                        }
                        suggestions = suggest_comment_keys(prefix_raw, comment_index, explicit_num=num)
                        if suggestions:
                            entry["did_you_mean"] = suggestions
                        unverified_citations.append(entry)
            for bad in MALFORMED_COMMENT_CITE_RE.finditer(line):
                if any(s <= bad.start() < e for s, e in valid_comment_spans):
                    continue
                after = line[bad.end() : bad.end() + 40]
                if re.match(r"[\s*.,:;)]*\[unverified\b", after, re.IGNORECASE):
                    unverified_tagged_count += 1
                    continue
                entry = {
                    "line": idx,
                    "citation": bad.group(0).strip(),
                    "reason": "malformed Official Interpretation citation (missing '-<num>' comment number, e.g. 'comment 8(a)-3', not 'comment 8(a)(3)')",
                }
                suggestions = suggest_comment_keys(bad.group("prefix"), comment_index)
                if suggestions:
                    entry["did_you_mean"] = suggestions
                unverified_citations.append(entry)

    missing_sections: list[str] = []
    if mode == "readiness":
        lower_text = text.lower()
        for heading in REQUIRED_READINESS_HEADINGS:
            if heading.lower() not in lower_text:
                missing_sections.append(heading)

    truncation_warnings: list[dict] = []
    non_empty_lines = [ln.rstrip() for ln in lines if ln.strip()]
    if len(text.strip()) >= 500 and non_empty_lines:
        last_line = non_empty_lines[-1]
        if not re.search(r'[.?!)\]\'"`*|:—–-]$', last_line):
            truncation_warnings.append({
                "line": len(lines),
                "tail": last_line[-120:],
                "reason": "memo appears truncated mid-sentence (last non-empty line lacks terminal punctuation)",
            })

    passed = (
        not unverified_citations
        and not placeholders
        and not pipeline_leakage
        and not table_violations
        and not math_violations
        and not missing_sections
        and not truncation_warnings
    )
    return {
        "target": target_label,
        "mode": mode,
        "corpus_files_loaded": len(corpus_files),
        "indexed_cfr_sections": sum(" CFR " in key for key in section_index),
        "indexed_usc_sections": sum(" U.S.C. " in key for key in section_index),
        "verified_citations_count": len(verified_citations),
        "verified_citations": verified_citations,
        "unverified_citations": unverified_citations,
        "unverified_tagged_count": unverified_tagged_count,
        "placeholders": placeholders,
        "pipeline_leakage": pipeline_leakage,
        "table_violations": table_violations,
        "math_violations": math_violations,
        "missing_sections": missing_sections,
        "truncation_warnings": truncation_warnings,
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
