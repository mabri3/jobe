#!/usr/bin/env python3
"""Hierarchical authority schema, builder, validator, and exact-boundary lookup API.

Covers all 23 primary collections (21 CFR collections across 5 titles + 2 USC
collections) plus exam manuals and internal policies. Enforces:
  - Exact (title, part, section, paragraph_path) identities (no prefix bleed)
  - Hierarchy-aware top-level subsection extraction ((a)..(z), (aa)..(zz))
    immune to nested Roman-numeral collisions ((i), (ii), (iv), (v), (x))
  - Linked official interpretations (Supplement I, Reg CC Appendix E & F)
    with independent commentary-expectation verification
  - Applicable subpart local definitions (term-matched) and prerequisite scopes
  - Multi-section budget-aware bounded 1-hop cross-reference expansion
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Any

HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
CFR_DIR_RE = re.compile(r"^(\d+)_cfr_(\d+)(?:_(\d+))?")
USC_DIR_RE = re.compile(r"^(\d+)_usc_([a-z0-9_]+)$")
CFR_SEC_HEAD_RE = re.compile(r"^§\s*(\d+\.\d+[A-Za-z0-9-]*)\b")
USC_SEC_HEAD_RE = re.compile(r"^§\s*(\d+[A-Za-z0-9–-]+)\b")
SUPP_SEC_HEAD_RE = re.compile(
    r"^(?:[IVXLC]+\.\s+)?(?:Section|§)\s*(\d+\.\d+[A-Za-z0-9-]*)(?=[^0-9A-Za-z]|$)",
    re.IGNORECASE,
)
ANY_MARKER_RE = re.compile(r"^(?:##\s*)?\(([a-z]{1,4}|[0-9]+|[A-Z]{1,2})\)\s+(.*)$")
ROMAN_TOKENS = frozenset({
    "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x",
    "xi", "xii", "xiii", "xiv", "xv",
})
DEF_HEAD_RE = re.compile(r"\bdefinitions?\b", re.IGNORECASE)
PREREQ_HEAD_RE = re.compile(
    r"\b(scope|coverage|applicability|conditions|general\s+rule)\b",
    re.IGNORECASE,
)
AUTH_PURPOSE_RE = re.compile(r"\bauthority,\s*(?:purpose|scope)\b", re.IGNORECASE)
DEF_TERM_RE = re.compile(
    r"^(?:##\s*)?\([a-z]{1,2}\)\s+(?:\*([^*\n]{2,60})\*|\"([^\"]{2,60})\"|“([^”]{2,60})”|([A-Z][^.\n]{1,50})\.)",
)

# Cross-reference extractors for multi-section 1-hop expansion & question citations
CFR_XREF_RE = re.compile(
    r"(?:(\d+)\s+C\.?\s?F\.?\s?R\.?\s+)?(?:§§?|sections?)\s*(\d+\.\d+[A-Za-z0-9-]*)",
    re.IGNORECASE,
)
USC_XREF_RE = re.compile(
    r"(\d+)\s+U\.?S\.?C\.?\s*§?\s*(\d+[A-Za-z0-9–-]+)",
    re.IGNORECASE,
)
EXPLICIT_AUTH_ID_RE = re.compile(r"\b(\d{1,2}(?:cfr|usc):\d+(?:\.\d+)?[A-Za-z0-9-]*)\b", re.IGNORECASE)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm_sec(sec: str) -> str:
    return sec.replace("–", "-").replace("—", "-").strip()


def _is_commentary_file(doc_name: str, rel_name: str) -> str | None:
    """Return commentary kind ('supp-i', 'appendix-e', 'appendix-f') or None."""
    low = rel_name.lower()
    if "supplement_i_" in low or "supplement_i." in low:
        return "supp-i"
    if doc_name.startswith("12_cfr_229_") and "appendix_e_" in low:
        return "appendix-e"
    if doc_name.startswith("12_cfr_229_") and "appendix_f_" in low:
        return "appendix-f"
    return None


def _parse_collection_meta(bucket: str, doc_name: str) -> tuple[str, str, str]:
    """Return (source_type, title, part) for a corpus collection."""
    if bucket == "exam_manuals":
        return ("exam_manual", "", doc_name)
    if bucket == "internal":
        return ("internal_policy", "", doc_name)
    m = CFR_DIR_RE.match(doc_name)
    if m:
        return ("regulation", m.group(1), m.group(2))
    m = USC_DIR_RE.match(doc_name)
    if m:
        return ("statute", m.group(1), m.group(2))
    return ("regulation", "", doc_name)


def _extract_top_subsections(
    lines: list[str],
    sec_start_idx: int,
    sec_end_idx: int,
) -> list[tuple[str, int, int, str]]:
    """Hierarchy-aware extraction of top-level (a)..(z) and (aa)..(zz) subsections.

    Tracks paragraph nesting state (top-level vs. numeric subparagraphs vs.
    Roman numerals) and performs forward lookahead so nested Roman numerals
    ((i), (ii), (iv), (v), (x)) are never promoted to top-level subsections
    and never swallow intervening letters (e.g., § 1026.13(g)(4)(i) before (h)).
    """
    # Step 1: Collect all marker lines in this section with token and remainder
    raw_markers: list[tuple[int, str, str]] = []
    for i in range(sec_start_idx, sec_end_idx):
        m = ANY_MARKER_RE.match(lines[i].strip())
        if m:
            raw_markers.append((i, m.group(1), m.group(2).strip()))

    def _has_later_token(from_pos: int, target: str) -> bool:
        return any(tok == target for _, tok, _ in raw_markers[from_pos + 1 :])

    markers: list[tuple[str, int]] = []
    last_single_ord = ord("a") - 1
    seen_z = False
    last_double_ord = ord("a") - 1
    prev_tok = ""
    prev_kind = "none"  # "top" | "num" | "roman" | "upper" | "none"

    for pos, (line_idx, tok, rest) in enumerate(raw_markers):
        next_tok = raw_markers[pos + 1][1] if pos + 1 < len(raw_markers) else ""

        if tok.isdigit():
            prev_tok, prev_kind = tok, "num"
            continue
        if tok.isupper():
            prev_tok, prev_kind = tok, "upper"
            continue

        # Multi-character lowercase: either Roman numeral or double-letter (aa)..(zz)
        if len(tok) >= 2:
            if seen_z and len(tok) == 2 and tok[0] == tok[1]:
                d_ord = ord(tok[0])
                expected_d = last_double_ord + 1
                if d_ord == expected_d or (
                    d_ord > expected_d and not _has_later_token(pos, chr(expected_d) * 2)
                ):
                    last_double_ord = d_ord
                    markers.append((f"({tok})", line_idx))
                    prev_tok, prev_kind = tok, "top"
                    continue
            if tok in ROMAN_TOKENS:
                prev_tok, prev_kind = tok, "roman"
            continue

        # Single lowercase letter (a..z)
        if seen_z:
            if tok in ("i", "v", "x"):
                prev_tok, prev_kind = tok, "roman"
            continue

        ch_ord = ord(tok)
        expected_ord = last_single_ord + 1
        if ch_ord <= last_single_ord:
            if tok in ("i", "v", "x"):
                prev_tok, prev_kind = tok, "roman"
            continue

        # Forward lookahead: NEVER skip over a letter that actually appears later
        if ch_ord > expected_ord and _has_later_token(pos, chr(expected_ord)):
            if tok in ("i", "v", "x"):
                prev_tok, prev_kind = tok, "roman"
            continue

        def _next_lower_token(from_pos: int) -> str:
            for _, nt, _ in raw_markers[from_pos + 1 :]:
                if nt.islower():
                    return nt
            return ""

        def _prev_lower_token(from_pos: int) -> str:
            for _, pt, _ in reversed(raw_markers[:from_pos]):
                if pt.islower():
                    return pt
            return ""

        # Roman-numeral context guards for (i), (v), (x) (skipping nested (A)/(B) and digits)
        next_lower = _next_lower_token(pos)
        prev_lower = _prev_lower_token(pos)
        if tok == "i":
            if next_tok == "ii" or next_lower == "ii":
                prev_tok, prev_kind = tok, "roman"
                continue
            if prev_kind == "num" and _has_later_token(pos, "i"):
                prev_tok, prev_kind = tok, "roman"
                continue
            if ch_ord > expected_ord:
                prev_tok, prev_kind = tok, "roman"
                continue
        elif tok == "v":
            if prev_tok == "iv" or prev_lower == "iv" or next_tok == "vi" or next_lower == "vi" or ch_ord > expected_ord:
                prev_tok, prev_kind = tok, "roman"
                continue
        elif tok == "x":
            if prev_tok == "ix" or prev_lower == "ix" or next_tok == "xi" or next_lower == "xi" or ch_ord > expected_ord:
                prev_tok, prev_kind = tok, "roman"
                continue

        # Accept as top-level subsection
        last_single_ord = ch_ord
        if tok == "z":
            seen_z = True
        markers.append((f"({tok})", line_idx))
        prev_tok, prev_kind = tok, "top"

    results: list[tuple[str, int, int, str]] = []
    for idx, (label, start_i) in enumerate(markers):
        end_i = markers[idx + 1][1] if idx + 1 < len(markers) else sec_end_idx
        body = "\n".join(lines[start_i:end_i]).strip()
        if body:
            results.append((label, start_i + 1, end_i, body))
    return results


def _parse_cfr_primary_file(
    md_path: Path, rel_path: str, title: str, part: str
) -> list[dict[str, object]]:
    lines = md_path.read_text(encoding="utf-8", errors="replace").splitlines()
    sec_starts: list[tuple[str, str, int]] = []
    for idx, line in enumerate(lines):
        hm = HEADING_RE.match(line)
        if not hm:
            continue
        heading = hm.group(2).strip()
        sm = CFR_SEC_HEAD_RE.match(heading)
        if sm:
            sec_starts.append((_norm_sec(sm.group(1)), heading, idx))

    rows: list[dict[str, object]] = []
    for i, (sec, heading, start_idx) in enumerate(sec_starts):
        end_idx = sec_starts[i + 1][2] if i + 1 < len(sec_starts) else len(lines)
        body = "\n".join(lines[start_idx:end_idx]).strip()
        if not body:
            continue
        auth_id = f"{title}cfr:{sec}"
        is_def = 1 if DEF_HEAD_RE.search(heading) else 0
        is_prereq = 1 if (PREREQ_HEAD_RE.search(heading) and not AUTH_PURPOSE_RE.search(heading)) else 0
        rows.append({
            "authority_id": auth_id,
            "source_type": "regulation",
            "title": title,
            "part": part,
            "section": sec,
            "paragraph_path": "",
            "parent_id": None,
            "interpretation_of_id": None,
            "heading": heading,
            "document_path": rel_path,
            "start_line": start_idx + 1,
            "end_line": end_idx,
            "effective_date": None,
            "source_hash": _sha256(body),
            "is_local_definition": is_def,
            "is_prerequisite_scope": is_prereq,
            "body": body,
        })
        for label, s_line, e_line, sub_body in _extract_top_subsections(lines, start_idx + 1, end_idx):
            first_line = sub_body.splitlines()[0][:140]
            rows.append({
                "authority_id": f"{auth_id}{label}",
                "source_type": "regulation",
                "title": title,
                "part": part,
                "section": sec,
                "paragraph_path": label,
                "parent_id": auth_id,
                "interpretation_of_id": None,
                "heading": f"{heading} {label}",
                "document_path": rel_path,
                "start_line": s_line,
                "end_line": e_line,
                "effective_date": None,
                "source_hash": _sha256(sub_body),
                "is_local_definition": 1 if (is_def or DEF_HEAD_RE.search(first_line)) else 0,
                "is_prerequisite_scope": 1 if (is_prereq or PREREQ_HEAD_RE.search(first_line)) else 0,
                "body": sub_body,
            })
    return rows


def _parse_usc_file(
    md_path: Path, rel_path: str, title: str, part: str
) -> list[dict[str, object]]:
    lines = md_path.read_text(encoding="utf-8", errors="replace").splitlines()
    sec = ""
    heading = md_path.stem
    sec_start_idx = 0
    for idx, line in enumerate(lines):
        hm = HEADING_RE.match(line)
        if not hm:
            continue
        htext = hm.group(2).strip()
        sm = USC_SEC_HEAD_RE.match(htext)
        if sm:
            sec = _norm_sec(sm.group(1))
            heading = htext
            sec_start_idx = idx
            break
    if not sec:
        m = re.search(r"_(\d+[A-Za-z0-9-]+)$", md_path.stem)
        sec = _norm_sec(m.group(1)) if m else md_path.stem

    body = "\n".join(lines[sec_start_idx:]).strip()
    if not body:
        return []
    auth_id = f"{title}usc:{sec}"
    is_def = 1 if DEF_HEAD_RE.search(heading) else 0
    is_prereq = 1 if (PREREQ_HEAD_RE.search(heading) and not AUTH_PURPOSE_RE.search(heading)) else 0
    rows: list[dict[str, object]] = [{
        "authority_id": auth_id,
        "source_type": "statute",
        "title": title,
        "part": part,
        "section": sec,
        "paragraph_path": "",
        "parent_id": None,
        "interpretation_of_id": None,
        "heading": heading,
        "document_path": rel_path,
        "start_line": sec_start_idx + 1,
        "end_line": len(lines),
        "effective_date": None,
        "source_hash": _sha256(body),
        "is_local_definition": is_def,
        "is_prerequisite_scope": is_prereq,
        "body": body,
    }]
    for label, s_line, e_line, sub_body in _extract_top_subsections(lines, sec_start_idx + 1, len(lines)):
        first_line = sub_body.splitlines()[0][:140]
        rows.append({
            "authority_id": f"{auth_id}{label}",
            "source_type": "statute",
            "title": title,
            "part": part,
            "section": sec,
            "paragraph_path": label,
            "parent_id": auth_id,
            "interpretation_of_id": None,
            "heading": f"{heading} {label}",
            "document_path": rel_path,
            "start_line": s_line,
            "end_line": e_line,
            "effective_date": None,
            "source_hash": _sha256(sub_body),
            "is_local_definition": 1 if (is_def or DEF_HEAD_RE.search(first_line)) else 0,
            "is_prerequisite_scope": 1 if (is_prereq or PREREQ_HEAD_RE.search(first_line)) else 0,
            "body": sub_body,
        })
    return rows


def _parse_commentary_file(
    md_path: Path, rel_path: str, title: str, part: str, kind: str
) -> list[dict[str, object]]:
    lines = md_path.read_text(encoding="utf-8", errors="replace").splitlines()
    rows: list[dict[str, object]] = []

    if kind == "appendix-f":
        body = "\n".join(lines).strip()
        if body:
            rows.append({
                "authority_id": f"{title}cfr:{part}#appendix-f",
                "source_type": "official_interpretation",
                "title": title,
                "part": part,
                "section": part,
                "paragraph_path": "appendix-f",
                "parent_id": None,
                "interpretation_of_id": f"{title}cfr:{part}",
                "heading": f"Appendix F to Part {part}—Official Board Interpretations; Preemption Determinations",
                "document_path": rel_path,
                "start_line": 1,
                "end_line": len(lines),
                "effective_date": None,
                "source_hash": _sha256(body),
                "is_local_definition": 0,
                "is_prerequisite_scope": 0,
                "body": body,
            })
        return rows

    sec_starts: list[tuple[str, str, int]] = []
    for idx, line in enumerate(lines):
        hm = HEADING_RE.match(line)
        if not hm:
            continue
        heading = hm.group(2).strip()
        sm = SUPP_SEC_HEAD_RE.match(heading)
        if sm:
            sec_starts.append((_norm_sec(sm.group(1)), heading, idx))

    seen_sec_ids: dict[str, int] = {}
    for i, (sec, heading, start_idx) in enumerate(sec_starts):
        end_idx = sec_starts[i + 1][2] if i + 1 < len(sec_starts) else len(lines)
        body = "\n".join(lines[start_idx:end_idx]).strip()
        if not body:
            continue
        base_id = f"{title}cfr:{sec}#{kind}"
        count = seen_sec_ids.get(base_id, 0)
        seen_sec_ids[base_id] = count + 1
        auth_id = base_id if count == 0 else f"{base_id}:{count}"
        target_primary = f"{title}cfr:{sec}"
        rows.append({
            "authority_id": auth_id,
            "source_type": "official_interpretation",
            "title": title,
            "part": part,
            "section": sec,
            "paragraph_path": kind,
            "parent_id": None,
            "interpretation_of_id": target_primary,
            "heading": heading,
            "document_path": rel_path,
            "start_line": start_idx + 1,
            "end_line": end_idx,
            "effective_date": None,
            "source_hash": _sha256(body),
            "is_local_definition": 1 if DEF_HEAD_RE.search(heading) else 0,
            "is_prerequisite_scope": 0,
            "body": body,
        })
    return rows


def _parse_manual_file(
    md_path: Path, rel_path: str, source_type: str, doc_name: str
) -> list[dict[str, object]]:
    lines = md_path.read_text(encoding="utf-8", errors="replace").splitlines()
    body = "\n".join(lines).strip()
    if not body:
        return []
    first_heading = next(
        (HEADING_RE.match(l).group(2).strip() for l in lines if HEADING_RE.match(l)),
        md_path.stem,
    )
    prefix = "manual" if source_type == "exam_manual" else "internal"
    auth_id = f"{prefix}:{doc_name}/{md_path.stem}"
    return [{
        "authority_id": auth_id,
        "source_type": source_type,
        "title": "",
        "part": doc_name,
        "section": md_path.stem,
        "paragraph_path": "",
        "parent_id": None,
        "interpretation_of_id": None,
        "heading": first_heading,
        "document_path": rel_path,
        "start_line": 1,
        "end_line": len(lines),
        "effective_date": None,
        "source_hash": _sha256(body),
        "is_local_definition": 0,
        "is_prerequisite_scope": 0,
        "body": body,
    }]


def create_authorities_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE authorities (
            authority_id          TEXT PRIMARY KEY,
            source_type           TEXT NOT NULL,
            title                 TEXT NOT NULL,
            part                  TEXT NOT NULL,
            section               TEXT NOT NULL,
            paragraph_path        TEXT NOT NULL,
            parent_id             TEXT,
            interpretation_of_id  TEXT,
            heading               TEXT NOT NULL,
            document_path         TEXT NOT NULL,
            start_line            INTEGER NOT NULL,
            end_line              INTEGER NOT NULL,
            effective_date        TEXT,
            source_hash           TEXT NOT NULL,
            is_local_definition   INTEGER NOT NULL DEFAULT 0,
            is_prerequisite_scope INTEGER NOT NULL DEFAULT 0,
            body                  TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX idx_auth_lookup ON authorities (source_type, title, part, section, paragraph_path)"
    )
    conn.execute("CREATE INDEX idx_auth_interp ON authorities (interpretation_of_id)")
    conn.execute("CREATE INDEX idx_auth_parent ON authorities (parent_id)")
    conn.execute("CREATE INDEX idx_auth_defs ON authorities (title, part, is_local_definition)")
    conn.execute("CREATE INDEX idx_auth_sec ON authorities (section, paragraph_path)")


def build_authorities_table(
    conn: sqlite3.Connection,
    corpus_dir: Path,
    files: list[tuple[str, Path]],
) -> int:
    create_authorities_schema(conn)
    rows: list[dict[str, object]] = []
    seen_ids: set[str] = set()

    for bucket, md_path in files:
        rel_path = str(md_path.relative_to(corpus_dir.parent))
        doc_name = md_path.parent.name if md_path.parent.name != bucket else md_path.stem
        source_type, title, part = _parse_collection_meta(bucket, doc_name)

        if bucket in ("exam_manuals", "internal"):
            extracted = _parse_manual_file(md_path, rel_path, source_type, doc_name)
        elif source_type == "statute":
            extracted = _parse_usc_file(md_path, rel_path, title, part)
        else:
            commentary_kind = _is_commentary_file(doc_name, md_path.name)
            if commentary_kind:
                extracted = _parse_commentary_file(md_path, rel_path, title, part, commentary_kind)
            else:
                extracted = _parse_cfr_primary_file(md_path, rel_path, title, part)

        for r in extracted:
            aid = str(r["authority_id"])
            if aid in seen_ids:
                suffix = 2
                while f"{aid}#{suffix}" in seen_ids:
                    suffix += 1
                aid = f"{aid}#{suffix}"
                r["authority_id"] = aid
            seen_ids.add(aid)
            rows.append(r)

    conn.executemany(
        """
        INSERT INTO authorities (
            authority_id, source_type, title, part, section, paragraph_path,
            parent_id, interpretation_of_id, heading, document_path,
            start_line, end_line, effective_date, source_hash,
            is_local_definition, is_prerequisite_scope, body
        ) VALUES (
            :authority_id, :source_type, :title, :part, :section, :paragraph_path,
            :parent_id, :interpretation_of_id, :heading, :document_path,
            :start_line, :end_line, :effective_date, :source_hash,
            :is_local_definition, :is_prerequisite_scope, :body
        )
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def resolve_authority(
    conn: sqlite3.Connection,
    section: str,
    title: str | None = None,
    paragraph_path: str = "",
    source_type: str | None = None,
) -> list[dict[str, object]]:
    """Exact-boundary lookup for primary authorities (zero prefix bleed)."""
    sec = _norm_sec(section)
    where = ["section = ?", "paragraph_path = ?"]
    params: list[object] = [sec, paragraph_path]
    if title is not None:
        where.append("title = ?")
        params.append(str(title))
    if source_type is not None:
        where.append("source_type = ?")
        params.append(source_type)
    else:
        where.append("source_type IN ('statute', 'regulation')")

    cur = conn.execute(
        f"""
        SELECT authority_id, source_type, title, part, section, paragraph_path,
               heading, document_path, start_line, end_line,
               is_local_definition, is_prerequisite_scope, body
        FROM authorities
        WHERE {' AND '.join(where)}
        ORDER BY title, authority_id
        """,
        params,
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _sec_sort_key(sec: str) -> tuple[int, float, str]:
    """Sort section numbers numerically (e.g. 1005.2 before 1005.30)."""
    m = re.match(r"^(\d+)\.(\d+)", sec)
    if m:
        return (int(m.group(1)), float(m.group(2)), sec)
    m2 = re.match(r"^(\d+)", sec)
    if m2:
        return (int(m2.group(1)), 0.0, sec)
    return (999999, 0.0, sec)


def _select_applicable_definitions(
    conn: sqlite3.Connection,
    primary: dict[str, Any],
    root_id: str,
) -> list[dict[str, Any]]:
    """Select applicable local definitions (same subpart or part-general definitions),
    narrowed to subsections whose defined term actually appears in the primary text.
    """
    cur = conn.execute(
        """
        SELECT authority_id, section, heading, document_path, start_line, end_line, body
        FROM authorities
        WHERE source_type IN ('statute', 'regulation')
          AND title = ? AND part = ? AND paragraph_path = '' AND is_local_definition = 1
          AND authority_id != ?
        """,
        (primary["title"], primary["part"], root_id),
    )
    cols = [d[0] for d in cur.description]
    all_defs = [dict(zip(cols, r)) for r in cur.fetchall()]
    if not all_defs:
        return []

    all_defs.sort(key=lambda d: _sec_sort_key(str(d["section"])))
    primary_doc = str(primary["document_path"])
    # Applicable = same subpart file OR the earliest (part-general) definitions section
    earliest_id = all_defs[0]["authority_id"]
    applicable_secs = [
        d for d in all_defs
        if str(d["document_path"]) == primary_doc or d["authority_id"] == earliest_id
    ]

    # Narrow large definition sections to subsections whose defined term appears in primary body
    primary_low = str(primary["body"]).lower()
    result: list[dict[str, Any]] = []
    for def_sec in applicable_secs:
        if len(str(def_sec["body"])) <= 2500:
            result.append(def_sec)
            continue
        sub_cur = conn.execute(
            """
            SELECT authority_id, section, heading, document_path, start_line, end_line, body
            FROM authorities
            WHERE parent_id = ?
            ORDER BY start_line
            """,
            (def_sec["authority_id"],),
        )
        scols = [d[0] for d in sub_cur.description]
        subs = [dict(zip(scols, r)) for r in sub_cur.fetchall()]
        if not subs:
            result.append(def_sec)
            continue
        matched_subs: list[dict[str, Any]] = []
        for sub in subs:
            first_line = str(sub["body"]).splitlines()[0]
            tm = DEF_TERM_RE.match(first_line.strip())
            if not tm:
                continue
            term = next((g for g in tm.groups() if g), "").strip().lower()
            term = re.sub(r"\s+means\b.*", "", term).strip(" .,:;")
            if len(term) >= 3 and term in primary_low:
                matched_subs.append(sub)
        if matched_subs:
            result.extend(matched_subs)
        else:
            # Keep the section only if no subsections matched terms (rare)
            result.append(def_sec)
    return result


def load_authority_bundle(
    conn: sqlite3.Connection,
    authority_id: str,
) -> dict[str, Any] | None:
    """Load primary authority + linked official interpretations + applicable definitions & scope."""
    cur = conn.execute(
        """
        SELECT authority_id, source_type, title, part, section, paragraph_path,
               parent_id, heading, document_path, start_line, end_line,
               is_local_definition, is_prerequisite_scope, body
        FROM authorities
        WHERE authority_id = ?
        """,
        (authority_id,),
    )
    row = cur.fetchone()
    if not row:
        return None
    cols = [d[0] for d in cur.description]
    primary = dict(zip(cols, row))
    root_id = str(primary["parent_id"] or primary["authority_id"])

    # Linked section-level interpretations (Supplement I, Appendix E) + part-level (Appendix F)
    part_target = f"{primary['title']}cfr:{primary['part']}"
    interp_cur = conn.execute(
        """
        SELECT authority_id, heading, document_path, start_line, end_line, body
        FROM authorities
        WHERE source_type = 'official_interpretation'
          AND (interpretation_of_id = ? OR interpretation_of_id = ?)
        ORDER BY authority_id
        """,
        (root_id, part_target),
    )
    icols = [d[0] for d in interp_cur.description]
    interpretations = [dict(zip(icols, r)) for r in interp_cur.fetchall()]

    # Independent commentary-expectation check (does NOT depend on interpretation_of_id!)
    part_has_commentary = bool(
        conn.execute(
            """
            SELECT 1 FROM authorities
            WHERE source_type = 'official_interpretation'
              AND title = ? AND part = ?
            LIMIT 1
            """,
            (primary["title"], primary["part"]),
        ).fetchone()
    )
    section_commentary_expected = bool(
        conn.execute(
            """
            SELECT 1 FROM authorities
            WHERE source_type = 'official_interpretation'
              AND title = ? AND part = ?
              AND (section = ? OR paragraph_path = 'appendix-f')
            LIMIT 1
            """,
            (primary["title"], primary["part"], primary["section"]),
        ).fetchone()
    )

    local_defs = _select_applicable_definitions(conn, primary, root_id)

    # Applicable prerequisite scope rows in the SAME subpart file:
    # attach only if explicitly referenced by primary text or concise (<= 3,000 chars)
    prereq_cur = conn.execute(
        """
        SELECT authority_id, section, heading, document_path, start_line, end_line, body
        FROM authorities
        WHERE source_type IN ('statute', 'regulation')
          AND title = ? AND part = ? AND document_path = ?
          AND paragraph_path = '' AND is_prerequisite_scope = 1
          AND is_local_definition = 0 AND authority_id != ?
        ORDER BY authority_id
        LIMIT 2
        """,
        (primary["title"], primary["part"], primary["document_path"], root_id),
    )
    pcols = [d[0] for d in prereq_cur.description]
    raw_prereqs = [dict(zip(pcols, r)) for r in prereq_cur.fetchall()]
    primary_body_str = str(primary["body"])
    prereq_scopes = [
        p for p in raw_prereqs
        if not AUTH_PURPOSE_RE.search(str(p["heading"]))
        and (str(p["section"]) in primary_body_str or len(str(p["body"])) <= 3000)
    ][:1]

    return {
        "primary": primary,
        "interpretations": interpretations,
        "has_commentary": len(interpretations) > 0,
        "part_has_commentary": part_has_commentary,
        "commentary_expected": section_commentary_expected,
        "local_definitions": local_defs,
        "prerequisite_scopes": prereq_scopes,
    }


def find_missing_question_citations(conn: sqlite3.Connection, question: str) -> list[str]:
    """Detect explicit CFR/USC citations in the client question that do not exist in SQLite."""
    missing: list[str] = []
    seen: set[str] = set()

    for m in EXPLICIT_AUTH_ID_RE.finditer(question):
        aid = m.group(1).lower()
        if aid in seen:
            continue
        seen.add(aid)
        if not conn.execute("SELECT 1 FROM authorities WHERE authority_id = ?", (aid,)).fetchone():
            missing.append(aid)

    for m in CFR_XREF_RE.finditer(question):
        title = m.group(1)
        sec = _norm_sec(m.group(2))
        key = f"{title}cfr:{sec}" if title else f"cfr:{sec}"
        if key in seen:
            continue
        seen.add(key)
        hits = resolve_authority(conn, sec, title=title, source_type="regulation")
        if not hits:
            missing.append(key)

    for m in USC_XREF_RE.finditer(question):
        title = m.group(1)
        sec = _norm_sec(m.group(2))
        key = f"{title}usc:{sec}"
        if key in seen:
            continue
        seen.add(key)
        hits = resolve_authority(conn, sec, title=title, source_type="statute")
        if not hits:
            missing.append(key)

    return missing


HOP_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for",
    "from", "has", "have", "how", "if", "in", "into", "is", "it", "its", "may",
    "must", "not", "of", "on", "or", "our", "per", "re", "shall", "should",
    "that", "the", "their", "this", "to", "under", "we", "what", "when", "where",
    "which", "who", "will", "with", "within", "would", "section", "general",
    "rule", "rules", "requirements", "requirement", "consumer", "consumers",
    "financial", "institution", "institutions", "account", "accounts", "credit",
    "card", "issuer", "provider", "transfer", "transfers", "disclosure",
    "disclosures", "notice", "notices", "terms", "initial", "change", "changes",
})


