from __future__ import annotations

import copy
import json
import re
import sqlite3
from pathlib import Path
from time import monotonic
from typing import Any, Dict, List, Optional

_MISSING_DB_MESSAGE = "corpus index not built: corpus/.corpus_index.sqlite missing"
_MAX_PAYLOAD_CHARS = 64000
_DEFAULT_PRIMARY_LIMIT = 48000
_DEFAULT_INTERP_LIMIT = 24000


def _ctx_value(ctx, key, default=None):
    if isinstance(ctx, dict):
        return ctx.get(key, default)
    return getattr(ctx, key, default)


def _db_path(ctx):
    return _ctx_value(ctx, "db_path")


def _corpus_dir(ctx) -> Optional[Path]:
    val = _ctx_value(ctx, "corpus_dir")
    return Path(val) if val is not None else None


def _missing_db(ctx) -> bool:
    db_path = _db_path(ctx)
    if db_path is None:
        return True
    try:
        return not Path(db_path).exists()
    except Exception:
        return True


def _truncate_body(value, limit):
    if isinstance(value, str) and len(value) > limit:
        return value[:limit]
    return value


def truncate_bundle(
    bundle: dict,
    max_primary_chars: int = _DEFAULT_PRIMARY_LIMIT,
    max_interp_chars: int = _DEFAULT_INTERP_LIMIT,
) -> dict:
    """Bound oversized bundle bodies without mutating the caller's dict."""
    result = copy.deepcopy(bundle)
    if not isinstance(result, dict):
        return result
    primary = result.get("primary")
    if isinstance(primary, dict) and "body" in primary:
        body = primary.get("body")
        if isinstance(body, str) and len(body) > max_primary_chars:
            primary["body"] = _truncate_body(body, max_primary_chars)
            primary["truncated"] = True
            primary["original_chars"] = len(body)
    interpretations = result.get("interpretations")
    if isinstance(interpretations, list):
        for item in interpretations:
            if isinstance(item, dict) and "body" in item:
                body = item.get("body")
                if isinstance(body, str) and len(body) > max_interp_chars:
                    item["body"] = _truncate_body(body, max_interp_chars)
                    item["truncated"] = True
                    item["original_chars"] = len(body)
    return result


def _normalize_subsection_tag(subsection: str) -> str:
    s = str(subsection or "").strip()
    if not s:
        return ""
    if not s.startswith("("):
        # Allow "b" -> "(b)", "b)(2" -> "(b)(2)", "b(2)" -> "(b)(2)"
        m = re.match(r"^([a-zA-Z0-9]+)(.*)$", s)
        if m:
            s = f"({m.group(1)}){m.group(2)}"
    return s


def _extract_nested_paragraph(body: str, sub_tag: str) -> Optional[str]:
    """Slice a nested paragraph like '(b)(2)' or '(2)' from a subsection body."""
    parts = re.findall(r"\([^)]+\)", sub_tag)
    if len(parts) < 2:
        return None
    target = parts[1]  # e.g., "(2)" inside "(b)"
    # Match start of target paragraph at line start or after whitespace
    m = re.search(rf"(?m)(?:^|\n)\s*{re.escape(target)}\s+", body)
    if not m:
        return None
    start = m.start()
    # Find next sibling at the same numbering level (e.g., "(3)" after "(2)")
    inner = target[1:-1]
    nxt_pat = None
    if inner.isdigit():
        nxt_pat = rf"(?m)(?:^|\n)\s*\({int(inner) + 1}\)\s+"
    elif len(inner) == 1 and inner.isalpha():
        nxt_pat = rf"(?m)(?:^|\n)\s*\({chr(ord(inner) + 1)}\)\s+"
    if nxt_pat:
        m_end = re.search(nxt_pat, body[m.end() :])
        if m_end:
            return body[start : m.end() + m_end.start()].strip()
    return body[start:].strip()


def _filter_interpretations_for_subsection(
    interpretations: List[dict], authority_id: str, sub_tag: str
) -> List[dict]:
    """Extract only Official Interpretation sections matching a subsection prefix."""
    if not interpretations or not sub_tag:
        return interpretations
    # Extract section number after dot, e.g. "12cfr:1005.18" -> "18"
    base_id = authority_id.split("(")[0]
    sec_num = base_id.split(".")[-1] if "." in base_id else base_id
    prefix = f"{sec_num}{sub_tag}"  # e.g., "18(b)(2)" or "18(e)"
    matched: List[dict] = []
    heading_re = re.compile(r"(?m)^(#{2,5}\s+[^\n]+)$")
    for item in interpretations:
        body = item.get("body") if isinstance(item, dict) else None
        if not isinstance(body, str) or not body:
            continue
        matches = list(heading_re.finditer(body))
        if not matches:
            if prefix in body:
                matched.append(copy.deepcopy(item))
            continue
        kept_chunks: List[str] = []
        for idx, hm in enumerate(matches):
            heading = hm.group(1)
            chunk_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
            # Match headings like "#### 18(b)(2)" or "#### 18(b)(2)(i)" or "#### 18(e)"
            if re.search(rf"\b{re.escape(prefix)}(?:\b|\(|-|\s|$)", heading):
                kept_chunks.append(body[hm.start() : chunk_end].strip())
        if kept_chunks:
            new_item = copy.deepcopy(item)
            new_item["body"] = "\n\n".join(kept_chunks)
            matched.append(new_item)
    return matched


def _extract_paragraph_title(body: str) -> str:
    """Extract the CFR/U.S.C. run-in paragraph title (e.g. '*Notification of board of directors.*')."""
    if not body:
        return ""
    first_chunk = body[:300].strip()
    m = re.match(
        r"^(?:#+\s*)?(?:\([a-zA-Z0-9]+\)\s*){1,2}[“\"]?\*([^*\n]{2,120})\*",
        first_chunk,
    )
    if m:
        return m.group(1).strip().rstrip(".:—–-")
    m2 = re.match(r"^(?:\([a-zA-Z0-9]+\)\s*)([A-Z][^.\n]{2,90})\.", first_chunk)
    if m2:
        return m2.group(1).strip()
    return ""


def _extract_sub_headings(parent_sub: str, body: str) -> List[dict]:
    """Extract second-level `(1)`, `(2)`, ... titles (or 140-char previews if untitled) from large subsections."""
    if not body or len(body) < 1800:
        return []
    subs: List[dict] = []
    seen: set[str] = set()
    for m in re.finditer(
        r"(?m)(?:^\s*|[—–-]\s*)\((\d{1,2})\)(?:\([ivxlcdm]+\))?\s+([^\n]{3,220})",
        body,
    ):
        num = m.group(1)
        if num in seen:
            continue
        rest = m.group(2).strip()
        seen.add(num)
        tm = re.match(r"^[“\"]?\*([^*\n]{2,120})\*", rest)
        if tm:
            title = tm.group(1).strip().rstrip(".:—–-")
            subs.append({"sub": f"{parent_sub}({num})", "title": title})
        else:
            preview = re.sub(r"\s+", " ", rest[:140]).strip()
            subs.append({"sub": f"{parent_sub}({num})", "title": "", "preview": preview})
    return subs[:24]


