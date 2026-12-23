"""Deterministic evidence grounding for reg_pipeline.

The models choose which passages matter; this module decides what counts as quoted,
supplied or missing. A Scout sees each paragraph with an address such as [S3.12] and
answers with addresses. The words and the citation are then copied from the text that
Scout was given, so no model wording reaches the Drafter.

Runs made before paragraphs had addresses hold quotations that a Scout typed out. Those
enter the evidence only if all of the quotation appears in the source it names.

Replaying saved output needs no model:
  packet = select_packet(excerpt_text, scout_output)  # addresses: .text .quotes .rejected .missing .blocks
  packet = ground_packet(excerpt_text, scout_output)  # typed quotations, same fields
  unsupported_citations(memo, evidence)               # citations the evidence does not support
"""

from __future__ import annotations

import json
import re
import sys
from collections import deque
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

SCRIPTS = str(Path(__file__).resolve().parent)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import legal_lint
import search_corpus
from legal_lint import Citation, find_citations, pin_tokens

SOURCE_NOT_FOUND = "SOURCE_NOT_FOUND"  # none of its text reached the Scouts
NOT_QUOTED = "NOT_QUOTED"  # its text did, but no confirmed quotation reached the Drafter
UNVERIFIED = "[UNVERIFIED — COUNSEL CHECK]"

LABEL_RE = re.compile(
    r"^=== (?:S\d+: [^|\n]+ \| )?(?P<path>[^|\n]+?\.md)(?::(?P<line>\d+)-\d+)?(?: \| (?P<heading>.*?))?"
    r"(?: \[(?:FULL SECTION|SECTION WINDOW|CONTINUATION)\])? ===$",
    re.MULTILINE,
)
# Lines that retrieval puts between excerpts; they belong to neither neighbor.
BETWEEN_RE = re.compile(r"\n\s*(?:Additional excerpts:|Subpart [A-Z]+(?: ?[—–-][^\n]*| \[Reserved\])?)\s*$")
DIVISION_RE = re.compile(r"(supplement|appendix(?:es)?)(?:_([a-z0-9]{1,3}(?:_[a-z])?))?(?=_to_part_|_commentary|$)", re.IGNORECASE)
COMMENTARY_RE = re.compile(
    r"\b(?:comments?|commentary|cmt|supp|supplement|interpretations?|app|appendix)\b", re.IGNORECASE
)
# What can open a line before its words: layout, markers, item numbers and captions
# such as "*General.*". A defined term ("*Consumer* means") is part of the words.
OPENING_RE = re.compile(
    r"[#\s•▪●○☐□>|_–-]*(?:\(\*?\w+\*?\)\s*|(?:\d+|[ivx]+|[A-Za-z])[.)]\s+"
    r"|[“\"]?\*[^*\n]+(?:[.:—–]\*|\*\s*[.:—–])[\s—–]*)*"
)
# The source's own mark at the end of a clause. The period in "9 p.m. local time" ends nothing.
CLOSING_RE = re.compile(r"[*”\"’']* ?(?:[;:—?!]|\.(?![ *”\"’')]*[,a-z0-9]))")
# A quotation that starts right after one of these words says the opposite of the source.
REVERSAL_RE = re.compile(
    r"(?:\b(?:cannot|not|no|nor|never|without|unless|except)|n['’]t)\b[*”\"’']*\s[*“\"‘'(]*\Z", re.IGNORECASE
)
# Places inside a word, number or time. "5 days" is not in "15 days", "$500" is not in
# "$500,000", and "before 8" is not in "before 8:30".
W = r"[^\W_]"  # a form's "____Delinquent" starts at the word
INSIDE_RE = re.compile(
    rf"(?<={W})(?={W})|(?<={W})(?=[-‐‑–'’]{W})|(?<={W}[-‐‑–'’])(?={W})"
    rf"|(?<={W})(?=\.{W})|(?<={W}\.)(?={W})|(?<=\d)(?=[,:]\d|%)|(?<=\d[,:])(?=\d)|(?<=\$)(?=\d)"
)
ELLIPSIS = r"\[?\s*(?:…|(?:\.\s*){3,})\]?"
NOT_FOUND_RE = re.compile(r"\bSOURCE[_ ]?NOT[_ ]?FOUND\b", re.IGNORECASE)
COVERAGE_RE = re.compile(rf"^({SOURCE_NOT_FOUND}|{NOT_QUOTED}): (.+?) — (.+)$", re.MULTILINE)
# What label_excerpts adds for the Scout: an ID and citation on a label, an address on a passage.
LABEL_ID_RE = re.compile(r"^=== S\d+: [^|\n]+ \| (?=[^|\n]+\.md[: ])", re.MULTILINE)
TAG_RE = re.compile(r"^([^\S\n]*)\[S\d+\.\d+\] ", re.MULTILINE)
ADDRESS_RE = re.compile(
    r"\[?(?P<source>S\d+)\.(?P<first>\d+)\]?(?:\s*[-–—]\s*\[?(?:(?P<other>S\d+)\.)?(?P<last>\d+)\]?)?", re.IGNORECASE
)
FILE_NOTE_RE = re.compile(r"<!--|> Source:")  # where a file came from, not what it says
COMMENT_MARKER_RE = re.compile(r"^(\d{1,2}|[ivxl]+|[A-Z])\. ", re.MULTILINE)  # official comments: 1. i. A.
BULLET_RE = re.compile(r"[•▪●○☐□–-]\s")
SENTENCE_BREAK_RE = re.compile(r"[a-z)”]\.\s+[A-Z“(]")
LIST_BLOCK_CHARS = 2000  # a longer list becomes several blocks, so packing need not drop all of it


class Excerpt(NamedTuple):
    """One labeled block of source text, as a Scout received it."""

    id: str
    path: str
    kind: str  # "CFR", "U.S.C.", "part" (appendix, interpretation, notice), "document", "" if unidentified
    title: str
    section: str  # the part number when kind is "part"
    name: str
    heading: str
    text: str
    above: str | None  # the section's text before this excerpt, or None if that is unknown