def _hop_relevance_score(question_tokens: set[str], heading: str) -> int:
    if not question_tokens or not heading:
        return 0
    h_tokens = {
        tok for tok in re.findall(r"[a-z]{3,}", heading.lower())
        if tok not in HOP_STOPWORDS
    }
    if not h_tokens:
        return 0
    score = 0
    for ht in h_tokens:
        if ht in question_tokens:
            score += 2
        elif any(qt.startswith(ht[:5]) or ht.startswith(qt[:5]) for qt in question_tokens if len(qt) >= 5 and len(ht) >= 5):
            score += 1
    return score


REG_ABBREV_EXPANSIONS: dict[str, str] = {
    "apr": "annual percentage rate rates",
    "aprs": "annual percentage rate rates",
    "apy": "annual percentage yield yields",
    "eft": "electronic fund transfer transfers",
    "efts": "electronic fund transfer transfers",
    "atm": "automated teller machine",
    "sar": "suspicious activity report reports",
    "sars": "suspicious activity report reports",
    "ctr": "currency transaction report reports",
    "cip": "customer identification program",
    "aml": "anti money laundering",
    "msb": "money services business",
    "ach": "automated clearing house preauthorized",
    "cd": "certificate deposit",
    "fdic": "deposit insurance",
    "tila": "truth lending",
    "ecoa": "equal credit opportunity",
    "fcra": "fair credit reporting",
    "fdcpa": "debt collection",
}


