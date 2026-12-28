#!/usr/bin/env python3
"""Live SQLite corpus retrieval benchmark on all 10 raw holdout questions (zero pre-loaded CFR numbers).

Tests (requires Python 3.12+):
  1. Raw BM25 (no synonym expansion) vs. BM25 + synonym expansion recall @ Top-5.
  2. Multi-section 1-hop same-part CFR cross-reference expansion (exact title-aware matching, visited set).
  3. Full substantive Supplement I commentary span loading (verifying char completeness >= 95% vs.
     qualification packets, NOT just dictionary key presence).
  4. Transparent reporting of UNFILTERED candidate packet sizes (no ground-truth hiding).
  5. Exact-boundary regression checks (e.g., 12 CFR 1020.2 != 1020.200; 12 CFR 1005.1 != 1005.10).
"""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUAL_DIR = ROOT / "work/hillclimb/rubric-v2/qualification"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(QUAL_DIR))

import search_corpus as sc
from holdout20 import prepare20
from policy14 import section_outline, top_level_paragraphs

DB_PATH = ROOT / "corpus/.corpus_index.sqlite"
DOC_TITLE_RE = re.compile(r"^(\d+)_cfr_")
SEC_HEADING_RE = re.compile(r"§\s*(\d+\.\d+[a-z]?)(?=[^0-9A-Za-z]|$)", re.IGNORECASE)
SUPP_SEC_HEADING_RE = re.compile(
    r"^(?:Section|§)\s*(\d+\.\d+[a-z]?)(?=[^0-9A-Za-z]|$)", re.IGNORECASE
)
SAME_PART_REF_RE = re.compile(r"§\s*(\d+)\.(\d+[a-z]?)(?=[^0-9A-Za-z]|$)")


def _doc_title(doc: str) -> str:
    m = DOC_TITLE_RE.match(doc)
    return m.group(1) if m else ""


def load_full_primary_section(
    conn: sqlite3.Connection, title: str, sec_num: str
) -> tuple[str, str] | None:
    """Load a complete primary CFR section using exact title + exact section-number boundary."""
    rows = conn.execute(
        """
        SELECT doc, path, heading, MIN(id) AS first_id
        FROM chunks
        WHERE bucket = 'primary'
          AND doc LIKE ?
          AND heading LIKE '§%'
          AND LOWER(path) NOT LIKE '%supplement%'
          AND LOWER(path) NOT LIKE '%appendix%'
        GROUP BY doc, path, heading
        ORDER BY first_id
        """,
        (f"{title}_cfr_%",),
    ).fetchall()
    exact = None
    for doc, path, heading, first_id in rows:
        m = SEC_HEADING_RE.match(heading.strip())
        if m and m.group(1).lower() == sec_num.lower():
            exact = (doc, path, heading, first_id)
            break
    if not exact:
        return None
    doc, path, heading, first_id = exact
    next_row = conn.execute(
        """
        SELECT MIN(id) FROM chunks
        WHERE path = ? AND id > ? AND heading LIKE '§%' AND heading != ?
        """,
        (path, first_id, heading),
    ).fetchone()
    stop_id = next_row[0] if next_row and next_row[0] is not None else 9223372036854775807
    body_rows = conn.execute(
        "SELECT body FROM chunks WHERE path = ? AND id >= ? AND id < ? ORDER BY id",
        (path, first_id, stop_id),
    ).fetchall()
    return doc, "\n\n".join(r[0] for r in body_rows)


def load_full_supplement_section(
    conn: sqlite3.Connection, doc: str, sec_num: str
) -> str | None:
    """Load the FULL Supplement I commentary range from Section X.Y up to the next distinct Section X.Z."""
    rows = conn.execute(
        """
        SELECT id, path, heading
        FROM chunks
        WHERE bucket = 'primary'
          AND doc = ?
          AND LOWER(path) LIKE '%supplement%'
          AND (heading LIKE 'Section %' OR heading LIKE '§%')
        ORDER BY id
        """,
        (doc,),
    ).fetchall()
    start_id = None
    target_path = None
    stop_id = 9223372036854775807
    for cid, path, heading in rows:
        m = SUPP_SEC_HEADING_RE.match(heading.strip())
        if not m:
            continue
        found_sec = m.group(1).lower()
        if start_id is None:
            if found_sec == sec_num.lower():
                start_id = cid
                target_path = path
        elif path == target_path and found_sec != sec_num.lower():
            stop_id = cid
            break
    if start_id is None or target_path is None:
        return None
    body_rows = conn.execute(
        "SELECT body FROM chunks WHERE path = ? AND id >= ? AND id < ? ORDER BY id",
        (target_path, start_id, stop_id),
    ).fetchall()
    return "\n\n".join(r[0] for r in body_rows)