class Quote(NamedTuple):
    """A confirmed span of an excerpt."""

    source: Excerpt
    claimed: tuple[str, ...]  # the paragraph the Scout cited
    start: int
    end: int
    cut: tuple[bool, bool] = (False, False)  # the excerpt itself starts or stops mid-sentence here

    @property
    def paths(self) -> list[tuple[str, ...]]:
        """The paragraphs these words lie in. A parent shown only by its caption is not one."""
        words_at = OPENING_RE.match(self.source.text, self.start).end()
        path: tuple[str, ...] = () if self.source.above is not None else ("?",)
        inside = []
        for start, pins in _outline(self.source):
            if start < words_at:
                path = pins
            elif start < self.end:
                inside.append(pins)
        return [path, *inside]

    @property
    def pins(self) -> tuple[str, ...]:
        """The cited paragraph, cut back to the level that holds every quoted word."""
        pins, paths = self.claimed, self.paths
        while any(path[: len(pins)] != pins for path in paths):
            pins = pins[:-1]
        return pins

    @property
    def cite(self) -> str:
        if self.source.kind != "document":
            return self.source.name + "".join(f"({pin})" for pin in self.pins)
        first_line = self.source.text[: self.start] + self.source.text[self.start :].partition("\n")[0]
        above = re.findall(r"(?m)^#+\s+(.+?)\s*$", first_line) or [self.source.heading]
        titles = [h.strip("* ") for h in above if not re.fullmatch(r"\W*page\s+\d+\W*", h, re.IGNORECASE)]
        return ", ".join(filter(None, [self.source.name, *titles[-1:]]))

    @property
    def whole(self) -> bool:
        return _opens(self.source.text, self.start) and _closes(self.source.text, self.end)

    def contains(self, other: Quote) -> bool:
        return self.source == other.source and self.start <= other.start and other.end <= self.end

    def __str__(self) -> str:
        """Print the source's words, with an ellipsis wherever the quotation cuts a sentence."""
        text = self.source.text
        words = " ".join(re.sub(r"(?m)^#+\s*", "", text[self.start : self.end]).split())
        before = "" if _opens(text, self.start) and not self.cut[0] else "… "
        after = "" if _closes(text, self.end) and not self.cut[1] else " …"
        return f'{self.cite}: "{before}{words}{after}"'


class Attribution(NamedTuple):
    """The source a Scout named for a quotation."""

    excerpt_id: str
    cite: Citation | None
    pins: tuple[str, ...]
    commentary: bool


class Passage(NamedTuple):
    """One paragraph that a Scout can select."""

    start: int
    end: int
    path: tuple[str, ...]  # its place in the source's outline
    ending: str  # its last mark, which shows whether its sentence runs on into a list


class Block(NamedTuple):
    """Quotations to keep together: one paragraph, or a list's lead-in with the items chosen from it."""

    quotes: list[Quote]
    omitted: int = 0  # items of that list that were not chosen

    def __str__(self) -> str:
        lines = [with_provenance(str(quote), quote) for quote in self.quotes]
        return "\n".join(lines + [f"List items not quoted: {self.omitted}"] * bool(self.omitted))


class Packet(NamedTuple):
    text: str
    quotes: list[Quote]  # only what the Scout itself chose
    rejected: list[dict[str, str]]
    missing: list[str]
    blocks: list[Block]  # the quotes as the Drafter should see them, with any lead-ins added
    abstained: bool = False  # the Scout answered that nothing here is relevant


# --- Which source is this? -----------------------------------------------------------


def parse_excerpts(raw: str, root: Path | None = None) -> list[Excerpt]:
    """Identify the sources a Scout was actually given, after windows and character budgets.

    `root` is the folder that the paths in the labels start from. With it, an excerpt
    that opens mid-section can be placed in its section's outline.
    """
    raw = TAG_RE.sub(r"\1", raw)  # the addresses are not part of the source
    labels = list(LABEL_RE.finditer(raw))
    excerpts = []
    for n, label in enumerate(labels):
        last = n + 1 == len(labels)
        body = raw[label.end() : len(raw) if last else labels[n + 1].start()]
        if not last:
            body = BETWEEN_RE.sub("", body)
        excerpt = identify(label["path"], label["heading"] or "", body.strip("\n"), f"S{n + 1}")
        if root and label["line"] and excerpt.above is None:
            excerpt = excerpt._replace(above=_text_above(excerpt, root / excerpt.path, int(label["line"])))
        excerpts.append(excerpt)
    return excerpts


def identify(path: str, heading: str, body: str = "", excerpt_id: str = "") -> Excerpt:
    """Name a source from its path and headings, never from what a model called it."""
    file = Path(path)
    if heading == file.stem:  # text ahead of a file's first heading
        heading = ""
    title, kind = legal_lint.source_title(file)
    if not title:
        names = [re.sub(r"^\d\d_", "", name).replace("_", " ") for name in (_doc(file), file.stem)]
        name = ", ".join(dict.fromkeys(names))
        return Excerpt(excerpt_id, path, "document", "", "", name, heading, body, "")

    if kind == "CFR":
        named = re.match(rf"§+\s*({legal_lint.CFR_NUM})(?!\w)", heading, re.IGNORECASE)
        if not named or re.search("supplement|appendix", file.name, re.IGNORECASE):
            part = re.search(r"_cfr_(\d+)", path, re.IGNORECASE)[1]
            name = _division_name(title, part, file.stem, heading.strip("*# ").rstrip("."))
            return Excerpt(excerpt_id, path, "part", title, part, name, heading, body, "")
    else:
        named = re.match(rf"(?:{title} U\.?S\.?C\.?\s*)?§+\s*({legal_lint.USC_NUM})", heading, re.IGNORECASE)
        if not named:
            named = re.search(rf"_usc_({legal_lint.USC_NUM})(?:_|$)", file.stem, re.IGNORECASE)

    # The label is only a claim. The section headings in the text must agree with it,
    # and text from the next section's heading onward belongs to that section.
    headings = [(m.start(), _number(m[1])) for m in legal_lint.SECTION_HEADINGS[kind].finditer(body)]
    section = _number(named[1]) if named else headings[0][1] if headings else ""
    if not section or (headings and headings[0][1] != section):
        return Excerpt(excerpt_id, path, "", title, "", f"unidentified source ({file.stem})", heading, body, None)
    stop = next((at for at, number in headings if number != section), len(body))
    whole = bool(headings) and not body[: headings[0][0]].strip()
    name = f"{title} {kind} § {section}"
    return Excerpt(excerpt_id, path, kind, title, section, name, heading, body[:stop], "" if whole else None)


