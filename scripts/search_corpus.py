#!/usr/bin/env python3
"""Hybrid local knowledge index (BM25 FTS5 + optional local embeddings via RRF)
and canonical hierarchical `authorities` table.

Zero external DBs: stores chunks, FTS5 index, optional float16 dense vectors,
and hierarchical `authorities` inside `corpus/.corpus_index.sqlite`, plus a
compact `corpus/INDEX.md` catalog.

Usage:
  Build index (atomic temp-DB swap, preserves existing vectors):
    python3 scripts/search_corpus.py --build
  Build Hybrid index (BM25 + local OpenAI-compatible /v1/embeddings endpoint):
    python3 scripts/search_corpus.py --build --embed-url <EMBED_ENDPOINT>
  Search (auto-uses hybrid RRF if vectors + local embed server are available):
    python3 scripts/search_corpus.py "overdraft fee opt-in" --top 5
  Read exact chunk or complete CFR section:
    python3 scripts/search_corpus.py --read 42 --full-section
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import sys
import urllib.request
from pathlib import Path

try:
    from scripts import authority_index
except ImportError:
    import authority_index  # type: ignore[no-redef]

BUCKETS = ("primary", "exam_manuals", "internal")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
MAX_CHUNK_CHARS = 2000  # Fits 100% inside nomic-embed-text-v1.5 (2048-token window)

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could",
    "did", "didn", "do", "does", "for", "from", "get", "got", "had", "has",
    "have", "how", "i", "if", "in", "is", "it", "its", "me", "my", "no", "not",
    "of", "on", "or", "our", "out", "should", "so", "t", "that", "the", "their",
    "them", "there", "these", "they", "this", "to", "us", "was", "we", "were",
    "what", "when", "where", "which", "who", "why", "will", "with", "would", "you", "your",
}

# Zero hardcoded regulation numbers or case-specific aliases (Phase 1 invariant).
SYNONYMS: list[tuple[tuple[str, ...], str]] = []

DEFAULT_EMBED_HOST = "127.0.0.1"
DEFAULT_EMBED_PORT = 8081


def default_embed_url() -> str:
    return os.environ.get("CORPUS_EMBED_URL") or (
        "http://" + DEFAULT_EMBED_HOST + ":" + str(DEFAULT_EMBED_PORT) + "/v1/embeddings"
    )


def log_trace(corpus_dir: Path, record: dict[str, object], enabled: bool = False) -> None:
    """Query trace logging is OFF by default for client-question privacy.
    Enable explicitly via --trace or CORPUS_TRACE=1.
    """
    env_flag = os.environ.get("CORPUS_TRACE", "0")
    if not enabled and env_flag != "1":
        return
    if env_flag == "0" and not enabled:
        return
    try:
        trace_path = corpus_dir / ".search_trace.jsonl"
        entry = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            **record,
        }
        with trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def iter_markdown_files(corpus_dir: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for bucket in BUCKETS:
        bdir = corpus_dir / bucket
        if not bdir.exists():
            continue
        for md in sorted(bdir.rglob("*.md")):
            if any(part.startswith("_") for part in md.relative_to(corpus_dir).parts):
                continue
            found.append((bucket, md))
    return found


def split_into_chunks(md_path: Path, rel_path: str, bucket: str) -> list[tuple[str, str, str, str, int, int, str]]:
    lines = md_path.read_text(encoding="utf-8", errors="replace").splitlines()
    doc_name = md_path.parent.name if md_path.parent.name not in BUCKETS else md_path.stem
    chunks: list[tuple[str, str, str, str, int, int, str]] = []
    cur_heading, cur_start, buf, buf_chars = md_path.stem, 1, [], 0

    def flush(end_line: int) -> None:
        nonlocal buf, buf_chars
        text = "\n".join(buf).strip()
        if text:
            chunks.append((bucket, doc_name, rel_path, cur_heading, cur_start, end_line, text))
        buf, buf_chars = [], 0

    for idx, line in enumerate(lines, start=1):
        m = HEADING_RE.match(line)
        if m:
            flush(idx - 1)
            cur_heading, cur_start, buf, buf_chars = m.group(2).strip(), idx, [line], len(line)
            continue
        if buf_chars + len(line) > MAX_CHUNK_CHARS and buf:
            flush(idx - 1)
            cur_start = idx
        buf.append(line)
        buf_chars += len(line) + 1
    flush(len(lines))
    return chunks


def fetch_embeddings(texts: list[str], embed_url: str, model: str, timeout: int = 120) -> list[list[float]]:
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    req = urllib.request.Request(embed_url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    items = sorted(data["data"], key=lambda x: x["index"])
    return [item["embedding"] for item in items]


def write_index_md(
    corpus_dir: Path,
    files: list[tuple[str, Path]],
    chunk_count: int,
    authority_count: int,
    has_vectors: bool,
) -> Path:
    by_bucket: dict[str, dict[str, list[Path]]] = {b: {} for b in BUCKETS}
    for bucket, md in files:
        key = md.parent.name if md.parent.name != bucket else md.stem
        by_bucket[bucket].setdefault(key, []).append(md)

    mode = "Hybrid (BM25 + Dense Vectors)" if has_vectors else "Raw BM25"
    lines = [
        "# Corpus Knowledge Index",
        "",
        f"Indexed **{len(files)} Markdown files** into **{chunk_count:,} chunks** and **{authority_count:,} hierarchical authorities** (`corpus/.corpus_index.sqlite`, mode: {mode}).",
        "",
        "## Agent Retrieval Protocol (Do Not Bulk-Read Regulations)",
        '1. Search first: `python3 scripts/search_corpus.py "<keywords or plain-English question>" --top 6`',
        "   - Filter by source: `--bucket primary` (eCFR/USC), `--bucket exam_manuals` (CFPB/FTC/FFIEC/TPRM), or `--bucket internal`.",
        "   - Filter by doc/part: `--doc 1005` or `--doc ftc_dotcom`.",
        "2. Read full primary CFR sections: `python3 scripts/search_corpus.py --read <chunk_id> --full-section`.",
        "",
    ]
    labels = {
        "primary": "## Primary Regulations & Statutes (`corpus/primary/`)",
        "exam_manuals": "## Supervisory & Exam Manuals (`corpus/exam_manuals/`)",
        "internal": "## Internal Policies & Precedents (`corpus/internal/`)",
    }
    for bucket in BUCKETS:
        docs = by_bucket[bucket]
        if not docs:
            continue
        lines.append(labels[bucket])
        for doc_name, paths in sorted(docs.items()):
            total_kb = sum(p.stat().st_size for p in paths) / 1024
            rel_base = paths[0].parent.relative_to(corpus_dir) if len(paths) > 1 else paths[0].relative_to(corpus_dir)
            lines.append(f"- `{doc_name}` — {len(paths)} file(s), {total_kb:,.0f} KB (`corpus/{rel_base}`)")
        lines.append("")

    index_path = corpus_dir / "INDEX.md"
    index_path.write_text("\n".join(lines), encoding="utf-8")
    return index_path


def _embed_rows(conn: sqlite3.Connection, rows: list[tuple[int, str, str, str]], embed_url: str, embed_model: str, already: int, total: int) -> None:
    batch_size = 32
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        texts = [f"search_document: {doc} | {heading}\n{body[:5500]}" for _, doc, heading, body in batch]
        vecs = fetch_embeddings(texts, embed_url, embed_model)
        to_insert = []
        for (cid, _, _, _), v in zip(batch, vecs, strict=True):
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            blob = struct.pack(f"<{len(v)}e", *(x / norm for x in v))
            to_insert.append((cid, len(v), blob))
        conn.executemany("INSERT OR REPLACE INTO chunk_vectors (chunk_id, dim, vec) VALUES (?, ?, ?)", to_insert)
        conn.commit()
        if (i // batch_size) % 10 == 0 or i + batch_size >= len(rows):
            print(f"  embedded {already + min(i + batch_size, len(rows)):,}/{total:,}", file=sys.stderr, flush=True)


def _chunk_key(path: str, heading: str, start_line: int, end_line: int, body: str) -> tuple[str, str, int, int, str]:
    return (path, heading, start_line, end_line, hashlib.sha256(body.encode("utf-8")).hexdigest())


def _carry_over_vectors(old_db_path: Path, new_conn: sqlite3.Connection) -> int:
    """Copy matching precomputed dense vectors from existing DB into temp DB."""
    if not old_db_path.exists():
        return 0
    try:
        old_conn = sqlite3.connect(old_db_path)
        has_vec_table = old_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_vectors'"
        ).fetchone()
        if not has_vec_table:
            old_conn.close()
            return 0
        old_vecs: dict[tuple[str, str, int, int, str], tuple[int, bytes]] = {}
        for path, heading, sline, eline, body, dim, vec in old_conn.execute(
            """
            SELECT c.path, c.heading, c.start_line, c.end_line, c.body, v.dim, v.vec
            FROM chunks c
            JOIN chunk_vectors v ON v.chunk_id = c.id
            """
        ):
            old_vecs[_chunk_key(path, heading, sline, eline, body)] = (dim, vec)
        old_conn.close()
    except Exception:
        return 0

    if not old_vecs:
        return 0

    to_insert: list[tuple[int, int, bytes]] = []
    for cid, path, heading, sline, eline, body in new_conn.execute(
        "SELECT id, path, heading, start_line, end_line, body FROM chunks"
    ):
        hit = old_vecs.get(_chunk_key(path, heading, sline, eline, body))
        if hit is not None:
            to_insert.append((cid, hit[0], hit[1]))

    if to_insert:
        new_conn.executemany(
            "INSERT OR REPLACE INTO chunk_vectors (chunk_id, dim, vec) VALUES (?, ?, ?)",
            to_insert,
        )
        new_conn.commit()
    return len(to_insert)


def build_index(
    corpus_dir: Path,
    db_path: Path,
    embed_url: str | None,
    embed_model: str,
    validate: bool | None = None,
) -> None:
    if validate is None:
        default_corpus = (Path(__file__).resolve().parents[1] / "corpus").resolve()
        validate = corpus_dir.resolve() == default_corpus
    """Build SQLite index into a temp file, validate invariants, and atomically swap."""
    files = iter_markdown_files(corpus_dir)
    tmp_path = db_path.with_suffix(".sqlite.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    conn = sqlite3.connect(tmp_path)
    try:
        conn.execute(
            """
            CREATE TABLE chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bucket TEXT NOT NULL, doc TEXT NOT NULL, path TEXT NOT NULL,
                heading TEXT NOT NULL, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL,
                body TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE chunks_fts USING fts5(
                heading, body, doc,
                content='chunks', content_rowid='id', tokenize='porter unicode61'
            )
            """
        )
        conn.execute(
            "CREATE TABLE chunk_vectors (chunk_id INTEGER PRIMARY KEY, dim INTEGER NOT NULL, vec BLOB NOT NULL)"
        )

        all_rows: list[tuple[str, str, str, str, int, int, str]] = []
        for bucket, md in files:
            rel_path = str(md.relative_to(corpus_dir.parent))
            all_rows.extend(split_into_chunks(md, rel_path, bucket))

        conn.executemany(
            "INSERT INTO chunks (bucket, doc, path, heading, start_line, end_line, body) VALUES (?, ?, ?, ?, ?, ?, ?)",
            all_rows,
        )
        conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
        conn.commit()

        # Build canonical hierarchical authorities table
        authority_count = authority_index.build_authorities_table(conn, corpus_dir, files)

        # Preserve existing dense vectors when rebuilding without --embed-url
        carried_vecs = 0
        has_vectors = False
        if embed_url:
            rows = conn.execute("SELECT id, doc, heading, body FROM chunks ORDER BY id").fetchall()
            print(f"Embedding {len(rows):,} chunks (100% body coverage) via {embed_url}...", file=sys.stderr, flush=True)
            _embed_rows(conn, rows, embed_url, embed_model, 0, len(rows))
            has_vectors = True
        else:
            carried_vecs = _carry_over_vectors(db_path, conn)
            has_vectors = carried_vecs > 0

        if validate:
            errors = authority_index.validate_authority_db(conn)
            if errors:
                raise RuntimeError(
                    "Authority DB validation failed; active DB left untouched:\n- "
                    + "\n- ".join(errors)
                )

        conn.close()
        os.replace(tmp_path, db_path)
    except Exception:
        conn.close()
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    index_md = write_index_md(corpus_dir, files, len(all_rows), authority_count, has_vectors)
    vec_note = f"yes ({carried_vecs:,} preserved)" if carried_vecs else ("yes" if has_vectors else "no")
    print(
        f"Indexed {len(files)} files -> {len(all_rows):,} chunks, {authority_count:,} authorities "
        f"in {db_path} (vectors={vec_note})"
    )
    print(f"Wrote catalog -> {index_md}")


def resume_embeddings(corpus_dir: Path, db_path: Path, embed_url: str, embed_model: str) -> None:
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT c.id, c.doc, c.heading, c.body FROM chunks c "
        "LEFT JOIN chunk_vectors v ON v.chunk_id = c.id "
        "WHERE v.chunk_id IS NULL ORDER BY c.id"
    ).fetchall()
    total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    auth_count = conn.execute("SELECT COUNT(*) FROM authorities").fetchone()[0]
    already = total_chunks - len(rows)
    print(f"Resuming embeddings: {already:,} done, {len(rows):,} remaining...", file=sys.stderr, flush=True)
    _embed_rows(conn, rows, embed_url, embed_model, already, total_chunks)
    conn.close()
    files = iter_markdown_files(corpus_dir)
    write_index_md(corpus_dir, files, total_chunks, auth_count, True)
    print(f"Complete: {total_chunks:,} chunks indexed with vectors in {db_path}")


def build_fts_query(raw: str, expand: bool = False) -> tuple[str, list[str]]:
    """Build FTS5 OR query from raw question terms (zero hardcoded CFR aliases)."""
    extra: list[str] = []
    if expand and SYNONYMS:
        low = raw.lower()
        for triggers, expansion in SYNONYMS:
            if any(t in low for t in triggers):
                extra.append(expansion)
    combined = f"{raw} {' '.join(extra)}" if extra else raw
    tokens = re.findall(r"[A-Za-z0-9_.§]+", combined)
    terms: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        t = tok.lstrip("§").strip(".").replace('"', "")
        tl = t.lower()
        if not t or tl in STOPWORDS or (len(t) == 1 and not t.isdigit()):
            continue
        if tl not in seen:
            seen.add(tl)
            terms.append(f'"{t}"')
    return (" OR ".join(terms) if terms else f'"{raw}"'), extra


def hybrid_search(
    conn: sqlite3.Connection,
    query: str,
    bucket: str | None = None,
    doc: str | None = None,
    top: int = 6,
    embed_url: str | None = None,
    embed_model: str = "nomic-embed-text",
    query_vector: list[float] | None = None,
    no_expand: bool = True,
) -> dict[str, object]:
    """Programmatic BM25 + optional Dense Vector RRF search."""
    fts_q, expansions = build_fts_query(query, expand=not no_expand)
    where, params = ["chunks_fts MATCH ?"], [fts_q]
    if bucket:
        where.append("c.bucket = ?")
        params.append(bucket)
    if doc:
        where.append("c.doc LIKE ?")
        params.append(f"%{doc}%")
    params.append(max(top * 5, 30))

    bm25_rows = conn.execute(
        f"""
        SELECT c.id, snippet(chunks_fts, 1, '[', ']', ' ... ', 28) AS snip
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.rowid
        WHERE {' AND '.join(where)}
        ORDER BY bm25(chunks_fts, 4.0, 1.0, 2.0)
        LIMIT ?
        """,
        params,
    ).fetchall()

    scores: dict[int, float] = {}
    bm25_ranks: dict[int, int] = {}
    vec_ranks: dict[int, int] = {}
    snippets: dict[int, str] = {}
    for rank, (cid, snip) in enumerate(bm25_rows, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (60.0 + rank)
        bm25_ranks[cid] = rank
        snippets[cid] = snip or ""

    used_hybrid = False
    vec_count = conn.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0]
    raw_q = query_vector
    if raw_q is None and vec_count > 0:
        active_embed_url = default_embed_url() if embed_url is None else embed_url
        if active_embed_url:
            try:
                raw_q = fetch_embeddings([f"search_query: {query}"], active_embed_url, embed_model, timeout=5)[0]
            except Exception as exc:
                print(f"[warn] Embedding lookup skipped ({exc}); using BM25 only.", file=sys.stderr)

    if raw_q is not None and vec_count > 0:
        v_where, v_params = [], []
        if bucket:
            v_where.append("c.bucket = ?")
            v_params.append(bucket)
        if doc:
            v_where.append("c.doc LIKE ?")
            v_params.append(f"%{doc}%")
        clause = f"WHERE {' AND '.join(v_where)}" if v_where else ""
        v_rows = conn.execute(
            f"SELECT v.chunk_id, v.vec FROM chunk_vectors v JOIN chunks c ON c.id = v.chunk_id {clause}",
            v_params,
        ).fetchall()
        if v_rows:
            cids = [r[0] for r in v_rows]
            top_k = max(top * 5, 30)
            norm = math.sqrt(sum(x * x for x in raw_q)) or 1.0
            q_list = [x / norm for x in raw_q]
            fmt = f"<{len(q_list)}e"
            scored = [
                (sum(a * b for a, b in zip(q_list, struct.unpack(fmt, r[1]), strict=True)), idx)
                for idx, r in enumerate(v_rows)
            ]
            scored.sort(key=lambda t: t[0], reverse=True)
            top_idx = [idx for _, idx in scored[:top_k]]
            for rank, idx in enumerate(top_idx, start=1):
                cid = cids[idx]
                scores[cid] = scores.get(cid, 0.0) + 1.0 / (60.0 + rank)
                vec_ranks[cid] = rank
            used_hybrid = True

    ranked_ids = sorted(scores, key=lambda cid: scores[cid], reverse=True)[:top]
    hits: list[dict[str, object]] = []
    for cid in ranked_ids:
        bkt, dname, path, heading, sline, eline, body = conn.execute(
            "SELECT bucket, doc, path, heading, start_line, end_line, body FROM chunks WHERE id = ?",
            (cid,),
        ).fetchone()
        hits.append({
            "id": cid,
            "bucket": bkt,
            "doc": dname,
            "path": path,
            "heading": heading,
            "start_line": sline,
            "end_line": eline,
            "snippet": re.sub(r"\s+", " ", snippets.get(cid) or body[:220]).strip(),
            "bm25_rank": bm25_ranks.get(cid),
            "vec_rank": vec_ranks.get(cid),
            "rrf_score": scores[cid],
        })

    return {
        "mode": "hybrid-rrf" if used_hybrid else "bm25",
        "expansions": expansions,
        "hits": hits,
    }


def search_index(
    corpus_dir: Path, db_path: Path, query: str, bucket: str | None, doc: str | None, top: int,
    embed_url: str | None, embed_model: str, no_expand: bool, trace_enabled: bool,
) -> int:
    if not db_path.exists():
        print("Index not found. Run: python3 scripts/search_corpus.py --build", file=sys.stderr)
        return 1

    conn = sqlite3.connect(db_path)
    result = hybrid_search(
        conn, query, bucket=bucket, doc=doc, top=top,
        embed_url=embed_url, embed_model=embed_model, no_expand=no_expand,
    )
    conn.close()

    mode_tag = str(result["mode"])
    hits = result["hits"]
    if not hits:
        log_trace(corpus_dir, {"action": "search", "query": query, "bucket": bucket, "doc": doc, "mode": mode_tag, "hits": []}, trace_enabled)
        print(f"No hits for {query!r}.")
        return 0

    for h in hits:
        print(f"[id={h['id']}] ({h['bucket']}/{h['doc']}) {h['path']}:{h['start_line']}-{h['end_line']} | {h['heading']}")
        print(f"    {h['snippet']}")

    log_trace(
        corpus_dir,
        {"action": "search", "query": query, "bucket": bucket, "doc": doc, "mode": mode_tag, "hits": hits},
        trace_enabled,
    )
    return 0


def read_target(corpus_dir: Path, db_path: Path, target: str, root_dir: Path, full_section: bool, trace_enabled: bool) -> int:
    if target.isdigit():
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT path, heading, start_line, end_line, body FROM chunks WHERE id = ?", (int(target),)).fetchone()
        if not row:
            conn.close()
            print(f"Chunk id={target} not found.", file=sys.stderr)
            return 1
        path, heading, sline, eline, body = row
        siblings = conn.execute(
            "SELECT id, start_line, end_line, body FROM chunks WHERE path = ? AND heading = ? ORDER BY id",
            (path, heading),
        ).fetchall()
        conn.close()
        if full_section and len(siblings) > 1:
            start_all, end_all = siblings[0][1], siblings[-1][2]
            ids_str = f"{siblings[0][0]}..{siblings[-1][0]}"
            combined = "\n\n".join(r[3] for r in siblings)
            print(f"=== {path}:{start_all}-{end_all} | {heading} [FULL SECTION: {len(siblings)} chunks, ids {ids_str}] ===\n\n{combined}")
            log_trace(corpus_dir, {"action": "read", "target": int(target), "full_section": True, "chunk_ids": [r[0] for r in siblings], "path": path, "heading": heading}, trace_enabled)
            return 0
        print(f"=== {path}:{sline}-{eline} | {heading} ===\n\n{body}")
        if len(siblings) > 1:
            ids_list = ", ".join(str(r[0]) for r in siblings)
            print(f"\n[NOTE: This section spans {len(siblings)} chunks (ids: {ids_list}). Run --read {target} --full-section to read all provisos and subsections.]")
        log_trace(corpus_dir, {"action": "read", "target": int(target), "full_section": False, "chunk_ids": [int(target)], "path": path, "heading": heading}, trace_enabled)
        return 0

    if ":" in target:
        path_str, span = target.rsplit(":", 1)
        m = re.match(r"^(\d+)-(\d+)$", span)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            p = Path(path_str) if Path(path_str).is_absolute() else root_dir / path_str
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            print(f"=== {path_str}:{start}-{end} ===\n")
            print("\n".join(lines[max(0, start - 1) : end]))
            log_trace(corpus_dir, {"action": "read", "target": target, "full_section": False, "path": path_str}, trace_enabled)
            return 0

    print(f"Invalid --read target {target!r}. Use a chunk ID or path:start-end.", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Hybrid local knowledge index (BM25 + 100%-coverage local embeddings) + hierarchical authorities.")
    parser.add_argument("query", nargs="?", help="Plain-English question, keywords, or CFR/USC section")
    parser.add_argument("--build", action="store_true", help="Build/rebuild index atomically via temp DB and corpus/INDEX.md")
    parser.add_argument("--resume-embed", action="store_true", help="Embed only chunks missing vectors in SQLite")
    parser.add_argument("--bucket", choices=BUCKETS, help="Filter search to one corpus bucket")
    parser.add_argument("--doc", help="Filter search to doc names containing substring")
    parser.add_argument("--top", type=int, default=6, help="Max search hits (default: 6)")
    parser.add_argument("--read", metavar="TARGET", help="Read exact chunk by ID or path:start-end")
    parser.add_argument("--full-section", action="store_true", help="Return all sibling chunks sharing the same section heading")
    parser.add_argument("--embed-url", default=os.environ.get("CORPUS_EMBED_URL"), help="OpenAI-compatible /v1/embeddings URL")
    parser.add_argument("--embed-model", default=os.environ.get("CORPUS_EMBED_MODEL", "nomic-embed-text"), help="Embedding model name")
    parser.add_argument("--no-expand", action="store_true", help="Disable query expansion (default behavior; zero hardcoded aliases)")
    parser.add_argument("--trace", action="store_true", help="Opt-in JSONL logging to corpus/.search_trace.jsonl")
    parser.add_argument("--no-trace", action="store_true", help="Disable JSONL logging (default)")
    parser.add_argument("--corpus", type=Path, default=Path("corpus"), help="Path to corpus directory")
    args = parser.parse_args()

    corpus_dir = args.corpus.resolve()
    db_path = corpus_dir / ".corpus_index.sqlite"
    trace_enabled = bool(args.trace and not args.no_trace)

    if args.build:
        build_index(corpus_dir, db_path, args.embed_url, args.embed_model)
        if not args.query and not args.read:
            return 0
    if args.resume_embed:
        resume_embeddings(corpus_dir, db_path, args.embed_url or default_embed_url(), args.embed_model)
        if not args.query and not args.read:
            return 0
    if args.read:
        return read_target(corpus_dir, db_path, args.read, corpus_dir.parent, args.full_section, trace_enabled)
    if args.query:
        return search_index(corpus_dir, db_path, args.query, args.bucket, args.doc, args.top, args.embed_url, args.embed_model, True, trace_enabled)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
