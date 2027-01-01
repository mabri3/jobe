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


def _list_subsection_outline(conn: sqlite3.Connection, base_authority_id: str) -> List[dict]:
    """Return child subsection rows and char counts for a parent section."""
    rows = conn.execute(
        "SELECT authority_id, heading, length(body) FROM authorities "
        "WHERE authority_id LIKE ? ORDER BY authority_id",
        (f"{base_authority_id}(%",),
    ).fetchall()
    return [
        {"authority_id": r[0], "heading": r[1] or "", "chars": int(r[2] or 0)}
        for r in rows
    ]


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


def exec_search_corpus(args, ctx) -> dict:
    if _missing_db(ctx):
        return {"error": _MISSING_DB_MESSAGE}
    import search_corpus

    conn = sqlite3.connect(_db_path(ctx))
    try:
        result = search_corpus.hybrid_search(
            conn,
            args["query"],
            bucket=args.get("bucket"),
            doc=args.get("doc"),
            top=int(args.get("top", 6)),
            embed_url=None,
            embed_model="nomic-embed-text",
            no_expand=True,
        )
        hits = []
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
            hits.append(item)
        return {"mode": result.get("mode"), "hits": hits}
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
        out.update({
            "authority_id": base_id,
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
    include_interps = args.get("include_interpretations", True)
    include_defs = args.get("include_definitions", True)

    conn = sqlite3.connect(_db_path(ctx))
    try:
        base_id, extracted_sub = _resolve_authority_id(conn, raw_id)
        if not subsection and extracted_sub:
            subsection = _normalize_subsection_tag(extracted_sub)

        # For top-level subsection like "(b)" or "(e)", query exact subsection row if it exists
        parts = re.findall(r"\([^)]+\)", subsection)
        target_id = f"{base_id}{parts[0]}" if parts else base_id

        bundle = authority_index.load_authority_bundle(conn, target_id)
        if bundle is None and target_id != base_id:
            bundle = authority_index.load_authority_bundle(conn, base_id)
        if bundle is None:
            return {"error": "authority_id not found: %s" % raw_id}

        result = copy.deepcopy(bundle)
        if not include_defs:
            result.pop("local_definitions", None)
            result.pop("prerequisite_scopes", None)

        # If a nested paragraph like "(b)(2)" was requested, slice it cleanly from primary body
        if len(parts) >= 2 and isinstance(result.get("primary"), dict):
            sliced = _extract_nested_paragraph(
                result["primary"].get("body") or "", subsection
            )
            if sliced:
                result["primary"]["body"] = sliced
                result["primary"]["sliced_subsection"] = subsection

        # Filter Official Interpretations to the requested subsection when specified
        if not include_interps:
            result["interpretations"] = []
        elif subsection:
            filtered = _filter_interpretations_for_subsection(
                result.get("interpretations") or [], base_id, subsection
            )
            if filtered:
                result["interpretations"] = filtered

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

        if status_hits or carve_out_warning:
            ordered: Dict[str, Any] = {}
            if status_hits:
                ordered["legal_currency_warnings"] = status_hits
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
        "description": "Load verbatim primary text + matching Official Interpretations + local definitions for an authority or targeted subsection (e.g., authority_id='12cfr:1005.18', subsection='(b)(2)' or '(e)').",
        "input_schema": {
            "type": "object",
            "properties": {
                "authority_id": {"type": "string", "minLength": 1},
                "subsection": {
                    "type": "string",
                    "description": "Optional subsection or nested paragraph to load verbatim without truncation (e.g., 'b', '(b)(2)', 'e').",
                },
                "include_interpretations": {"type": "boolean", "default": True},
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


def _dump_payload(result) -> tuple:
    payload = json.dumps(result, ensure_ascii=False)
    if len(payload) > _MAX_PAYLOAD_CHARS:
        return payload[:_MAX_PAYLOAD_CHARS] + "\n…[truncated]", True
    return payload, False


def execute_tool(name, arguments, ctx) -> dict:
    started = monotonic()
    try:
        entry = TOOL_REGISTRY[name]
        result = entry["executor"](arguments or {}, ctx)
        payload, truncated = _dump_payload(result)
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