def _doc(file: Path) -> str:
    """The catalog slug, as search_corpus assigns it."""
    return file.stem if file.parent.name in ("", *search_corpus.BUCKETS) else file.parent.name


def _number(section: str) -> str:
    return section.lower().replace("–", "-")


def _division_name(title: str, part: str, stem: str, heading: str) -> str:
    """Name an appendix or official interpretation so it cannot pass for the rule itself."""
    names = [f"{title} CFR Part {part}"]
    if division := DIVISION_RE.search(stem):
        names.append(" ".join(filter(None, [division[1].title(), (division[2] or "").upper().replace("_", " ")])))
    if rules := _interprets(part, heading):
        names[-1] += f" (on § {rules[0]})"
    return ", ".join(filter(None, [*names, heading]))


def _interprets(part: str, heading: str) -> list[str]:
    """Read which rules a comment is about, from "Section 1006.6" or "6(b)(1) Prohibitions"."""
    paragraph = re.match(r"\W*(?:Paragraph )?(\d+)\(", heading)
    return re.findall(rf"\b{part}\.\d+\w*", heading) or ([f"{part}.{paragraph[1]}"] if paragraph else [])


def _text_above(excerpt: Excerpt, file: Path, line: int) -> str | None:
    """Read the start of the section that an excerpt continues, if the file bears it out."""
    if excerpt.kind not in legal_lint.OUTLINE or not file.is_file():
        return None
    lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    opening = next((text for text in lines[line - 1 :] if text.strip()), "")
    above = "\n".join(lines[: line - 1]) + "\n"
    headings = list(legal_lint.SECTION_HEADINGS[excerpt.kind].finditer(above))
    if excerpt.text.partition("\n")[0].strip() != opening.strip() or not headings:
        return None
    first = next(m for m in headings if _number(m[1]) == _number(headings[-1][1]))
    return above[first.start() :] if _number(first[1]) == excerpt.section else None


def label_excerpts(raw: str, excerpts: list[Excerpt], numbered: bool = False) -> str:
    """Put each excerpt's ID and citation on its label and, if `numbered`, an address on each passage."""
    parts, pos = [], 0
    for label, source in zip(LABEL_RE.finditer(raw), excerpts):
        parts += [raw[pos : label.start()], f"=== {source.id}: {source.name} | ", raw[label.start("path") : label.end()]]
        pos = label.end()
        text_at = raw.find(source.text, pos)
        for n, passage in enumerate(passages(source) if numbered else [], start=1):
            parts += [raw[pos : text_at + passage.start], f"[{source.id}.{n}] "]
            pos = text_at + passage.start
    return "".join([*parts, raw[pos:]])


def strip_labels(shown: str) -> str:
    """Undo label_excerpts, which gives back the text as it was retrieved."""
    return LABEL_ID_RE.sub("=== ", TAG_RE.sub(r"\1", shown))


def _agrees(cite: Citation, source: Excerpt, commentary: bool = False) -> bool:
    """Is `source` the thing cited? A rule and the commentary on it are different sources."""
    if source.kind == "part":
        if cite.kind != "CFR" or cite.title not in ("", source.title) or cite.section.split(".")[0] != source.section:
            return False
        rules = _interprets(source.section, source.heading)
        return cite.is_part or (commentary and (not rules or cite.section in rules))
    held = Citation(source.kind, source.title, source.section, (), source.name, 0, 0, False)
    return source.kind in legal_lint.OUTLINE and cite._replace(pins=()).covers(held)


# --- Which passages did the Scout select? --------------------------------------------