def _list_subsection_outline(conn: sqlite3.Connection, base_authority_id: str) -> List[dict]:
    """Return child subsection rows with real CFR paragraph titles, untitled previews, sub-headings, and char counts."""
    rows = conn.execute(
        "SELECT authority_id, heading, body FROM authorities "
        "WHERE authority_id LIKE ? ORDER BY authority_id",
        (f"{base_authority_id}(%",),
    ).fetchall()
    out: List[dict] = []
    for aid, heading, body in rows:
        body_str = body or ""
        title = _extract_paragraph_title(body_str)
        sub_tag = aid[len(base_authority_id) :] if aid.startswith(base_authority_id) else ""
        entry: Dict[str, Any] = {
            "authority_id": aid,
            "heading": heading or "",
            "title": title,
            "chars": len(body_str),
        }
        if not title and body_str:
            entry["preview"] = re.sub(r"\s+", " ", body_str[:220]).strip()
        sub_heads = _extract_sub_headings(sub_tag, body_str)
        if sub_heads:
            entry["sub_headings"] = sub_heads
        out.append(entry)
    return out


def _resolve_authority_id(
    conn: sqlite3.Connection, raw_id: str
) -> tuple[str, str]:
    """Resolve canonical or human-formatted CFR/U.S.C. citations to (base_id, subsection).

    Accepts canonical IDs ('12cfr:1016.5', '12cfr:1016.5(e)'), human citations
    ('12 CFR § 1016.5(e)', '12 CFR 1016.5', '12_cfr_1016.5', '1016.5', '1016_5',
    '§ 1016.5(e)', 'Regulation P 1016.5', '15 U.S.C. § 1681s-2'), or numeric
    search_corpus chunk IDs ('1314').
    """
    import authority_index

    s = str(raw_id or "").strip()
    if not s:
        return "", ""

    # 1. Exact canonical match (already e.g. '12cfr:1016.5' or '12cfr:1016.5(e)')
    if ":" in s and " " not in s:
        base = s.split("(")[0]
        sub = s[s.index("(") :] if "(" in s else ""
        try:
            row = conn.execute(
                "SELECT 1 FROM authorities WHERE authority_id IN (?, ?) LIMIT 1",
                (s, base),
            ).fetchone()
            if row:
                return base, sub
        except Exception:
            return base, sub

    # 2. Numeric chunk id from search_corpus hits (e.g. '1314')
    if s.isdigit():
        try:
            crow = conn.execute(
                "SELECT doc, heading FROM chunks WHERE id = ? LIMIT 1",
                (int(s),),
            ).fetchone()
            if crow:
                inferred = _infer_hit_authority_id(conn, crow[0] or "", crow[1] or "")
                if inferred:
                    return inferred, ""
        except Exception:
            pass

    # 3. Parse optional title, CFR/USC marker, section number, and subsection
    cleaned = s.replace("_", " ").replace("-", " ")
    sub_match = re.search(r"(\([a-zA-Z0-9]+\)(?:\([a-zA-Z0-9]+\))*)\s*$", s)
    extracted_sub = sub_match.group(1) if sub_match else ""
    head = s[: sub_match.start()].strip() if sub_match else s

    # CFR pattern: e.g. "12 CFR § 1016.5", "12_cfr_1016.5", "12-cfr-1016.5", "1016.5", "1016_5"
    cfr_m = re.search(
        r"(?:(\d+)\s*[-_\s]*c\.?\s*f\.?\s*r\.?[-_\s§]*)?(\d{2,4})[._](\d+[a-z]?)\b",
        head,
        re.IGNORECASE,
    )
    if cfr_m:
        title = cfr_m.group(1)
        sec = f"{cfr_m.group(2)}.{cfr_m.group(3)}"
        try:
            matches = authority_index.resolve_authority(
                conn, sec, title=title, source_type="regulation"
            )
            if not matches and title is not None:
                matches = authority_index.resolve_authority(conn, sec, source_type="regulation")
            if matches:
                return str(matches[0]["authority_id"]), extracted_sub
        except Exception:
            pass

    # U.S.C. pattern: e.g. "15 U.S.C. § 1681s-2", "15 USC 1681i", "15_usc_1681i", "1681s-2"
    usc_m = re.search(
        r"(?:(\d+)\s*[-_\s]*u\.?\s*s\.?\s*c\.?[-_\s§]*)?(\d{3,4}[a-z]?(?:-\d+[a-z]?)?)\b",
        head,
        re.IGNORECASE,
    )
    if usc_m and ("usc" in cleaned.lower() or "u.s.c" in head.lower() or not cfr_m):
        title = usc_m.group(1)
        sec = usc_m.group(2)
        try:
            matches = authority_index.resolve_authority(
                conn, sec, title=title, source_type="statute"
            )
            if not matches and title is not None:
                matches = authority_index.resolve_authority(conn, sec, source_type="statute")
            if matches:
                return str(matches[0]["authority_id"]), extracted_sub
        except Exception:
            pass

    base = s.split("(")[0]
    sub = s[s.index("(") :] if "(" in s else ""
    return base, sub


def _infer_hit_authority_id(
    conn: sqlite3.Connection, doc: str, heading: str
) -> Optional[str]:
    """Derive canonical authority_id (e.g. '12cfr:1016.5') from a search hit's doc/heading."""
    import authority_index

    title_m = re.match(r"^(\d+)_(cfr|usc)_", str(doc or ""), re.IGNORECASE)
    title = title_m.group(1) if title_m else None
    kind = title_m.group(2).lower() if title_m else None

    if kind == "cfr" or not kind:
        sec_m = re.search(r"§\s*(\d{2,4}\.\d+[a-z]?)\b", str(heading or ""))
        if not sec_m:
            sec_m = re.search(r"\b(\d{2,4}\.\d+[a-z]?)\b", str(heading or ""))
        if sec_m:
            matches = authority_index.resolve_authority(
                conn, sec_m.group(1), title=title, source_type="regulation"
            )
            if matches:
                return str(matches[0]["authority_id"])

    if kind == "usc" or not kind:
        sec_m = re.search(r"§\s*(\d{3,4}[a-z]?(?:-\d+[a-z]?)?)\b", str(heading or ""))
        if sec_m:
            matches = authority_index.resolve_authority(
                conn, sec_m.group(1), title=title, source_type="statute"
            )
            if matches:
                return str(matches[0]["authority_id"])

    return None


_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "under", "into", "about",
    "are", "was", "were", "have", "has", "not", "but", "can", "may", "must", "shall",
    "rule", "rules", "law", "act", "section", "part", "cfr", "usc", "title", "requirements",
})