def _expand_question_tokens(question: str) -> set[str]:
    raw_tokens = re.findall(r"[a-z]{2,}", (question or "").lower())
    expanded: set[str] = set()
    for tok in raw_tokens:
        if tok in REG_ABBREV_EXPANSIONS:
            for exp_tok in REG_ABBREV_EXPANSIONS[tok].split():
                if exp_tok not in HOP_STOPWORDS:
                    expanded.add(exp_tok)
        if len(tok) >= 3 and tok not in HOP_STOPWORDS:
            expanded.add(tok)
    return expanded


def hop_heading_relevance(question: str, heading: str) -> int:
    """Return lexical relevance score between a client question and an authority heading."""
    q_tokens = _expand_question_tokens(question)
    return _hop_relevance_score(q_tokens, heading)


def expand_one_hop_multi(
    conn: sqlite3.Connection,
    authority_ids: list[str],
    max_per_source: int = 2,
    *,
    max_packet_chars: int | None = None,
    question: str = "",
    max_hop_delta_chars: int | None = None,
    max_total_packet_chars: int | None = None,
) -> dict[str, Any]:
    """Run bounded, budget-aware 1-hop cross-reference expansion across EVERY selected authority.

    When `max_packet_chars` is set, computes deduplicated unique character cost of
    selected authorities first and only attaches 1-hop companions that fit within
    `max_packet_chars` (deferring oversized companions into `budget_deferred`).
    When `question` is supplied, ranks candidate cross-references by lexical overlap
    with the client's question; if `max_hop_delta_chars` is also set, question-relevant
    companions may use the incremental delta budget up to `max_total_packet_chars`.
    """
    visited: set[str] = set(authority_ids)
    added: list[str] = []
    budget_deferred: list[dict[str, Any]] = []
    seen_deferred: set[str] = set()
    unresolved: list[dict[str, str]] = []
    seen_unresolved: set[tuple[str, str]] = set()

    question_tokens = _expand_question_tokens(question)

    counted_ids: set[str] = set()
    used_chars = 0
    hop_delta_used = 0

    def _bundle_unique_delta(bundle: dict[str, Any]) -> tuple[int, set[str]]:
        delta = 0
        new_ids: set[str] = set()
        p = bundle["primary"]
        if p["authority_id"] not in counted_ids:
            delta += len(str(p["body"]))
            new_ids.add(str(p["authority_id"]))
        for coll_key in ("interpretations", "local_definitions", "prerequisite_scopes"):
            for item in bundle.get(coll_key) or []:
                iid = str(item["authority_id"])
                if iid not in counted_ids and iid not in new_ids:
                    delta += len(str(item["body"]))
                    new_ids.add(iid)
        return delta, new_ids

    if max_packet_chars is not None or max_hop_delta_chars is not None:
        for aid in authority_ids:
            b = load_authority_bundle(conn, aid)
            if b is not None:
                delta, new_ids = _bundle_unique_delta(b)
                used_chars += delta
                counted_ids.update(new_ids)

    def _try_add_hop(src_id: str, target_id: str, source_type: str, rel_score: int = 0) -> bool:
        nonlocal used_chars, hop_delta_used
        hit = conn.execute(
            "SELECT authority_id FROM authorities WHERE authority_id = ? AND source_type = ?",
            (target_id, source_type),
        ).fetchone()
        if not hit:
            key = (src_id, target_id)
            if key not in seen_unresolved:
                seen_unresolved.add(key)
                unresolved.append({"from": src_id, "reference": target_id})
            return False

        if max_packet_chars is not None or max_hop_delta_chars is not None:
            cand_bundle = load_authority_bundle(conn, target_id)
            if cand_bundle is None:
                return False
            delta, new_ids = _bundle_unique_delta(cand_bundle)
            fits_standard = max_packet_chars is None or (used_chars + delta <= max_packet_chars)
            fits_relevant_delta = (
                rel_score > 0
                and max_hop_delta_chars is not None
                and (hop_delta_used + delta <= max_hop_delta_chars)
                and (max_total_packet_chars is None or used_chars + delta <= max_total_packet_chars)
            )
            if not (fits_standard or fits_relevant_delta):
                if target_id not in seen_deferred:
                    seen_deferred.add(target_id)
                    budget_deferred.append({
                        "from": src_id,
                        "authority_id": target_id,
                        "delta_chars": delta,
                        "reason": "exceeds pre-slice packet budget",
                    })
                return False
            used_chars += delta
            hop_delta_used += delta
            counted_ids.update(new_ids)

        visited.add(target_id)
        added.append(target_id)
        return True

    for src_id in authority_ids:
        row = conn.execute(
            "SELECT title, part, section, body FROM authorities WHERE authority_id = ?",
            (src_id,),
        ).fetchone()
        if not row:
            continue
        src_title, _src_part, src_sec, body = row

        # Collect unique cross-reference candidates in appearance order
        raw_cands: list[tuple[int, str, str]] = []  # (order, target_id, source_type)
        seen_raw: set[str] = set()
        order_idx = 0
        for m in CFR_XREF_RE.finditer(body):
            ref_title = m.group(1) or src_title
            ref_sec = _norm_sec(m.group(2))
            if ref_sec == src_sec and ref_title == src_title:
                continue
            target_id = f"{ref_title}cfr:{ref_sec}"
            if target_id in visited or target_id in seen_raw:
                continue
            seen_raw.add(target_id)
            raw_cands.append((order_idx, target_id, "regulation"))
            order_idx += 1

        for m in USC_XREF_RE.finditer(body):
            ref_title = m.group(1)
            ref_sec = _norm_sec(m.group(2))
            target_id = f"{ref_title}usc:{ref_sec}"
            if target_id in visited or target_id in seen_raw:
                continue
            seen_raw.add(target_id)
            raw_cands.append((order_idx, target_id, "statute"))
            order_idx += 1

        # Reverse (incoming) same-Part references: sections in the same title/part that cite src_sec
        # (e.g., filing-deadline, aggregation, or retention sections citing back to a reporting rule).
        if _src_part and src_sec:
            rev_rows = conn.execute(
                """
                SELECT authority_id, body FROM authorities
                WHERE source_type = 'regulation'
                  AND title = ? AND part = ? AND paragraph_path = ''
                  AND authority_id != ? AND body LIKE ?
                ORDER BY authority_id
                """,
                (src_title, _src_part, src_id, f"%{src_sec}%"),
            ).fetchall()
            for rev_id, rev_body in rev_rows:
                if rev_id in visited or rev_id in seen_raw:
                    continue
                if any(
                    _norm_sec(m.group(2)) == src_sec and (m.group(1) or src_title) == src_title
                    for m in CFR_XREF_RE.finditer(rev_body or "")
                ):
                    seen_raw.add(rev_id)
                    raw_cands.append((order_idx, rev_id, "regulation"))
                    order_idx += 1

        # When question is provided, prioritize cross-references whose heading overlaps the question
        # (plus companion deadline/filing/aggregation/retention headings).
        companion_boost_re = re.compile(
            r"\b(?:filing|deadline|time\s+for|aggregat|multiple|retention|record|structur|evasion)\b",
            re.IGNORECASE,
        )
        scored_cands: list[tuple[int, int, str, str]] = []
        for idx_o, tid, stype in raw_cands:
            rel = 0
            hrow = conn.execute(
                "SELECT heading FROM authorities WHERE authority_id = ? AND source_type = ?",
                (tid, stype),
            ).fetchone()
            heading_str = str(hrow[0] or "") if hrow else ""
            if question_tokens and heading_str:
                rel += _hop_relevance_score(question_tokens, heading_str)
            if heading_str and companion_boost_re.search(heading_str):
                rel += 2
            scored_cands.append((-rel, idx_o, tid, stype))
        scored_cands.sort(key=lambda x: (x[0], x[1]))

        added_for_src = 0
        for neg_rel, _idx_o, target_id, stype in scored_cands:
            if added_for_src >= max_per_source:
                break
            if target_id in visited:
                continue
            if _try_add_hop(src_id, target_id, stype, rel_score=-neg_rel):
                added_for_src += 1

    return {
        "selected": list(authority_ids),
        "hop_added": added,
        "budget_deferred": budget_deferred,
        "all_authorities": list(authority_ids) + added,
        "unresolved_dependencies": unresolved,
    }