@lru_cache(maxsize=256)
def passages(source: Excerpt) -> list[Passage]:
    """Split an excerpt into its paragraphs. Headings and captions state no rule, so none gets an address."""
    text = source.text if source.kind else ""  # words from an unidentified source cannot be cited
    outlined = source.kind in legal_lint.OUTLINE
    if outlined:
        marks = deque(_outline(source))
    else:
        paths = legal_lint.paragraph_paths(COMMENT_MARKER_RE.sub(r"(\1)", text), "CFR")
        marks = deque((start, pins) for start, _, pins in paths)
    path: tuple[str, ...] = () if source.above is not None else ("?",)
    breaks = [m.start() for m in re.finditer("\n", text) if not _wraps(text, m.start())]
    found = []
    for start, stop in zip([0, *(at + 1 for at in breaks)], [*breaks, len(text)]):
        words = text[start:stop].strip()
        indent = text[start:stop].find(words)
        start += indent
        end = start + len(words)
        if not re.search("[A-Za-z]", words) or FILE_NOTE_RE.match(words) or _is_heading(Quote(source, (), start, end)):
            continue
        while marks and marks[0][0] < OPENING_RE.match(text, start).end():
            path = marks.popleft()[1]
        bullets = ("•",) * (1 + indent // 2) if not outlined and BULLET_RE.match(words) else ()
        found.append(Passage(start, end, path + bullets, words.rstrip(" *_”\"’')")[-1:]))
    return found


def _lead_in(items: list[Passage], i: int) -> int | None:
    """Find the paragraph whose sentence this one continues, as "A keeper must:" does for "(1) Count the goods"."""
    path = items[i].path
    if i and items[i - 1].path == path and items[i - 1].ending in ":—":
        return i - 1
    parent = next((j for j in range(i - 1, -1, -1) if len(items[j].path) < len(path)), None)
    if parent is None or items[parent].path != path[: len(items[parent].path)] or items[parent].ending in ".?!":
        return None
    return parent


def _quote(source: Excerpt, first: Passage, last: Passage) -> Quote:
    """Copy whole paragraphs, from the first through the last."""
    pins = first.path if source.kind in legal_lint.OUTLINE and "?" not in first.path else ()
    # A manual is retrieved in pieces that can break off inside a sentence.
    loose, text = source.kind == "document", source.text
    stops_short = last.end == len(text) and (last.ending.isalnum() or last.ending == ",")
    cut = (loose and not first.start and text[:1].islower(), loose and stops_short)
    return Quote(source, pins, first.start, last.end, cut)


def _blocks(source: Excerpt, chosen: set[int]) -> list[Block]:
    """Group the chosen paragraphs by list, adding the words that each one needs to make sense.

    A list item gets its lead-in. A lead-in chosen without any items, such as "A keeper
    must:", gets the rest of its sentence, unless that is long.
    """
    items = passages(source)
    chains = []  # each paragraph with its lead-ins, outermost first
    for i in range(len(items)):
        above = _lead_in(items, i)
        chains.append([i] if above is None else [*chains[above], i])

    def size(group: list[int]) -> int:
        return sum(items[j].end - items[j].start for j in group)

    wanted = set(chosen)
    for i in chosen:
        under = [k for k, chain in enumerate(chains) if i in chain[:-1]]
        words = source.text[OPENING_RE.match(source.text, items[i].start).end() : items[i].end]
        if chosen.isdisjoint(under) and not SENTENCE_BREAK_RE.search(words) and size(under) <= LIST_BLOCK_CHARS:
            wanted.update(under)
    shown = {j for i in wanted for j in chains[i]}
    groups: list[list[int]] = []
    for i in sorted(wanted):
        group = groups[-1] if groups else []
        if not group or group[0] != chains[i][0] or size(group) > LIST_BLOCK_CHARS:
            group = []
            groups.append(group)
        group += [j for j in chains[i] if j not in group]
    blocks = []
    for group in groups:
        group.sort()
        firsts = [j for j in group if j - 1 not in group]
        lasts = [j for j in group if j + 1 not in group]
        omitted = sum(chain[0] == group[0] and i not in shown for i, chain in enumerate(chains))
        blocks.append(Block([_quote(source, items[a], items[b]) for a, b in zip(firsts, lasts)], omitted))
    return blocks


def _resolve(address: Any, sources: dict[str, Excerpt]) -> tuple[str, range, str]:
    """Turn "S3.12-14" into an excerpt and paragraph positions, or say why it names none."""
    m = ADDRESS_RE.fullmatch(address.strip()) if isinstance(address, str) else None
    if not m:
        return "", range(0), "not the address of a passage"
    source_id = m["source"].upper()
    if m["other"] and m["other"].upper() != source_id:
        return "", range(0), "a range cannot run from one excerpt into another"
    if source_id not in sources:
        return "", range(0), f"no excerpt {source_id} was supplied"
    count, first, last = len(passages(sources[source_id])), int(m["first"]), int(m["last"] or m["first"])
    if first > last:
        return "", range(0), "the range runs backwards"
    if first < 1 or last > count:
        return "", range(0), f"{source_id} has {count} numbered passages"
    return source_id, range(first - 1, last), ""


def _selection(output: str) -> dict[str, Any] | None:
    """Read the JSON object that ends a Scout's output. A draft in its reasoning or cut-off JSON is no answer."""
    text = output.rstrip("` \n")  # a code fence may close it
    for brace in re.finditer(r"\{", text):
        try:
            answer = json.loads(text[brace.start() :])
        except ValueError:
            continue
        return answer if isinstance(answer.get("passages"), list) else None
    return None


def select_packet(excerpts: str | list[Excerpt], output: str) -> Packet:
    """Copy the passages a Scout selected by address from its own excerpts. Nothing else it wrote is kept.

    An address that names nothing is refused whole, never trimmed to fit, and the others still count.
    """
    sources = parse_excerpts(excerpts) if isinstance(excerpts, str) else excerpts
    by_id = {source.id: source for source in sources}
    answer = _selection(output)
    if answer is None:  # a failed answer, which is not the same as choosing nothing
        failed = [{"text": output[:200], "reason": "the output does not end in a complete JSON selection"}] if sources else []
        return Packet("", [], failed, [], [])
    chosen: dict[str, set[int]] = {}
    rejected, missing = [], []
    for address in answer["passages"]:
        source_id, positions, why = _resolve(address, by_id)
        if why:
            rejected.append({"text": str(address)[:200], "reason": why})
        else:
            chosen.setdefault(source_id, set()).update(positions)
    absent = answer.get("missing")
    for item in absent if isinstance(absent, list) else []:
        cites = [str(cite) for cite in find_citations(str(item))]
        missing += [cite for cite in cites if not any(supplies(cite, source) for source in sources)]
        if not cites:
            rejected.append({"text": str(item)[:200], "reason": "reported missing without a citation"})

    quotes = [
        _quote(by_id[source_id], passage, passage)
        for source_id, positions in chosen.items()
        for passage in [passages(by_id[source_id])[i] for i in sorted(positions)]
    ]
    # Two excerpts can hold the same paragraph. Print it once.
    blocks = {str(b): b for source_id, positions in chosen.items() for b in _blocks(by_id[source_id], positions)}
    text, missing = "\n\n".join(map(str, quotes)), list(dict.fromkeys(missing))
    return Packet(text, quotes, rejected, missing, list(blocks.values()), abstained=not answer["passages"])


# --- Is this quotation in it? --------------------------------------------------------


@lru_cache(maxsize=256)
def _fold(text: str) -> tuple[str, list[int]]:
    """Drop layout, emphasis and quote marks; keep every word, number and other mark in order.

    Also returns where each kept character sits in `text`.
    """
    kept: list[str] = []
    at: list[int] = []
    for i, ch in enumerate(text):
        if ch.isspace() or ch in "*#“”„\"″`":
            continue
        if ch in "'’‘´":  # matters inside a word ("consumer's"); anywhere else it is a quote mark
            if not (i and text[i - 1].isalnum() and text[i + 1 : i + 2].isalnum()):
                continue
            ch = "'"
        elif ch in "‐‑‒–—―−":
            ch = "-"
        for c in "..." if ch == "…" else ch:
            kept.append(c)
            at.append(i)
    return "".join(kept), at


def _wraps(text: str, newline: int) -> bool:
    """True if a line break falls inside a sentence, as it does in text converted from a PDF."""
    above = text[text.rfind("\n", 0, newline) + 1 : newline]
    below = text[newline + 1 : newline + 200].partition("\n")[0]
    if not above.strip() or not below.strip() or above.startswith("#"):
        return False
    return not OPENING_RE.match(below)[0].strip() and above.rstrip(" *”\"’')")[-1:] not in ".;:—?!"


def _opens(text: str, start: int) -> bool:
    """True if a sentence or paragraph of `text` starts here, after any marker and caption."""
    line = text.rfind("\n", 0, start) + 1
    opening = OPENING_RE.match(text, line, start)[0]
    before = text[line + len(opening) : start].rstrip(" *“\"”)(")
    if before:
        return before[-1] in ".?!" and not re.match("[a-z0-9]", text[start])
    return bool(opening.strip()) or not line or not _wraps(text, line - 1)


def _closes(text: str, end: int) -> bool:
    """True if a clause or paragraph of `text` ends here."""
    if CLOSING_RE.match(text, end - 1) or CLOSING_RE.match(text, end):
        return True
    rest = text[end:].lstrip(" *”\"’')")
    return not rest or (rest[0] == "\n" and not _wraps(text, len(text) - len(rest)))


def _splits_marker(text: str, end: int) -> bool:
    """True if a quotation ending here stops partway through "(a)(1)"."""
    after_marker = text[end : end + 1] == "(" and (text[end - 1].isalnum() or text[end - 1] == ")")
    return after_marker or bool(re.search(r"\(\*?\w{0,5}$", text[max(0, end - 7) : end]))


def _places(text: str, words: str) -> list[tuple[int, int]]:
    """Find where the whole of `words` stands in `text`. A near match does not count.

    Only marks that a quoter adds at the ends are forgiven: an outer ellipsis, which
    admits an omission, or a closing mark where the source also closes a clause. So
    "may call." does not match "may call unless the consumer objects".
    """
    words = words.strip(" *_“”\"")
    whole = re.sub(rf"^(?:{ELLIPSIS}\s*)+|(?:\s*{ELLIPSIS})+$", "", words)
    folded, at = _fold(text)
    for attempt, must_close in ((words, False), (whole, False), (whole.rstrip(" .,;:—–-"), True)):
        needle = _fold(attempt)[0]
        found = []
        pos = folded.find(needle) if needle else -1
        while pos != -1:
            start, end = at[pos], at[pos + len(needle) - 1] + 1
            cut = INSIDE_RE.match(text, start) or INSIDE_RE.match(text, end) or _splits_marker(text, end)
            if not cut and (not must_close or _closes(text, end)):
                found.append((start, end))
            pos = folded.find(needle, pos + 1)
        if found:
            return found
    return []


@lru_cache(maxsize=256)
def _outline(source: Excerpt) -> list[tuple[int, tuple[str, ...]]]:
    """List (position, paragraph) for each marker. Positions before the excerpt are negative."""
    if source.kind not in legal_lint.OUTLINE:
        return []
    above = source.above or ""
    marks = legal_lint.paragraph_paths(above + source.text, source.kind, source.above is not None)
    return [(start - len(above), pins) for start, _, pins in marks]


def _is_heading(quote: Quote) -> bool:
    """True if these words are only a heading, or the caption that opens a paragraph."""
    text = quote.source.text
    line = text.rfind("\n", 0, quote.start) + 1
    first = text[line:].partition("\n")[0]
    # A line all in italics is a caption after "(a)", but a sentence in a model form.
    captioned = first.startswith("(") or re.search(r"\w", first[OPENING_RE.match(first).end() :])
    if captioned and OPENING_RE.match(text, line).end() >= quote.end:
        return True
    return all(one.startswith("#") or not one.strip() for one in text[line : quote.end].splitlines())


def _follows_markers(quote: Quote, markers: tuple[str, ...]) -> bool:
    """True if only captions stand between these paragraph markers and the quoted words."""
    text, path = quote.source.text, quote.paths[0]
    opening = OPENING_RE.match(text, text.rfind("\n", 0, quote.start) + 1).end()
    first_words = not _fold(text[opening : quote.start])[0]
    return first_words and any(path[i : i + len(markers)] == markers for i in range(len(path)))


def _in_quote_marks(quote: Quote) -> bool:
    """True if the source itself puts just these words in quote marks."""
    text = quote.source.text
    opened = re.search(r"[“\"][\s*_]*\Z", text[max(0, quote.start - 12) : quote.start])
    return bool(opened and re.match(r"[\s*_.,;:?!]*[”\"]", text[quote.end : quote.end + 12]))


def _verify(
    named: Attribution | None, words: str, sources: list[Excerpt], in_prose: bool = False
) -> tuple[Quote | None, str]:
    """Confirm one whole quotation against the source it names, or say why it fails."""
    cite = named.cite if named else None
    pool = [s for s in sources if s.kind]
    if named and named.excerpt_id:
        pool = [s for s in pool if s.id == named.excerpt_id]
        if not pool:
            return None, f"no identified excerpt {named.excerpt_id} was supplied"
        if cite and not _agrees(cite, pool[0], commentary=True):
            return None, f"{named.excerpt_id} is {pool[0].name}, not {cite}"
    elif cite:
        pool = [s for s in pool if _agrees(cite, s, named.commentary)]
        if not pool:
            return None, f"{cite} is not in the supplied excerpts"

    claimed = named.pins if named else ()
    quotes = [Quote(s, claimed, *span) for s in pool for span in _places(s.text, words)]
    # "(b)(1) Except as…" quotes "(b) *Times*—(1) *General.* Except as…" without its captions.
    markers = re.match(r"\W*?((?:\(\*?\w{1,5}\*?\)\s*)+)(?=\S)", words)
    if not quotes and markers:
        after = [Quote(s, claimed, *span) for s in pool for span in _places(s.text, words[markers.end() :])]
        quotes = [q for q in after if _follows_markers(q, pin_tokens(markers[1]))]
        if after and not quotes:
            return None, f"the source does not open {markers[1].strip()} with these words"
    if not quotes:
        other = next((s.name for s in sources if s.kind and s not in pool and _places(s.text, words)), "")
        return None, f"the words are in {other}, not the source cited" if other else "not verbatim in the source"

    if in_prose and any(map(_in_quote_marks, quotes)):  # left over from a passage that did not match
        return None, "a term or sample text that the source quotes, not its rule"
    quotes = [q for q in quotes if not _is_heading(q)]
    if not quotes:
        return None, "only a heading, which states no rule"
    quotes = [q for q in quotes if not REVERSAL_RE.search(q.source.text, max(0, q.start - 14), q.start)]
    if not quotes:
        return None, 'starts right after a word such as "not", which reverses it'
    exact = named and (named.excerpt_id or (cite and cite.title and not cite.is_part and not cite.et_seq))
    if not exact and len({q.source.name for q in quotes}) > 1:
        return None, "the words are in more than one supplied source; name the one quoted"
    wants_commentary = bool(named and named.commentary)
    best = max(quotes, key=lambda q: ((q.source.kind == "part") == wants_commentary, len(q.pins)))
    if (in_prose or not best.whole) and len(best.source.text[best.start : best.end].split()) < 4:
        return None, "too short to show what the source says"
    if mark := CLOSING_RE.match(best.source.text, best.end):
        best = best._replace(end=mark.end())  # the dash in "must not—" shows that a list follows
    return best, ""


# --- What did the Scout claim? -------------------------------------------------------


def _quotations(text: str) -> tuple[list[tuple[int, int]], bool]:
    """Return the outermost quoted spans in `text`, and whether the last one never closes."""
    spans, depth, begin = [], 0, 0
    for i, ch in enumerate(text):
        if ch not in "“”\"":
            continue
        opens = ch == "“"
        if ch == '"':
            before, after = text[i - 1 : i] if i else "", text[i + 1 : i + 2]
            opens = (not before or before.isspace() or before in "([{*:|—–-“") and bool(after.strip())
        if opens:
            begin = begin if depth else i + 1
            depth += 1
        elif depth:
            depth -= 1
            if not depth:
                spans.append((begin, i))
    if depth:
        spans.append((begin, len(text)))
    return spans, bool(depth)


def _runs_on(content: str) -> bool:
    """True if a line opens a quotation, not just a term quoted inside one, and never closes it."""
    spans, still_open = _quotations(content)
    before = content[: spans[-1][0] - 1].rstrip(" *_([") if still_open else ""
    return still_open and (not before or before[-1] in ":—–-|.”\"")


def _clean(line: str) -> str:
    """Remove list bullets and emphasis around a line, but keep its paragraph markers."""
    numbered = r"\d{1,2}[.)](?=\s+\W*(?:S\d|\d+\s+[CU]|§))"
    return re.sub(rf"^\s*(?:(?:[-•>*|]|{numbered})\s+)+", "", line).strip().lstrip("*_# ")


def _attribution(line: str, current: Attribution | None) -> tuple[Attribution | None, str, str]:
    """Split a line into the source it names, the words credited to it, and any later quotation."""
    spans, _ = _quotations(line)
    head = line[: spans[0][0] - 1] if spans else line
    tail = line[spans[0][1] + 1 :] if spans else ""
    label = re.match(r"[\[(]?(S\d{1,3})\b[\])]?", head, re.IGNORECASE)
    cite = next((c for c in find_citations(head) if c.start <= 80), None)
    after = next(iter(find_citations(tail)), None)
    if label or cite:
        stop = max(label.end() if label else 0, cite.end if cite else 0)
        pins, content, rest = cite.pins if cite else (), line[stop:], ""
        if not cite and (m := re.match(r"[\s*_]*((?:\(\w+\))+)(?=[\s*_]*[:—–|“\"-])", content)):
            pins, content = pin_tokens(m[1]), content[m.end() :]
        if not spans and not re.search(r"\w", content) and len(head[: cite.start if cite else 0].split()) > 3:
            content = head[: cite.start].rstrip(" ([—–-")  # words first, then their citation
        if (re.match(r"[\s;,.]*\[?S\d", tail) or (after and not re.search(r"\w", tail[: after.start]))) and _quotations(tail)[0]:
            content, rest = line[stop : spans[0][1] + 1], tail.lstrip(" ;,.")
        commentary = bool(COMMENTARY_RE.search(head if spans else head[: stop + 40]))
        return Attribution(label[1].upper() if label else "", cite, pins, commentary), content, rest
    if spans and current and (m := re.fullmatch(r"((?:\(\w+\)\s*)+)[\s:—–-]*", head)):
        return current._replace(pins=pin_tokens(m[1])), line[m.end() :], ""
    if spans and not re.search(r"[A-Za-z]", head):
        label = re.match(r"\W*\[(S\d{1,3})\b", tail, re.IGNORECASE)
        if label or after:  # "…" (12 CFR § 1006.6). "…" (12 CFR § 1006.14)
            stop = max(label.end() if label else 0, after.end if after else 0)
            rest = tail[stop:].lstrip(" )];,.") if _quotations(tail[stop:])[0] else ""
            commentary = bool(COMMENTARY_RE.search(tail[: stop + 40]))
            pins = after.pins if after else ()
            named = Attribution(label[1].upper() if label else "", after, pins, commentary)
            return named, line[: spans[0][1] + 1], rest
    return None, line, ""


def _readings(
    named: Attribution | None, current: Attribution | None, content: str
) -> Iterator[tuple[Attribution | None, list[str], bool]]:
    """Yield each way to read a line as (source, quotations, in prose), strictest first.

    The quotation is everything after the citation, or everything after a short label,
    or everything in quote marks, or each quoted passage. Any other words are the Scout's
    and are dropped.
    """
    rest = content.lstrip(" *_)],") if named else content
    spans = [content[a:b] for a, b in _quotations(content)[0]]
    if named and rest[:1] in ":—–-|":
        yield named, [rest.lstrip(" :—–-|*_")], False
    else:
        if named or current:
            yield named or current, [rest], False
        label = re.match(r"[^(:;“\"][^:;“\"]{2,80}?(?::\s+|\s[—–|-]\s)", rest)
        if label and not spans and len(label[0].split()) <= 10:
            yield named, [rest[label.end() :]], False
    if spans:
        described = re.search(r"[A-Za-z]", content[: content.find(spans[0])])  # "The manual says …"
        source = named if named or described else current
        outer = re.search(r"[“\"](.+)[”\"]", content, re.DOTALL)  # the source may use quote marks too
        if outer and [outer[1]] != spans:
            yield source, [outer[1]], True
        yield source, spans, True


def _continues(first: Quote, second: Quote) -> bool:
    """True if `second` starts where `first` stops in the same source."""
    between = first.source.text[first.end : second.start]
    return first.source == second.source and second.start >= first.end and not _fold(between)[0]


def ground_packet(excerpts: str | list[Excerpt], output: str) -> Packet:
    """Keep the typed quotations in a Scout's output that its own excerpts confirm, and nothing else."""
    sources = parse_excerpts(excerpts) if isinstance(excerpts, str) else excerpts
    quotes: list[Quote] = []
    rejected: list[dict[str, str]] = []
    missing: list[str] = []
    current: Attribution | None = None
    lines = deque(line for line in output.splitlines() if re.search(r"\w", line))
    while lines:
        raw_line = lines.popleft()
        line = _clean(raw_line)
        if NOT_FOUND_RE.search(line):
            absent = [str(cite) for cite in find_citations(line)]
            missing.extend(a for a in absent if not any(supplies(a, s) for s in sources))
            if not absent:
                rejected.append({"text": line[:200], "reason": "reported missing without a citation"})
            if not _quotations(line)[0]:
                current = None
                continue
        named, content, rest = _attribution(line, current)
        if named and current and re.search(r"\w", content) and _verify(current, line, sources)[0]:
            named, content, rest = None, line, ""  # the citation is part of the source's own words
        if rest:
            lines.appendleft(rest)
        while lines and _runs_on(content):
            following = _clean(lines[0])
            if NOT_FOUND_RE.search(following) or _attribution(following, None)[0]:
                break
            content += "\n" + following
            lines.popleft()
        if not re.search(r"\w", content):
            current = named  # a citation on its own line governs the lines below it
            continue

        results: list[tuple[Quote | None, str, str]] = [(None, "no source or quotation given", content)]
        for source, claims, in_prose in _readings(named, current, content):
            results = [(*_verify(source, words, sources, in_prose), words) for words in claims]
            if any(quote for quote, _, _ in results):
                break
        current = named or current
        if not named and not any(quote for quote, _, _ in results):
            if raw_line.lstrip().startswith("#"):
                current = None  # a new topic, not a claim
                continue
            if re.search(r":\W*$", line):
                current = None  # a new list, or a source named only in words
        for quote, why, words in results:
            if not quote:
                rejected.append({"text": " ".join(words.split())[:200], "reason": why})
            elif quotes and not named and _continues(quotes[-1], quote):
                quotes[-1] = quotes[-1]._replace(end=quote.end)  # a list item straight after its lead-in
            elif quote not in quotes:
                quotes.append(quote)
    blocks = [Block([quote]) for quote in quotes]
    return Packet("\n\n".join(map(str, quotes)), quotes, rejected, list(dict.fromkeys(missing)), blocks)


def confirm_passage(sources: list[Excerpt], cite: str, words: str) -> Quote | None:
    """Check a passage the program itself wants to add, including its exact paragraph."""
    named = find_citations(cite)[0]
    quote, _ = _verify(Attribution("", named, named.pins, False), words, sources)
    return quote if quote and quote.pins == named.pins else None


# --- What is still missing? ----------------------------------------------------------


def is_source(authority: str, source: Excerpt) -> bool:
    """Is this the authority named, by citation, appendix, catalog slug or title?"""
    if cites := find_citations(authority):
        if authority != str(cites[0]):  # "12 CFR Part 1006, Appendix B"
            return bool(re.match(rf"{re.escape(authority)}(?!\w)", source.name, re.IGNORECASE))
        return _agrees(cites[0], source)
    file = Path(source.path)
    slug = _doc(file).lower()
    if re.sub(r"\W+", "_", authority.lower()) == slug:
        return True
    words = set(re.findall(r"[a-z0-9]+", re.sub(r"[-./]", "", authority.lower()))) - {"the", "and", "of", "act"}
    if source.kind in ("CFR", "part"):  # "FDCPA" names a statute, so it never matches Regulation F
        letter = re.match(r"reg(?:ulation)?\.?\s+([a-z]{1,2})\b", authority, re.IGNORECASE)
        return bool(letter) and f"_reg_{letter[1].lower()}_" in slug + "_"
    if source.kind == "U.S.C.":
        return slug.partition("_usc_")[2] in words
    named = [t for t in slug.split("_") if t != "and"]
    known = {*named, *file.stem.lower().split("_")}
    in_slug = len(words) > 1 and all(any(w == t or (len(t) > 2 and w.startswith(t)) for t in known) for w in words)
    return bool(source.kind) and (in_slug or all(any(w.startswith(t) for w in words) for t in named))


def supplies(authority: str, source: Excerpt) -> bool:
    """Does this excerpt hold the authority, down to the start of the paragraph it names?"""
    cites = find_citations(authority)
    pins = cites[0].pins if cites else ()
    held = not pins or any(at >= 0 and path[: len(pins)] == pins for at, path in _outline(source))
    return held and is_source(authority, source)


def coverage(required: list[dict[str, Any]], sources: list[Excerpt], quotes: list[Quote]) -> list[dict[str, Any]]:
    """Give each required authority a status from what was supplied and what survived checking."""
    checked = []
    for need in required:
        authority = need["authority"]
        cites = find_citations(authority)
        pins = cites[0].pins if cites else ()
        supplied = any(supplies(authority, source) for source in sources)
        quoted = any(
            is_source(authority, q.source) and any(path[: len(pins)] == pins for path in q.paths) for q in quotes
        )
        if quoted:
            status, reason = "QUOTED", ""
        elif supplied:
            status, reason = NOT_QUOTED, "retrieved, but no exact quotation was confirmed"
        elif "in_corpus" not in need:  # reported by a Scout
            status, reason = SOURCE_NOT_FOUND, "not among the sources retrieved"
        elif need["in_corpus"]:
            status, reason = SOURCE_NOT_FOUND, "in the source library, but not retrieved"
        else:
            status = SOURCE_NOT_FOUND
            reason = "not in the source library" if cites else "no source by this name in the source library"
        checked.append({**need, "supplied": supplied, "status": status, "reason": reason})
    return checked


def coverage_note(checked: list[dict[str, Any]]) -> str:
    """State the gaps inside the evidence, so every later stage reads the same list."""
    gaps = [f"{n['status']}: {n['authority']} — {n['reason']}" for n in checked if n["status"] != "QUOTED"]
    if not gaps:
        return ""
    return (
        "Source gaps (authorities this question needs that have no confirmed text below; "
        "nothing here shows what they say, and no other source stands in for them):\n" + "\n".join(gaps)
    )


# --- Does the memo stay within the evidence? -----------------------------------------


def with_provenance(block: str, quote: Quote) -> str:
    """Keep verified child pins and comment numbers attached to their packed quotation."""
    src = quote.source
    if src.kind in legal_lint.OUTLINE:
        paths = dict.fromkeys(path for path in quote.paths if path and "?" not in path and path != quote.pins)
        if paths:
            pins = [src.name + "".join(f"({n})" for n in path) for path in paths]
            return block + "\nQuoted paragraphs: " + "; ".join(pins)
    if src.kind == "part" and "Supplement I " in src.name:
        rule = re.match(r"(?:Paragraph )?(\d+(?:\(\w+\))+)", src.heading)
        numbers = re.findall(r"(?m)^(\d+)\.\s", src.text[:quote.end])
        before = re.findall(r"(?m)^(\d+)\.\s", src.text[:quote.start + 4])
        if rule and before and numbers and before[-1] == numbers[-1]:
            return block + f"\nQuoted comment: {src.title} CFR {src.section}.{rule[1]}-{before[-1]}"
    return block


def _read_evidence(evidence: str) -> tuple[list[Citation], list[Citation]]:
    """List the provisions an evidence packet quotes or reports missing."""
    named = [(authority, find_citations(authority)) for _, authority, _ in COVERAGE_RE.findall(evidence)]
    gaps = [cites[0] for authority, cites in named if cites and authority == str(cites[0])]
    # Section headings are sent only to explain "this subpart"; they show no rule text.
    body = re.sub(r"(?m)^CFR citation headings \(.*(?:\n.+)*", "", COVERAGE_RE.sub("", evidence))
    quoted: list[Citation] = []
    for line in body.splitlines():
        cites = find_citations(line)
        if line.startswith("Quoted paragraphs: "):
            quoted.extend(cites)
        elif cites and cites[0].start == 0:
            quoted.append(cites[0])
    return quoted, gaps


def _untagged(line: str, gaps: list[Citation]) -> list[Citation]:
    """Citations in a memo line without an [UNVERIFIED tag. One tag covers a list."""
    cites = find_citations(line)
    for gap in gaps:
        if gap.kind == "U.S.C.":  # a missing "15 U.S.C. § 1692c" may be cited as "FDCPA § 1692c"
            bare = rf"(?:§+|\bsections?)\s*{re.escape(gap.section)}(?![\w.-])({legal_lint.PINS})"
            for m in re.finditer(bare, line, re.IGNORECASE):
                if not any(c.start < m.end() and m.start() < c.end for c in cites):
                    cites.append(gap._replace(pins=pin_tokens(m[1]), text=m[0], start=m.start(), end=m.end()))
    return legal_lint.untagged_citations(line, cites)


def unsupported_citations(memo: str, evidence: str) -> list[dict[str, Any]]:
    """Find untagged citations without a quotation from that authority.

    A real provision still fails here if the Drafter was never shown it.
    """
    quoted, gaps = _read_evidence(evidence)

    def problem(cite: Citation, line: str) -> str:
        if not cite.title:  # "§ 1006.6(b)" after a full citation
            titles = {c.title for c in quoted if c.section.lower() == cite.section.lower()}
            cite = cite._replace(title=titles.pop()) if len(titles) == 1 else cite
        if any(gap.covers(cite) for gap in gaps):
            return "the evidence reports this source as missing"
        comment = re.match(r"[, ]+comment\s+(\d+(?:\(\w+\))*)-(\d+)\b", line[cite.end:], re.IGNORECASE)
        if comment:
            part = cite.section.split(".")[0]
            number = cite.section.split(".")[-1] + "".join(f"({n})" for n in cite.pins)
            label = f"Quoted comment: {cite.title} CFR {part}.{comment[1]}-{comment[2]}"
            return "" if number == comment[1] and label in evidence.splitlines() else "comment not in evidence"
        if any(cite.covers(q) for q in quoted):
            return ""
        return "not in the supplied evidence"

    return [
        {"line": n, "citation": cite.text, "reason": reason}
        for n, line in enumerate(memo.splitlines(), start=1)
        for cite in reversed(_untagged(line, gaps))
        if (reason := problem(cite, line))
    ]


def mark_unverified(memo: str, evidence: str, flagged: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Tag each flagged citation where it stands, so the memo never passes it off as checked."""
    gaps = _read_evidence(evidence)[1]
    wanted = {(item["line"], item["citation"]) for item in flagged}
    marked = []
    lines = memo.splitlines(keepends=True)
    for n, line in enumerate(lines, start=1):
        for cite in _untagged(line, gaps):  # last first, so earlier positions stay valid
            if (n, cite.text) in wanted:
                line = f"{line[: cite.end]} {UNVERIFIED}{line[cite.end :]}"
                marked.append(cite.text)
        lines[n - 1] = line
    return "".join(lines), list(dict.fromkeys(marked))


def disclose_gaps(memo: str, evidence: str) -> tuple[str, list[str]]:
    """Add each source gap that the memo does not itself flag as unverified."""
    flagged = [line for line in memo.splitlines() if "[unverified" in line.lower()]
    added = {}
    for _, authority, reason in COVERAGE_RE.findall(evidence):
        # A parent section, another appendix, or another tag on this line does not disclose this gap.
        pattern = rf"(?<!\w){re.escape(authority)}[\s*.,:;)]*\[unverified\b"
        disclosed = any(re.search(pattern, line, re.IGNORECASE) for line in flagged)
        if not disclosed:
            added[authority] = f"- {authority} {UNVERIFIED}: {reason}. This memo does not establish what it says."
    if added:
        memo = memo.rstrip() + "\n\n## Sources Not Verified\n\n" + "\n".join(added.values()) + "\n"
    return memo, list(added)