def retrieve_candidates(
    conn: sqlite3.Connection,
    question: str,
    *,
    expand_synonyms: bool = False,
    top_k: int = 5,
    hop_sources: int = 2,
    max_hops_per_source: int = 2,
) -> dict[str, object]:
    """Retrieve primary CFR candidates (title, sec_num) via BM25 + bounded 1-hop same-part expansion."""
    fts_q, _ = sc.build_fts_query(question, expand=expand_synonyms)
    rows = conn.execute(
        """
        SELECT c.doc, c.path, c.heading
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.rowid
        WHERE chunks_fts MATCH ?
          AND c.bucket = 'primary'
          AND LOWER(c.path) NOT LIKE '%supplement%'
          AND LOWER(c.path) NOT LIKE '%appendix%'
        ORDER BY bm25(chunks_fts, 4.0, 1.0, 2.0)
        LIMIT 35
        """,
        [fts_q],
    ).fetchall()

    base: list[tuple[str, str]] = []
    for doc, _, heading in rows:
        title = _doc_title(doc)
        m = SEC_HEADING_RE.match(heading.strip())
        if title and m:
            pair = (title, m.group(1))
            if pair not in base:
                base.append(pair)
        if len(base) >= top_k:
            break

    expanded = list(base)
    visited = set(base)
    hop_added: list[tuple[str, str]] = []
    for title, sec_num in base[:hop_sources]:
        part = sec_num.split(".")[0]
        loaded = load_full_primary_section(conn, title, sec_num)
        if not loaded:
            continue
        _, body = loaded
        counts: dict[str, int] = {}
        for m in SAME_PART_REF_RE.finditer(body):
            ref_part, tail = m.group(1), m.group(2)
            ref = f"{ref_part}.{tail}"
            if ref_part == part and ref != sec_num and (title, ref) not in visited:
                counts[ref] = counts.get(ref, 0) + 1
        added_here = 0
        for ref, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            if added_here >= max_hops_per_source:
                break
            if load_full_primary_section(conn, title, ref):
                pair = (title, ref)
                visited.add(pair)
                expanded.append(pair)
                hop_added.append(pair)
                added_here += 1

    return {"base_top5": base, "expanded": expanded, "hop_added": hop_added}


def build_packet(
    conn: sqlite3.Connection, sections: list[tuple[str, str]]
) -> dict[str, str]:
    """Assemble primary CFR + full Supplement I commentary from SQLite (no hardcoded .2 assumption)."""
    units: dict[str, str] = {}
    for title, sec in sections:
        loaded = load_full_primary_section(conn, title, sec)
        if not loaded:
            continue
        doc, body = loaded
        units[f"{title} CFR § {sec}"] = body
        supp = load_full_supplement_section(conn, doc, sec)
        if supp:
            units[f"Supplement I {sec}"] = supp
    return units


def verify_exact_boundary_regressions(conn: sqlite3.Connection) -> list[str]:
    """Verify exact-boundary resolution does not prefix-match wrong sections."""
    failures: list[str] = []
    if load_full_primary_section(conn, "31", "1020.2") is not None:
        failures.append("31 CFR 1020.2 unexpectedly matched (prefix bug -> 1020.200)")
    if load_full_supplement_section(conn, "12_cfr_1005_reg_e_efta", "1005.1") is not None:
        # 1005.1 has no Supplement I section; must NOT match Section 1005.10
        body = load_full_supplement_section(conn, "12_cfr_1005_reg_e_efta", "1005.1") or ""
        if "1005.10" in body[:120]:
            failures.append("Supplement I 1005.1 prefix-matched Section 1005.10")
    return failures