def _query_terms(query: str) -> List[str]:
    raw = re.findall(r"[a-z0-9]{2,}", str(query or "").lower())
    terms: List[str] = []
    for t in raw:
        if t in _STOPWORDS:
            continue
        if t not in terms:
            terms.append(t)
        # Also stem simple plural and hyphen-stripped forms (e.g. 'e-sign' -> 'esign', 'numbers' -> 'number')
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            stem = t[:-1]
            if stem not in terms:
                terms.append(stem)
    # Catch hyphenated acronyms like E-SIGN -> esign
    for m in re.findall(r"\b([a-z]{1,2})-([a-z]{2,})\b", str(query or "").lower()):
        joined = m[0] + m[1]
        if joined not in terms:
            terms.append(joined)
    return terms[:12]


def _search_authority_headings(conn: sqlite3.Connection, query: str, limit: int = 8) -> List[dict]:
    """Score top-level primary authorities by heading/path/body token match to rescue BM25 misses."""
    terms = _query_terms(query)
    if not terms:
        return []
    try:
        rows = conn.execute(
            "SELECT authority_id, heading, document_path, body FROM authorities "
            "WHERE (paragraph_path IS NULL OR paragraph_path = '') "
            "AND (interpretation_of_id IS NULL OR interpretation_of_id = '') "
            "AND source_type IN ('regulation', 'statute')"
        ).fetchall()
    except Exception:
        return []
    scored = []
    for aid, heading, doc_path, body in rows:
        head_low = (heading or "").lower()
        path_low = (doc_path or "").lower()
        body_low = (body or "")[:4000].lower()
        score = 0.0
        head_hits = 0
        path_tokens = set(re.findall(r"[a-z0-9]{2,}", path_low))
        for t in terms:
            if t in head_low:
                score += 5.0
                head_hits += 1
            elif t in path_tokens:
                score += 8.0
                head_hits += 1
            elif t in path_low:
                score += 3.5
                head_hits += 1
            elif t in body_low:
                score += 1.5
        # Require at least one heading/path match OR >= 3 body term matches
        if head_hits >= 1 and score >= 5.0:
            scored.append((score, aid, heading or "", doc_path or "", (body or "")[:260]))
        elif head_hits == 0 and score >= min(len(terms), 3) and len(terms) >= 2:
            scored.append((score, aid, heading or "", doc_path or "", (body or "")[:260]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out = []
    for score, aid, heading, doc_path, snip in scored[:limit]:
        out.append({
            "bucket": "primary",
            "doc": Path(doc_path).parent.name if doc_path else "",
            "path": doc_path,
            "heading": heading,
            "snippet": re.sub(r"\s+", " ", snip).strip(),
            "authority_id": aid,
            "heading_match_score": round(score, 2),
        })
    return out


def exec_search_corpus(args, ctx) -> dict:
    if _missing_db(ctx):
        return {"error": _MISSING_DB_MESSAGE}
    import search_corpus

    conn = sqlite3.connect(_db_path(ctx))
    try:
        top_n = int(args.get("top", args.get("top_n", 6)))
        bucket = args.get("bucket")
        result = search_corpus.hybrid_search(
            conn,
            args["query"],
            bucket=bucket,
            doc=args.get("doc"),
            top=top_n,
            embed_url=None,
            embed_model="nomic-embed-text",
            no_expand=True,
        )
        raw_hits = []
        for h in result.get("hits", []):
            item = dict(h) if isinstance(h, dict) else h
            if isinstance(item, dict) and not item.get("authority_id"):
                try:
                    inferred = _infer_hit_authority_id(
                        conn, item.get("doc") or "", item.get("heading") or ""
                    )
                    if inferred:
                        item["authority_id"] = inferred
                except Exception:
                    pass
            raw_hits.append(item)

        # Deduplicate by authority_id so one section cannot consume multiple slots.
        seen_auth: set[str] = set()
        primary_hits: List[dict] = []
        other_hits: List[dict] = []
        for item in raw_hits:
            if not isinstance(item, dict):
                continue
            aid = item.get("authority_id")
            if aid:
                if aid in seen_auth:
                    continue
                seen_auth.add(aid)
                primary_hits.append(item)
            else:
                other_hits.append(item)

        # Blend top heading/path-matched primary authorities to rescue BM25 misses when embeddings are offline.
        if not args.get("doc") and (not bucket or bucket == "primary"):
            head_hits = _search_authority_headings(conn, args["query"], limit=max(4, top_n))
            # Insert strong heading/path matches (score >= 7.0) near the front, others after BM25 primary hits
            strong_head = [h for h in head_hits if h["authority_id"] not in seen_auth and h["heading_match_score"] >= 7.0]
            other_head = [h for h in head_hits if h["authority_id"] not in seen_auth and h["heading_match_score"] < 7.0]
            for h in strong_head + other_head:
                seen_auth.add(h["authority_id"])
            primary_hits = primary_hits[:2] + strong_head + primary_hits[2:] + other_head

        if not bucket:
            hits = (primary_hits + other_hits)[:top_n]
        else:
            hits = (primary_hits + other_hits)[:top_n]
        return {"mode": result.get("mode"), "hits": hits}
    finally:
        conn.close()


_REGULATION_NAMES: Dict[tuple[str, str], str] = {
    ("12", "21"): "OCC BSA/SAR Rules (12 CFR Part 21)",
    ("12", "229"): "Regulation CC (Expedited Funds Availability)",
    ("12", "328"): "FDIC Official Sign and Advertising Rules (12 CFR Part 328)",
    ("12", "330"): "FDIC Deposit Insurance Coverage Rules (12 CFR Part 330)",
    ("12", "337"): "FDIC Unsafe and Unsound Banking Practices (12 CFR Part 337)",
    ("12", "353"): "FDIC Suspicious Activity Reports (12 CFR Part 353)",
    ("12", "360"): "FDIC Resolution and Receivership Rules (12 CFR Part 360)",
    ("12", "1002"): "Regulation B (ECOA)",
    ("12", "1005"): "Regulation E (EFTA)",
    ("12", "1006"): "Regulation F (FDCPA)",
    ("12", "1016"): "Regulation P (GLBA Privacy)",
    ("12", "1022"): "Regulation V (FCRA)",
    ("12", "1026"): "Regulation Z (TILA)",
    ("12", "1030"): "Regulation DD (TISA)",
    ("16", "314"): "FTC Safeguards Rule (16 CFR Part 314)",
    ("16", "444"): "FTC Credit Practices Rule (16 CFR Part 444)",
    ("16", "681"): "FTC Identity Theft Red Flags Rule (16 CFR Part 681)",
    ("17", "230"): "SEC Securities Act Rules (17 CFR Part 230)",
    ("31", "1010"): "FinCEN BSA General Provisions (31 CFR Part 1010)",
    ("31", "1020"): "FinCEN BSA Rules for Banks (31 CFR Part 1020)",
    ("31", "1022"): "FinCEN BSA Rules for MSBs (31 CFR Part 1022)",
    ("47", "64"): "FCC TCPA Rules (47 CFR Part 64)",
}


def _regulation_name_for_authority(authority_id: str, title: str = "", part: str = "") -> str:
    """Return canonical Regulation / Statute name for an authority_id or (title, part)."""
    aid = str(authority_id or "").lower()
    if title and part and (str(title), str(part)) in _REGULATION_NAMES:
        return _REGULATION_NAMES[(str(title), str(part))]
    m_cfr = re.match(r"^(\d+)cfr:(\d+)\.", aid)
    if m_cfr:
        return _REGULATION_NAMES.get((m_cfr.group(1), m_cfr.group(2)), "")
    if aid.startswith("15usc:1681"):
        return "Fair Credit Reporting Act (FCRA)"
    if aid.startswith("15usc:700"):
        return "Electronic Signatures in Global and National Commerce Act (E-SIGN)"
    return ""


def exec_list_part_sections(args, ctx) -> dict:
    """Return the Table of Contents (all top-level sections + headings) for a CFR Part or U.S.C. Title/Prefix."""
    if _missing_db(ctx):
        return {"error": _MISSING_DB_MESSAGE}
    raw_part = str(args.get("part") or "").strip()
    if not raw_part:
        return {"error": "part is required (e.g., '1016', '12 CFR Part 1016', '31 CFR 1010', '15 USC 7001')"}
    raw_title = str(args.get("title") or "").strip()
    # Parse optional title + part/section prefix
    m_cfr = re.search(r"(?:(\d+)\s*[-_\s]*c\.?\s*f\.?\s*r\.?\s*(?:part\s*)?)?(\d{2,4})\b", raw_part, re.I)
    m_usc = re.search(r"(\d+)\s*[-_\s]*u\.?\s*s\.?\s*c\.?", raw_part, re.I)
    title_filter = raw_title or (m_usc.group(1) if m_usc else (m_cfr.group(1) if m_cfr and m_cfr.group(1) else ""))
    part_num = m_cfr.group(2) if m_cfr else re.sub(r"[^0-9]", "", raw_part)

    conn = sqlite3.connect(_db_path(ctx))
    try:
        if m_usc:
            sql = (
                "SELECT authority_id, heading, length(body) FROM authorities "
                "WHERE source_type = 'statute' AND title = ? "
                "AND (paragraph_path IS NULL OR paragraph_path = '') "
                "ORDER BY authority_id"
            )
            rows = conn.execute(sql, (title_filter,)).fetchall()
        else:
            if title_filter:
                sql = (
                    "SELECT authority_id, heading, length(body) FROM authorities "
                    "WHERE source_type = 'regulation' AND title = ? AND part = ? "
                    "AND (paragraph_path IS NULL OR paragraph_path = '') "
                    "AND (interpretation_of_id IS NULL OR interpretation_of_id = '')"
                )
                rows = conn.execute(sql, (title_filter, part_num)).fetchall()
            else:
                sql = (
                    "SELECT authority_id, heading, length(body) FROM authorities "
                    "WHERE source_type = 'regulation' AND part = ? "
                    "AND (paragraph_path IS NULL OR paragraph_path = '') "
                    "AND (interpretation_of_id IS NULL OR interpretation_of_id = '')"
                )
                rows = conn.execute(sql, (part_num,)).fetchall()

        def _sec_sort_key(row):
            aid = row[0] or ""
            m = re.search(r"\.(\d+)([a-z]*)$", aid)
            if m:
                return (0, int(m.group(1)), m.group(2), aid)
            return (1, 0, "", aid)

        rows.sort(key=_sec_sort_key)
        sections = [
            {"authority_id": aid, "heading": heading or "", "chars": int(chars or 0)}
            for aid, heading, chars in rows
        ]
        reg_name = _regulation_name_for_authority(
            sections[0]["authority_id"] if sections else "", title_filter, part_num
        )
        out: Dict[str, Any] = {
            "part": raw_part,
            "count": len(sections),
            "sections": sections[:150],
        }
        if reg_name:
            out["regulation_name"] = reg_name
        return out
    finally:
        conn.close()


def exec_expand_one_hop(args, ctx) -> dict:
    if _missing_db(ctx):
        return {"error": _MISSING_DB_MESSAGE}
    import authority_index

    authority_ids = args.get("authority_ids") or []
    if isinstance(authority_ids, str):
        authority_ids = [authority_ids]
    conn = sqlite3.connect(_db_path(ctx))
    try:
        resolved_ids = []
        for aid in authority_ids:
            base, _sub = _resolve_authority_id(conn, str(aid))
            resolved_ids.append(base or str(aid))
        return authority_index.expand_one_hop_multi(
            conn,
            resolved_ids,
            question=args.get("question") or "",
        )
    finally:
        conn.close()


def _load_status_entries(ctx) -> List[dict]:
    corpus_dir = _corpus_dir(ctx)
    if corpus_dir is None:
        return []
    status_path = corpus_dir / "authority_status.json"
    if not status_path.exists():
        return []
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    entries = data if isinstance(data, list) else data.get("authorities", data.get("entries", []))
    if isinstance(entries, dict):
        entries = [
            {"authority_id": k, **(v if isinstance(v, dict) else {"status": v})}
            for k, v in entries.items()
        ]
    return [e for e in entries if isinstance(e, dict)]


def _matching_status_entries(
    ctx, base_id: str, subsection: str = ""
) -> List[dict]:
    """Return authority_status.json entries affecting base_id (and subsection if given)."""
    base_low = str(base_id or "").split("(")[0].lower()
    if not base_low:
        return []
    sub_norm = _normalize_subsection_tag(subsection).lower() if subsection else ""
    matched: List[dict] = []
    for entry in _load_status_entries(ctx):
        entry_id = str(entry.get("authority_id") or "").split("(")[0].lower()
        if entry_id != base_low:
            continue
        entry_sub = _normalize_subsection_tag(entry.get("subsection") or "").lower()
        # Match if: full section requested, entry covers whole section, or requested subsection falls inside entry_sub
        if not sub_norm or not entry_sub or sub_norm.startswith(entry_sub) or entry_sub.startswith(sub_norm):
            matched.append(entry)
    return matched


def _load_practice_notes(ctx) -> List[dict]:
    corpus_dir = _corpus_dir(ctx)
    if corpus_dir is None:
        return []
    notes_path = corpus_dir / "practice_notes.json"
    if not notes_path.exists():
        return []
    try:
        data = json.loads(notes_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    entries = data if isinstance(data, list) else data.get("entries", [])
    return [e for e in entries if isinstance(e, dict)]


def _matching_practice_notes(
    ctx, base_id: str, subsection: str = "", fact_text: str = ""
) -> List[dict]:
    """Return practice_notes.json entries matching base_id, subsection, and optional trigger_keywords."""
    base_low = str(base_id or "").split("(")[0].lower()
    if not base_low:
        return []
    sub_norm = _normalize_subsection_tag(subsection).lower() if subsection else ""
    facts_low = str(fact_text or "").lower()
    matched: List[dict] = []
    for entry in _load_practice_notes(ctx):
        entry_id = str(entry.get("authority_id") or "").split("(")[0].lower()
        if entry_id != base_low:
            continue
        entry_sub = _normalize_subsection_tag(entry.get("subsection") or "").lower()
        if sub_norm and entry_sub and not (sub_norm.startswith(entry_sub) or entry_sub.startswith(sub_norm)):
            continue
        keywords = entry.get("trigger_keywords") or []
        if keywords and facts_low:
            if not any(str(kw).lower() in facts_low for kw in keywords if str(kw).strip()):
                continue
        matched.append(entry)
    return matched


def _format_practice_notes_banner(entries: List[dict]) -> str:
    blocks: List[str] = []
    for e in entries:
        title = str(e.get("title") or e.get("id") or "Practice Note")
        check = str(e.get("check") or "").strip()
        rule = str(e.get("rule") or "").strip()
        output = str(e.get("output") or "").strip()
        if check or rule or output:
            lines = [f"**{title}**"]
            if check:
                lines.append(f"- **Check:** {check}")
            if rule:
                lines.append(f"- **Rule:** {rule}")
            if output:
                lines.append(f"- **Output:** {output}")
            blocks.append("\n".join(lines))
        else:
            note = str(e.get("note") or "").strip()
            if note:
                blocks.append(f"- **{title}:** {note}")
    return "\n\n".join(blocks)


def _format_currency_banner(entries: List[dict]) -> str:
    blocks: List[str] = []
    for e in entries:
        status = str(e.get("status") or "VACATED/STAYED").upper()
        aid = str(e.get("authority_id") or "") + str(e.get("subsection") or "")
        order_date = str(e.get("order_date") or "")
        citation = str(e.get("citation") or "")
        summary = str(e.get("summary") or "")
        if status == "COMPLIANCE_DELAYED":
            header = "=== [LEGAL CURRENCY WARNING — COMPLIANCE DELAYED — NOT YET ENFORCEABLE] ==="
            directive = (
                "MANDATORY: State the delayed compliance date explicitly. Do NOT present compliance-delayed "
                "provisions as currently enforceable today, while applying any unaffected operative subparts."
            )
        else:
            header = f"=== [LEGAL CURRENCY WARNING — {status} — DO NOT APPLY AS OPERATIVE LAW] ==="
            directive = (
                "MANDATORY: Execute PROCEDURE APPLY_AUTHORITY_STATUS. Classify vacated/stayed amendments as "
                "VACATED_STAYED (NOT IN EFFECT), apply only pre-existing OPERATIVE provisions, and NEVER state "
                "vacated rules as current law."
            )
        blocks.append(
            f"{header}\n"
            f"Authority: {aid} | Status: {status} | Order Date: {order_date}\n"
            f"Order/Citation: {citation}\n"
            f"Directive: {summary}\n"
            f"{directive}\n"
            "================================================================================"
        )
    return "\n\n".join(blocks)


_SIBLING_CARVE_OUT_RE = re.compile(
    r"\b(?:except\s+as\s+provided\s+in|subject\s+to|pursuant\s+to|governed\s+by|as\s+provided\s+in|required\s+by)\s+"
    r"paragraphs?\s*\(([a-z])\)",
    re.IGNORECASE,
)


def _detect_sibling_carve_outs(
    conn: sqlite3.Connection, base_id: str, top_part: str, primary_body: str
) -> List[str]:
    """Return sibling subsection IDs (e.g. '12cfr:1026.9(g)') referenced by carve-out language."""
    if not top_part or not primary_body or not base_id:
        return []
    current_letter = top_part.strip("()").lower()
    if len(current_letter) != 1 or not current_letter.isalpha():
        return []
    candidates: List[str] = []
    for m in _SIBLING_CARVE_OUT_RE.finditer(primary_body):
        sib = m.group(1).lower()
        if sib == current_letter:
            continue
        sib_id = f"{base_id}({sib})"
        if sib_id not in candidates:
            candidates.append(sib_id)
    if not candidates:
        return []
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='authorities' LIMIT 1"
        ).fetchone()
        if not has_table:
            return candidates
        verified: List[str] = []
        for sib_id in candidates:
            if conn.execute(
                "SELECT 1 FROM authorities WHERE authority_id = ? LIMIT 1", (sib_id,)
            ).fetchone():
                verified.append(sib_id)
        return verified
    except Exception:
        return candidates


def exec_get_authority_outline(args, ctx) -> dict:
    if _missing_db(ctx):
        return {"error": _MISSING_DB_MESSAGE}
    import authority_index

    raw_id = str(args["authority_id"]).strip()
    conn = sqlite3.connect(_db_path(ctx))
    try:
        base_id, _ = _resolve_authority_id(conn, raw_id)
        bundle = authority_index.load_authority_bundle(conn, base_id)
        if bundle is None:
            return {"error": "authority_id not found: %s" % raw_id}
        primary = bundle.get("primary") or {}
        primary_body = primary.get("body") or ""
        subsections = _list_subsection_outline(conn, base_id)
        interp_headings: List[str] = []
        interp_chars = 0
        for item in bundle.get("interpretations") or []:
            body = item.get("body") if isinstance(item, dict) else ""
            if isinstance(body, str):
                interp_chars += len(body)
                interp_headings.extend(
                    re.findall(r"(?m)^#{2,5}\s+([^\n]+)$", body)
                )
        out: Dict[str, Any] = {}
        status_hits = _matching_status_entries(ctx, base_id)
        if status_hits:
            out["legal_currency_warnings"] = status_hits
        reg_name = _regulation_name_for_authority(base_id)
        out.update({
            "authority_id": base_id,
            "regulation_name": reg_name,
            "heading": primary.get("heading") or "",
            "primary_chars": len(primary_body),
            "interpretations_chars": interp_chars,
            "subsections": subsections,
            "commentary_headings": interp_headings[:120],
            "local_definition_ids": [
                d.get("authority_id")
                for d in (bundle.get("local_definitions") or [])
                if isinstance(d, dict)
            ],
            "hint": (
                "Call load_authority_bundle with authority_id + subsection (e.g. 'b', '(b)(2)', 'e') "
                "to read full verbatim text and matching Official Interpretations without truncation."
            ),
        })
        return out
    finally:
        conn.close()


def exec_load_authority_bundle(args, ctx) -> dict:
    if _missing_db(ctx):
        return {"error": _MISSING_DB_MESSAGE}
    import authority_index

    raw_id = str(args["authority_id"]).strip()
    subsection = _normalize_subsection_tag(args.get("subsection") or "")
    include_interps_arg = args.get("include_interpretations", None)
    include_defs = args.get("include_definitions", True)

    conn = sqlite3.connect(_db_path(ctx))
    try:
        base_id, extracted_sub = _resolve_authority_id(conn, raw_id)
        if not subsection and extracted_sub:
            subsection = _normalize_subsection_tag(extracted_sub)
        include_interps = True if include_interps_arg is None else bool(include_interps_arg)

        # For top-level subsection like "(b)" or "(e)", query exact subsection row if it exists
        parts = re.findall(r"\([^)]+\)", subsection)
        target_id = f"{base_id}{parts[0]}" if parts else base_id

        bundle = authority_index.load_authority_bundle(conn, target_id)
        if bundle is None and target_id != base_id:
            bundle = authority_index.load_authority_bundle(conn, base_id)
        if bundle is None:
            return {"error": "authority_id not found: %s" % raw_id}

        result = copy.deepcopy(bundle)
        reg_name = _regulation_name_for_authority(base_id)
        if reg_name and isinstance(result.get("primary"), dict):
            result["primary"]["regulation_name"] = reg_name
            cur_heading = result["primary"].get("heading") or ""
            if reg_name.lower() not in cur_heading.lower():
                result["primary"]["heading"] = f"{cur_heading} [{reg_name}]".strip()
        if not include_defs:
            result.pop("local_definitions", None)
            result.pop("prerequisite_scopes", None)
        else:
            sent_defs = _ctx_value(ctx, "sent_definition_ids")
            if isinstance(sent_defs, set):
                omitted_ids: List[str] = []
                for field in ("local_definitions", "prerequisite_scopes"):
                    items = result.get(field)
                    if not isinstance(items, list):
                        continue
                    kept: List[Any] = []
                    for item in items:
                        aid = item.get("authority_id") if isinstance(item, dict) else None
                        if aid and aid in sent_defs:
                            if aid not in omitted_ids:
                                omitted_ids.append(aid)
                            continue
                        if aid:
                            sent_defs.add(aid)
                        kept.append(item)
                    result[field] = kept
                if omitted_ids:
                    result["omitted_duplicate_definitions"] = omitted_ids
                    result["definitions_dedup_notice"] = (
                        "Shared definitions already sent earlier in this session were omitted to preserve context budget."
                    )

        # If a nested paragraph like "(b)(2)" was requested, slice it cleanly from primary body
        if len(parts) >= 2 and isinstance(result.get("primary"), dict):
            sliced = _extract_nested_paragraph(
                result["primary"].get("body") or "", subsection
            )
            if sliced:
                result["primary"]["body"] = sliced
                result["primary"]["sliced_subsection"] = subsection

        # Filter Official Interpretations to the requested subsection when specified.
        # On full-section loads where Supplement I exceeds 12k chars, return headings only so
        # 30k-40k char commentaries do not blow out the context window.
        if not include_interps:
            result["interpretations"] = []
        elif subsection:
            interps = result.get("interpretations") or []
            filtered = _filter_interpretations_for_subsection(
                interps, base_id, subsection
            )
            result["interpretations"] = filtered
            if interps and not filtered:
                result["interpretations_notice"] = (
                    f"No Official Interpretation entries match {base_id}{subsection}."
                )
        else:
            interps = result.get("interpretations") or []
            interp_chars = sum(len(i.get("body") or "") for i in interps if isinstance(i, dict))
            prim_chars = len((result.get("primary") or {}).get("body") or "") if isinstance(result.get("primary"), dict) else 0
            if interp_chars > 12000 and prim_chars < 40000:
                headings: List[str] = []
                for item in interps:
                    if isinstance(item, dict) and isinstance(item.get("body"), str):
                        headings.extend(re.findall(r"(?m)^#{2,5}\s+([^\n]+)$", item["body"]))
                result["interpretations"] = []
                result["interpretations_omitted_notice"] = (
                    f"Official Interpretations for {base_id} ({interp_chars:,} chars) omitted on full-section load to preserve context budget. "
                    "Call load_authority_bundle with a specific subsection (e.g., subsection='(b)(1)') to read the matching Official Interpretations."
                )
                if headings:
                    result["available_interpretation_headings"] = headings[:80]

        # Detect explicit sibling-paragraph carve-out/routing language (e.g. 'except as provided in paragraph (g)')
        primary_body_raw = (
            result["primary"].get("body")
            if isinstance(result.get("primary"), dict)
            else ""
        )
        carve_out_targets = (
            _detect_sibling_carve_outs(conn, base_id, parts[0], primary_body_raw or "")
            if parts
            else []
        )
        carve_out_warning = (
            f"Loaded subsection contains explicit carve-out/routing language to sibling subsection(s): "
            f"{', '.join(carve_out_targets)}. Call load_authority_bundle on those sibling subsection(s) "
            f"if the facts trigger the carve-out."
            if carve_out_targets
            else None
        )

        # Automatically inject legal-currency warnings from corpus/authority_status.json
        # so vacated/stayed provisions can NEVER pass through unflagged.
        status_hits = _matching_status_entries(ctx, base_id, subsection)
        if status_hits:
            banner = _format_currency_banner(status_hits)
            if isinstance(result.get("primary"), dict) and isinstance(
                result["primary"].get("body"), str
            ):
                result["primary"]["body"] = banner + "\n\n" + result["primary"]["body"]

        # Automatically attach section-keyed Partner Practice Notes from corpus/practice_notes.json
        practice_notes = (
            _matching_practice_notes(ctx, base_id, subsection)
            if _ctx_value(ctx, "include_practice_notes", True)
            else []
        )

        # Check total size; only bound if genuinely oversized, and attach subsection guidance
        raw_len = len(json.dumps(result, ensure_ascii=False))
        if raw_len > _MAX_PAYLOAD_CHARS:
            bounded = truncate_bundle(
                result,
                max_primary_chars=34000,
                max_interp_chars=16000,
            )
            try:
                subs = _list_subsection_outline(conn, base_id)
            except Exception:
                subs = []
            wrapped: Dict[str, Any] = {}
            if status_hits:
                wrapped["legal_currency_warnings"] = status_hits
            if practice_notes:
                wrapped["partner_practice_notes"] = practice_notes
            if carve_out_warning:
                wrapped["carve_out_warning"] = carve_out_warning
            wrapped["size_notice"] = (
                f"Section {base_id} exceeds the single-call payload cap ({raw_len:,} chars). "
                "Call load_authority_bundle with a specific subsection (e.g., subsection='(b)(2)' or '(e)') "
                "or call get_authority_outline to inspect all subsections without truncation."
            )
            if subs:
                wrapped["available_subsections"] = subs
            wrapped.update(bounded)
            return wrapped

        if status_hits or practice_notes or carve_out_warning:
            ordered: Dict[str, Any] = {}
            if status_hits:
                ordered["legal_currency_warnings"] = status_hits
            if practice_notes:
                ordered["partner_practice_notes"] = practice_notes
            if carve_out_warning:
                ordered["carve_out_warning"] = carve_out_warning
            ordered.update(result)
            return ordered
        return result
    finally:
        conn.close()


def exec_get_appendix(args, ctx) -> dict:
    corpus_dir = _corpus_dir(ctx)
    if corpus_dir is None or not corpus_dir.exists():
        return {"error": "corpus directory not found"}
    part = re.sub(r"[^0-9a-zA-Z]", "", str(args.get("part") or "")).lower()
    form = str(args.get("form") or "").strip()
    if not part:
        return {"error": "part is required (e.g. '1005', '1022', '1026')"}

    primary_dir = corpus_dir / "primary"
    candidates = sorted(
        p
        for p in primary_dir.rglob("*appendix*.md")
        if part in str(p).lower()
    )
    if not candidates:
        return {"error": f"No appendix markdown files found for part {part}"}

    if not form:
        out = []
        for p in candidates:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            headings = re.findall(r"(?m)^#{1,4}\s+([^\n]+)$", txt)
            out.append(
                {
                    "file": str(p.relative_to(corpus_dir)),
                    "chars": len(txt),
                    "headings": headings[:60],
                }
            )
        return {"part": part, "files": out}

    # Search for the requested form/clause (e.g., "A-7", "A-3", "H-4")
    form_esc = re.escape(form)
    for p in candidates:
        txt = p.read_text(encoding="utf-8", errors="ignore")
        # Prefer markdown headings (skips TOC lines) before plain line markers
        m = re.search(rf"(?im)^#{{1,5}}\s+.*?\b{form_esc}\b", txt)
        if not m:
            m = re.search(rf"(?im)^{form_esc}[—\-\s]", txt)
        if not m:
            m = re.search(rf"(?i)\b{form_esc}\b", txt)
        if m:
            start = m.start()
            # Slice up to next sibling appendix clause (e.g. A-8, H-5) or 20k chars
            nxt = re.search(
                r"(?m)^(?:#{1,4}\s+[A-Z]-\d+|[A-Z]-\d+[—\-])",
                txt[m.end() :],
            )
            end = m.end() + nxt.start() if nxt else min(len(txt), start + 24000)
            excerpt = txt[start : min(end, start + 32000)].strip()
            return {
                "part": part,
                "form": form,
                "file": str(p.relative_to(corpus_dir)),
                "body": excerpt,
            }
    return {
        "error": f"Form/clause '{form}' not found in part {part} appendix files",
        "searched_files": [str(p.relative_to(corpus_dir)) for p in candidates],
    }


def exec_check_authority_status(args, ctx) -> dict:
    corpus_dir = _corpus_dir(ctx)
    if corpus_dir is None:
        return {"error": "corpus directory not configured"}
    status_path = corpus_dir / "authority_status.json"
    if not status_path.exists():
        return {"status": "no_status_file", "matches": []}
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"error": f"Failed to parse authority_status.json: {exc}"}

    entries = data if isinstance(data, list) else data.get("authorities", data.get("entries", []))
    if isinstance(entries, dict):
        entries = [{"authority_id": k, **(v if isinstance(v, dict) else {"status": v})} for k, v in entries.items()]

    req_ids = args.get("authority_ids") or []
    if isinstance(req_ids, str):
        req_ids = [req_ids]
    if not req_ids:
        return {"total_entries": len(entries), "entries": entries}

    matches = []
    for aid in req_ids:
        base = str(aid).split("(")[0].lower()
        for entry in entries:
            blob = json.dumps(entry, ensure_ascii=False).lower()
            if base in blob:
                matches.append(entry)
    return {
        "checked": req_ids,
        "matches": matches,
        "all_clear": len(matches) == 0,
    }


def exec_lint_text(args, ctx) -> dict:
    import legal_lint

    return legal_lint.lint_text(
        args["text"],
        args.get("target_label", "prompt_test"),
        _ctx_value(ctx, "corpus_dir"),
        args.get("mode", "default"),
    )


def exec_calculate_reg_timeline(args, ctx) -> dict:
    import reg_calc

    return reg_calc.dispatch_calculation(args or {})


def exec_apply_memo_patches(args, ctx) -> dict:
    import memo_patcher

    return memo_patcher.apply_memo_patches(
        draft_text=args["draft_text"],
        patches=args.get("patches") or [],
        corpus_dir=_corpus_dir(ctx),
        mode=args.get("mode", "general"),
        skip_lint=bool(args.get("skip_lint", False)),
    )


TOOL_REGISTRY: Dict[str, dict] = {
    "search_corpus": {
        "name": "search_corpus",
        "description": "BM25 + vector (RRF) search of the RegTest corpus index (corpus/.corpus_index.sqlite).",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "bucket": {"type": "string"},
                "doc": {"type": "string"},
                "top": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
            },
            "required": ["query"],
        },
        "executor": exec_search_corpus,
    },
    "list_part_sections": {
        "name": "list_part_sections",
        "description": "List the Table of Contents (all top-level sections and headings) for a CFR Part (e.g., part='1016', part='12 CFR Part 1022', part='31 CFR 1010') or U.S.C. Title (e.g., part='15 USC') to spot companion prohibitions, exceptions, and notice rules.",
        "input_schema": {
            "type": "object",
            "properties": {
                "part": {"type": "string", "minLength": 1},
                "title": {"type": "string"},
            },
            "required": ["part"],
        },
        "executor": exec_list_part_sections,
    },
    "expand_one_hop": {
        "name": "expand_one_hop",
        "description": "Expand 1-hop cross-references from one or more selected authority IDs in SQLite.",
        "input_schema": {
            "type": "object",
            "properties": {
                "authority_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                },
                "question": {"type": "string"},
            },
            "required": ["authority_ids"],
        },
        "executor": exec_expand_one_hop,
    },
    "get_authority_outline": {
        "name": "get_authority_outline",
        "description": "Return subsection IDs, char counts, and Official Interpretation headings for a CFR/U.S.C. section before loading targeted slices.",
        "input_schema": {
            "type": "object",
            "properties": {
                "authority_id": {"type": "string", "minLength": 1},
            },
            "required": ["authority_id"],
        },
        "executor": exec_get_authority_outline,
    },
    "load_authority_bundle": {
        "name": "load_authority_bundle",
        "description": "Load verbatim primary text + matching Official Interpretations + local definitions for an authority or targeted subsection (e.g., authority_id='12cfr:1005.18', subsection='(b)(2)' or '(e)'). Pass subsection to read Official Interpretations for large sections.",
        "input_schema": {
            "type": "object",
            "properties": {
                "authority_id": {"type": "string", "minLength": 1},
                "subsection": {
                    "type": "string",
                    "description": "Optional subsection or nested paragraph to load verbatim without truncation (e.g., 'b', '(b)(2)', 'e').",
                },
                "include_definitions": {"type": "boolean", "default": True},
            },
            "required": ["authority_id"],
        },
        "executor": exec_load_authority_bundle,
    },
    "get_appendix": {
        "name": "get_appendix",
        "description": "Read model disclosure forms and clauses from Regulation Appendix files (e.g., part='1005', form='A-7'; part='1022', form='H-4').",
        "input_schema": {
            "type": "object",
            "properties": {
                "part": {"type": "string", "minLength": 1},
                "form": {"type": "string"},
            },
            "required": ["part"],
        },
        "executor": exec_get_appendix,
    },
    "check_authority_status": {
        "name": "check_authority_status",
        "description": "Check corpus/authority_status.json for VACATED or STAYED rules affecting selected authority IDs.",
        "input_schema": {
            "type": "object",
            "properties": {
                "authority_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
        },
        "executor": exec_check_authority_status,
    },
    "lint_text": {
        "name": "lint_text",
        "description": "Verify CFR/U.S.C. citations in draft text against the corpus. Returns PASS/FAIL.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1},
                "target_label": {"type": "string", "default": "prompt_test"},
                "mode": {"type": "string", "default": "default"},
            },
            "required": ["text"],
        },
        "executor": exec_lint_text,
    },
    "calculate_reg_timeline": {
        "name": "calculate_reg_timeline",
        "description": (
            "Deterministic regulatory calculator for business-day deadlines, cutoff shifts, "
            "Reg E § 1005.6 tiered consumer liability, Reg Z § 1026.52(a) 25% fee caps, "
            "arithmetic expressions, and custom multi-step calculations via locked-down "
            "run_python (no imports needed; pre-loaded with date, timedelta, Decimal, and "
            "business-day helpers). Use instead of mental math."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": [
                        "add_business_days",
                        "count_business_days",
                        "reg_e_liability",
                        "reg_z_fee_cap",
                        "eval_math",
                        "run_python",
                    ],
                },
                "start_date": {"type": "string", "description": "YYYY-MM-DD (for add_business_days / count_business_days)"},
                "end_date": {"type": "string", "description": "YYYY-MM-DD (for count_business_days)"},
                "days": {"type": "integer", "description": "Number of business days to add (for add_business_days)"},
                "cutoff_passed": {"type": "boolean", "default": False, "description": "True if received after cutoff hour (rolls to next business day first)"},
                "include_saturday": {"type": "boolean", "default": False},
                "discovery_date": {"type": "string", "description": "YYYY-MM-DD when consumer learned of loss/theft (for reg_e_liability)"},
                "notice_date": {"type": "string", "description": "YYYY-MM-DD when consumer notified FI (for reg_e_liability)"},
                "statement_date": {"type": "string", "description": "Optional YYYY-MM-DD periodic statement transmittal date (for reg_e_liability)"},
                "transfers": {
                    "type": "array",
                    "description": "Unauthorized transfers for reg_e_liability: [{date: 'YYYY-MM-DD', amount: 800, description?: '...'}]",
                    "items": {
                        "type": "object",
                        "properties": {
                            "date": {"type": "string"},
                            "amount": {"type": "number"},
                            "description": {"type": "string"},
                        },
                        "required": ["date", "amount"],
                    },
                },
                "initial_limit": {"type": "number", "description": "Initial credit limit in dollars (for reg_z_fee_cap)"},
                "fees": {
                    "type": "array",
                    "description": (
                        "Fees for reg_z_fee_cap: [{name: 'Annual fee', amount: 75}] or recurring "
                        "[{name: 'Monthly fee', monthly_amount: 15, start_month: 2, end_month: 12}]. "
                        "Set excluded: true for excluded fees."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "amount": {"type": "number"},
                            "monthly_amount": {"type": "number"},
                            "start_month": {"type": "integer", "default": 1},
                            "end_month": {"type": "integer", "default": 12},
                            "excluded": {"type": "boolean", "default": False},
                            "reason": {"type": "string"},
                        },
                        "required": ["name"],
                    },
                },
                "expression": {"type": "string", "description": "Arithmetic expression for eval_math (e.g. '9000 - 6725')"},
                "code": {
                    "type": "string",
                    "description": (
                        "Sandboxed Python code for run_python (do NOT use import statements). "
                        "Pre-loaded: date, timedelta, Decimal, ceil, floor, sqrt, add_business_days, "
                        "count_business_days, federal_banking_holidays, reg_e_liability, reg_z_fee_cap. "
                        "Returns both printed stdout and the final expression value."
                    ),
                },
            },
            "required": ["operation"],
        },
        "executor": exec_calculate_reg_timeline,
    },
    "apply_memo_patches": {
        "name": "apply_memo_patches",
        "description": (
            "Deterministically apply surgical exact-span JSON patches to a draft legal memo "
            "without rewriting untouched tables, headings, lists, or valid citations. "
            "Runs stale_terms propagation grep (FIXED vs PARTLY_FIXED), same-provision "
            "occurrence scanning, deterministic Citation Diff, Section Coverage Table, "
            "header status normalization, and legal_lint verification."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "draft_text": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Full verbatim draft memo Markdown to patch.",
                },
                "patches": {
                    "type": "array",
                    "description": "Ordered surgical patches to apply.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "Patch ID such as P1, P2"},
                            "section": {"type": "string", "description": "Target section heading"},
                            "find": {"type": "string", "minLength": 1, "description": "Exact verbatim substring in draft_text"},
                            "replace": {"type": "string", "description": "Replacement text"},
                            "reason": {"type": "string", "description": "Brief legal reason for the patch"},
                            "replace_all": {"type": "boolean", "default": False},
                            "stale_terms": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Phrases that should no longer survive elsewhere in the memo; if found, marks patch PARTLY_FIXED.",
                            },
                            "provision": {
                                "type": "string",
                                "description": "Provision key (e.g. '328.102(b)(5)(iv)') to scan across the entire memo for cross-section consistency.",
                            },
                        },
                        "required": ["find", "replace"],
                    },
                },
                "mode": {"type": "string", "default": "general"},
                "skip_lint": {
                    "type": "boolean",
                    "default": False,
                    "description": "Set true during the Substantive Legal Critic pass to skip legal_lint and focus purely on legal patching + propagation.",
                },
            },
            "required": ["draft_text", "patches"],
        },
        "executor": exec_apply_memo_patches,
    },
}


