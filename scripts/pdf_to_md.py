#!/usr/bin/env python3
"""Convert PDF files into clean, page-indexed Markdown for local LLM corpus use.

Handles single PDFs or entire folders. Large PDFs (> --chunk-pages, default 60)
are automatically split into 60-page Markdown chunks inside a subfolder so local
agents never overload their context window.

Examples:
    python3 scripts/pdf_to_md.py path/to/manual.pdf --out corpus/exam_manuals
    python3 scripts/pdf_to_md.py corpus/exam_manuals --archive --reindex
    python3 scripts/pdf_to_md.py intake/product_spec.pdf --out intake
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


def slugify(text: str, max_len: int = 64) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:max_len].strip("_") or "document"


def extract_pages(data: bytes) -> list[str]:
    """Read each text layer using macOS PDFKit via the standard library."""
    if sys.platform != "darwin":
        raise RuntimeError("PDF conversion requires macOS PDFKit")
    from ctypes import CDLL, CFUNCTYPE, c_bool, c_char_p, c_size_t, c_void_p

    # objc_msgSend needs a concrete signature for each selector on Apple Silicon.
    objc = CDLL("/usr/lib/libobjc.dylib")
    pdfkit = CDLL("/System/Library/Frameworks/PDFKit.framework/PDFKit")
    get_class = CFUNCTYPE(c_void_p, c_char_p)(("objc_getClass", objc))
    selector = CFUNCTYPE(c_void_p, c_char_p)(("sel_registerName", objc))

    def method(result, *types):
        return CFUNCTYPE(result, c_void_p, c_void_p, *types)(("objc_msgSend", objc))

    send = method(c_void_p)
    pdf_class = get_class(b"PDFDocument")
    if not pdfkit or not pdf_class:
        raise RuntimeError("PDFKit could not load PDFDocument")
    pool = send(get_class(b"NSAutoreleasePool"), selector(b"new"))
    try:
        buf = method(c_void_p, c_char_p, c_size_t)(
            get_class(b"NSData"), selector(b"dataWithBytes:length:"), data, len(data)
        )
        doc = method(c_void_p, c_void_p)(
            send(pdf_class, selector(b"alloc")), selector(b"initWithData:"), buf
        )
        if not doc:
            raise ValueError("Invalid PDF document")
        send(doc, selector(b"autorelease"))
        if method(c_bool)(doc, selector(b"isLocked")):
            raise ValueError("PDF document is locked")
        count = method(c_size_t)(doc, selector(b"pageCount"))
        if not count:
            raise ValueError("PDF has no pages")
        get_page = method(c_void_p, c_size_t)
        utf8 = method(c_char_p)
        pages = []
        for index in range(count):
            page = get_page(doc, selector(b"pageAtIndex:"), index)
            if not page:
                raise ValueError(f"Cannot read PDF page {index + 1}")
            text = send(page, selector(b"string"))
            raw = utf8(text, selector(b"UTF8String")) if text else b""
            pages.append((raw or b"").decode("utf-8").strip())
        return pages
    finally:
        method(None)(pool, selector(b"drain"))


def convert_pdf(
    pdf_path: Path,
    out_dir: Path,
    chunk_pages: int = 60,
    name_override: str | None = None,
) -> list[Path]:
    pages = extract_pages(pdf_path.read_bytes())
    total = len(pages)
    name = slugify(name_override or pdf_path.stem)
    header = f"<!-- Source: {name} ({total} pages, converted from {pdf_path.name}) -->\n\n"
    return write_pages(pages, out_dir, name, header, chunk_pages)


def write_pages(pages: list[str], out_dir: Path, name: str, header: str, chunk_pages: int) -> list[Path]:
    total = len(pages)
    written: list[Path] = []

    if chunk_pages <= 0 or total <= chunk_pages:
        out_dir.mkdir(parents=True, exist_ok=True)
        chunks = [header, f"# {name}\n"]
        for i, txt in enumerate(pages, start=1):
            if txt:
                chunks.append(f"\n## Page {i}\n\n{txt}\n")
        out_path = out_dir / f"{name}.md"
        out_path.write_text("\n".join(chunks), encoding="utf-8")
        return [out_path]

    sub_dir = out_dir / name
    sub_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, total, chunk_pages):
        end = min(start + chunk_pages, total)
        chunks = [header, f"# {name} (Pages {start + 1}–{end})\n"]
        for i in range(start, end):
            txt = pages[i]
            if txt:
                chunks.append(f"\n## Page {i + 1}\n\n{txt}\n")
        out_path = sub_dir / f"pages_{start + 1:04d}_{end:04d}.md"
        out_path.write_text("\n".join(chunks), encoding="utf-8")
        written.append(out_path)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert PDF(s) to page-indexed Markdown.")
    parser.add_argument("target", type=Path, help="Path to a .pdf file or a folder containing .pdf files")
    parser.add_argument("--out", type=Path, help="Output directory (defaults to target's directory)")
    parser.add_argument("--name", help="Optional output base name (single PDF only)")
    parser.add_argument("--chunk-pages", type=int, default=60, help="Split PDFs larger than N pages (0 = single file)")
    parser.add_argument("--archive", action="store_true", help="Move processed PDFs into <out>/_raw_pdfs/")
    parser.add_argument("--reindex", action="store_true", help="Rebuild corpus SQLite FTS5 index after conversion")
    args = parser.parse_args()

    target: Path = args.target
    if not target.exists():
        print(f"ERROR: Not found: {target}", file=sys.stderr)
        return 1

    pdfs = [target] if target.is_file() else sorted(p for p in target.glob("*.pdf") if p.is_file())
    if not pdfs:
        print(f"No PDF files found at {target}", file=sys.stderr)
        return 0

    out_dir = args.out or (target.parent if target.is_file() else target)
    archive_dir = out_dir / "_raw_pdfs" if args.archive else None
    if archive_dir:
        archive_dir.mkdir(parents=True, exist_ok=True)

    for pdf_path in pdfs:
        try:
            files = convert_pdf(
                pdf_path,
                out_dir,
                chunk_pages=args.chunk_pages,
                name_override=args.name if len(pdfs) == 1 else None,
            )
            print(f"OK {pdf_path.name} -> {len(files)} file(s) in {out_dir}")
            if archive_dir and pdf_path.parent != archive_dir:
                dest = archive_dir / f"{slugify(args.name or pdf_path.stem)}.pdf"
                pdf_path.rename(dest)
        except Exception as exc:
            print(f"ERROR {pdf_path.name}: {exc}", file=sys.stderr)

    if args.reindex:
        search_script = Path(__file__).with_name("search_corpus.py")
        if search_script.exists():
            subprocess.run([sys.executable, str(search_script), "--build"], check=False)

    return 0


if __name__ == "__main__":
    sys.exit(main())