def validate_authority_db(conn: sqlite3.Connection, expected_primary_collections: int = 23) -> list[str]:
    """Validate hierarchical authorities invariants before atomic DB swap."""
    errors: list[str] = []

    collections = {
        r[0].split("/")[2]
        for r in conn.execute(
            "SELECT DISTINCT document_path FROM authorities WHERE document_path LIKE 'corpus/primary/%'"
        ).fetchall()
        if len(r[0].split("/")) >= 3
    }
    if len(collections) < expected_primary_collections:
        errors.append(
            f"Expected {expected_primary_collections} primary collections, found {len(collections)}"
        )

    for st in ("statute", "regulation", "official_interpretation", "exam_manual"):
        cnt = conn.execute("SELECT COUNT(*) FROM authorities WHERE source_type = ?", (st,)).fetchone()[0]
        if cnt == 0:
            errors.append(f"Missing rows for source_type={st}")

    for t in ("12", "31"):
        cnt = conn.execute(
            "SELECT COUNT(*) FROM authorities WHERE source_type = 'regulation' AND title = ? AND part = '1022'",
            (t,),
        ).fetchone()[0]
        if cnt == 0:
            errors.append(f"Missing {t} CFR Part 1022 rows")

    if resolve_authority(conn, "1020.2"):
        errors.append("Boundary failure: 1020.2 unexpectedly resolved")
    if not resolve_authority(conn, "1020.200", title="31"):
        errors.append("Boundary failure: 31 CFR 1020.200 missing")
    supp_1005_1 = conn.execute(
        "SELECT authority_id FROM authorities WHERE source_type = 'official_interpretation' AND section = '1005.1'"
    ).fetchall()
    if supp_1005_1:
        errors.append(f"Boundary failure: Supplement I 1005.1 unexpectedly resolved: {supp_1005_1}")

    for sec in ("7001", "1681a", "1681m", "1681s-3"):
        if not resolve_authority(conn, sec, title="15", source_type="statute"):
            errors.append(f"Missing USC statute 15 U.S.C. § {sec}")

    b_229 = load_authority_bundle(conn, "12cfr:229.2")
    if not b_229 or not any("appendix-e" in i["authority_id"] for i in b_229["interpretations"]):
        errors.append("Missing Reg CC Appendix E linkage for 12cfr:229.2")
    if not b_229 or not any("appendix-f" in i["authority_id"] for i in b_229["interpretations"]):
        errors.append("Missing Reg CC Appendix F linkage for 12cfr:229.2")

    for aid in ("12cfr:1016.3", "12cfr:1022.3", "12cfr:328.1", "12cfr:330.1", "31cfr:1010.100", "15usc:1681a"):
        r = conn.execute("SELECT is_local_definition FROM authorities WHERE authority_id = ?", (aid,)).fetchone()
        if not r or r[0] != 1:
            errors.append(f"Expected is_local_definition=1 for {aid}, got {r}")
    for aid in ("12cfr:21.2", "12cfr:328.2"):
        r = conn.execute("SELECT is_local_definition FROM authorities WHERE authority_id = ?", (aid,)).fetchone()
        if not r or r[0] != 0:
            errors.append(f"Expected is_local_definition=0 for {aid}, got {r}")

    for aid in ("12cfr:229.2(aa)", "12cfr:1002.2(aa)", "31cfr:1010.100(aa)"):
        if not conn.execute("SELECT 1 FROM authorities WHERE authority_id = ?", (aid,)).fetchone():
            errors.append(f"Missing multi-letter subsection {aid}")

    # Hierarchy regression checks: § 1005.17(b) AND § 1026.13(g)–(i)
    for bad_aid in ("12cfr:1005.17(ii)", "12cfr:1005.17(iv)"):
        if conn.execute("SELECT 1 FROM authorities WHERE authority_id = ?", (bad_aid,)).fetchone():
            errors.append(f"Roman numeral polluted top-level subsections: {bad_aid}")
    b17 = conn.execute(
        "SELECT body FROM authorities WHERE authority_id = '12cfr:1005.17(b)'"
    ).fetchone()
    if not b17 or "affirmative consent" not in b17[0].lower() or "same account terms" not in b17[0].lower():
        errors.append("12cfr:1005.17(b) span is truncated or missing affirmative consent / equal account terms")

    for sub, must_contain in (
        ("12cfr:1026.13(g)", "promptly reports any subsequent resolution"),
        ("12cfr:1026.13(h)", "reassertion of billing error"),
        ("12cfr:1026.13(i)", "relation to electronic fund transfer act"),
        ("12cfr:1026.23(h)", "total of payments for each transaction"),
    ):
        row = conn.execute("SELECT body FROM authorities WHERE authority_id = ?", (sub,)).fetchone()
        if not row or must_contain not in row[0].lower():
            errors.append(f"Hierarchy regression failed for {sub}")
    if conn.execute("SELECT 1 FROM authorities WHERE authority_id = '12cfr:1026.23(i)'").fetchone():
        errors.append("Roman numeral (h)(2)(i) polluted top-level subsections: 12cfr:1026.23(i)")

    return errors