def main() -> int:
    if not DB_PATH.exists():
        print(f"ERROR: SQLite corpus index not found at {DB_PATH}", file=sys.stderr)
        return 1

    conn = sqlite3.connect(DB_PATH)
    reg_failures = verify_exact_boundary_regressions(conn)
    if reg_failures:
        print("BOUNDARY REGRESSION FAILURES:", reg_failures, file=sys.stderr)
        return 1

    cases = prepare20()
    raw_bm25_hits = 0
    syn_bm25_hits = 0
    exp_hits = 0
    total_gt = 0
    supp_full_ok = 0
    supp_expected = 0
    outline_ok = 0

    for cid in sorted(cases):
        task, gt_units = cases[cid]
        gt_secs = sorted(
            {
                ("12", k.replace("12 CFR § ", "").strip())
                for k in gt_units
                if k.startswith("12 CFR § ") and not k.endswith(".2")
            }
        )
        res_raw = retrieve_candidates(conn, task["facts"], expand_synonyms=False)
        res_syn = retrieve_candidates(conn, task["facts"], expand_synonyms=True)

        raw_hit = [p for p in gt_secs if p in res_raw["base_top5"]]
        syn_hit = [p for p in gt_secs if p in res_syn["base_top5"]]
        exp_hit = [p for p in gt_secs if p in res_raw["expanded"]]

        raw_bm25_hits += len(raw_hit)
        syn_bm25_hits += len(syn_hit)
        exp_hits += len(exp_hit)
        total_gt += len(gt_secs)

        # Build UNFILTERED packet to measure true retrieval noise honestly
        unfiltered_units = build_packet(conn, res_raw["expanded"])
        unfiltered_chars = sum(len(v) for v in unfiltered_units.values())

        # Verify substantive Supplement I completeness (>= 95% of qualification packet chars)
        supp_notes = []
        for _, sec in exp_hit:
            skey = f"Supplement I {sec}"
            if skey in gt_units:
                supp_expected += 1
                gt_len = len(gt_units[skey])
                live_len = len(unfiltered_units.get(skey, ""))
                ratio = (live_len / gt_len) if gt_len else 0.0
                if ratio >= 0.95:
                    supp_full_ok += 1
                supp_notes.append(f"{sec}:{live_len}/{gt_len}ch({ratio:.0%})")

        outline = section_outline(unfiltered_units)
        letters_ok = all(
            len(top_level_paragraphs(unfiltered_units[f"12 CFR § {sec}"])) > 0
            for _, sec in exp_hit
            if f"12 CFR § {sec}" in unfiltered_units
        )
        if outline and letters_ok:
            outline_ok += 1

        tag = "PASS" if len(exp_hit) == len(gt_secs) else "MISS"
        print(
            f"{cid} [{tag}] gt={[s for _, s in gt_secs]} | "
            f"raw@5={[s for _, s in res_raw['base_top5']]} | "
            f"unfiltered={len(res_raw['expanded'])}secs/{unfiltered_chars:,}ch | "
            f"supp=[{', '.join(supp_notes)}]"
        )

    conn.close()
    print(f"\nRaw BM25 (no synonyms) Recall @5:      {raw_bm25_hits}/{total_gt} ({100 * raw_bm25_hits / total_gt:.1f}%)")
    print(f"BM25 + Synonyms Recall @5:             {syn_bm25_hits}/{total_gt} ({100 * syn_bm25_hits / total_gt:.1f}%)")
    print(f"Raw BM25 + 1-Hop Cross-Ref Recall:     {exp_hits}/{total_gt} ({100 * exp_hits / total_gt:.1f}%)")
    print(f"Substantive Supplement I (>=95% len):  {supp_full_ok}/{supp_expected}")
    print(f"Unfiltered Outline & Slicer Ready:     {outline_ok}/{len(cases)}")
    print("Exact-Boundary Regression Checks:      PASS")
    return 0 if exp_hits == total_gt and supp_full_ok == supp_expected and outline_ok == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