def get_tool_definitions(names) -> List[dict]:
    definitions: List[dict] = []
    for name in names or []:
        entry = TOOL_REGISTRY.get(name)
        if entry is None:
            continue
        definitions.append(
            {
                "name": entry["name"],
                "description": entry["description"],
                "input_schema": entry["input_schema"],
            }
        )
    return definitions


_UNTRUNCATED_TOOLS = frozenset({"apply_memo_patches"})


def _dump_payload(result, max_chars: Optional[int] = _MAX_PAYLOAD_CHARS) -> tuple:
    payload = json.dumps(result, ensure_ascii=False)
    if max_chars is not None and len(payload) > max_chars:
        return payload[:max_chars] + "\n…[truncated]", True
    return payload, False


def execute_tool(name, arguments, ctx) -> dict:
    started = monotonic()
    try:
        entry = TOOL_REGISTRY[name]
        result = entry["executor"](arguments or {}, ctx)
        max_chars = None if name in _UNTRUNCATED_TOOLS else _MAX_PAYLOAD_CHARS
        payload, truncated = _dump_payload(result, max_chars=max_chars)
        return {
            "status": "ok",
            "payload": payload,
            "elapsed_ms": float((monotonic() - started) * 1000.0),
            "truncated": truncated,
        }
    except Exception as exc:
        payload, truncated = _dump_payload(
            {"error": "%s: %s" % (type(exc).__name__, exc)}
        )
        return {
            "status": "error",
            "payload": payload,
            "elapsed_ms": float((monotonic() - started) * 1000.0),
            "truncated": truncated,
        }
