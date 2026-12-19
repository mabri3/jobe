#!/usr/bin/env python3
"""Fetch official eCFR parts (`corpus/primary/`) and federal exam manuals (`corpus/exam_manuals/`).

Converts eCFR XML into subpart-split Markdown and official PDFs (CFPB Supervision
Manual, FTC .com Disclosures, FTC Dark Patterns, Interagency TPRM, FFIEC BSA/AML
CIP/CDD/OFAC/ACH) into clean, grep-friendly Markdown using `pypdf`.

Examples:
    python3 scripts/fetch_ecfr.py --preset fintech --manuals
    python3 scripts/fetch_ecfr.py 12:1005 12:1026
    python3 scripts/fetch_ecfr.py --manuals --skip-existing
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

TITLES_URL = "https://www.ecfr.gov/api/versioner/v1/titles.json"
FULL_URL = "https://www.ecfr.gov/api/versioner/v1/full/{date}/title-{title}.xml?part={part}"

FINTECH_PRESET: list[tuple[int, str, str]] = [
    (12, "1005", "reg_e_efta"),
    (12, "1026", "reg_z_tila"),
    (12, "1002", "reg_b_ecoa"),
    (12, "1016", "reg_p_glba_privacy"),
    (12, "1022", "reg_v_fcra"),
    (12, "1030", "reg_dd_tisa"),
    (12, "1006", "reg_f_fdcpa"),
    (12, "229", "reg_cc_funds_avail"),
    (12, "328", "fdic_signage_advertising"),
    (12, "330", "fdic_deposit_insurance"),
    (16, "314", "ftc_safeguards"),
    (31, "1010", "bsa_general"),
    (31, "1020", "bsa_banks_cip"),
    (31, "1022", "bsa_msb"),
]

# Official supervisory field manuals & guidance PDFs -> corpus/exam_manuals/
EXAM_MANUALS: list[tuple[str, list[str], int]] = [
    (
        "ftc_dotcom_disclosures",
        [
            "https://www.ftc.gov/sites/default/files/attachments/press-releases/ftc-staff-revises-online-advertising-disclosure-guidelines/130312dotcomdisclosures.pdf",
            "https://www.ftc.gov/os/2013/03/130312dotcomdisclosures.pdf",
        ],
        0,
    ),
    (
        "ftc_dark_patterns_report",
        [
            "https://www.ftc.gov/system/files/ftc_gov/pdf/P214800%20Dark%20Patterns%20Report%209.14.2022%20-%20FINAL.pdf",
        ],
        0,
    ),
    (
        "interagency_third_party_risk_mgmt",
        [
            "https://www.federalreserve.gov/supervisionreg/srletters/sr2304a1.pdf",
            "https://www.occ.gov/news-issuances/news-releases/2023/nr-ia-2023-53a.pdf",
            "https://www.fdic.gov/news/press-releases/2023/pr23047a.pdf",
        ],
        0,
    ),
    (
        "ffiec_bsa_cip",
        ["https://bsaaml.ffiec.gov/docs/manual/06_AssessingComplianceWithBSARegulatoryRequirements/01.pdf"],
        0,
    ),
    (
        "ffiec_bsa_cdd",
        ["https://bsaaml.ffiec.gov/docs/manual/06_AssessingComplianceWithBSARegulatoryRequirements/02.pdf"],
        0,
    ),
    (
        "ffiec_bsa_ofac",
        ["https://bsaaml.ffiec.gov/docs/manual/07_OfficeOfForeignAssetsControl/01.pdf"],
        0,
    ),
    (
        "ffiec_bsa_ach",
        ["https://bsaaml.ffiec.gov/docs/manual/09_RisksAssociatedWithMoneyLaunderingAndTerroristFinancing/08.pdf"],
        0,
    ),
    (
        "cfpb_supervision_exam_manual",
        ["https://files.consumerfinance.gov/f/documents/cfpb_supervision-and-examination-manual_2023-01.pdf"],
        60,
    ),
]

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def http_get(url: str) -> bytes:
    proc = subprocess.run(
        [
            "curl",
            "-fsSL",
            "--compressed",
            "--max-time",
            "90",
            "-A",
            BROWSER_UA,
            "-H",
            "Accept: application/pdf,application/xml,application/json,text/html,*/*;q=0.8",
            url,
        ],
        capture_output=True,
    )
    if proc.returncode == 0 and proc.stdout:
        return proc.stdout
    req = urllib.request.Request(
        url,
        headers={"User-Agent": BROWSER_UA, "Accept-Encoding": "gzip"},
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            data = gzip.decompress(data)
        return data


def fetch_first(urls: list[str]) -> tuple[bytes, str]:
    last_err: Exception | None = None
    for url in urls:
        try:
            return http_get(url), url
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"All URLs failed ({last_err})")


def get_title_dates() -> dict[int, str]:
    payload = json.loads(http_get(TITLES_URL).decode("utf-8"))
    dates: dict[int, str] = {}
    for item in payload.get("titles", []):
        num = item.get("number")
        dt = item.get("up_to_date_as_of") or item.get("latest_issue_date")
        if num and dt:
            dates[int(num)] = str(dt)
    return dates


def slugify(text: str, max_len: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:max_len].strip("_") or "section"


def inline_text(elem: ET.Element) -> str:
    parts: list[str] = []
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        tag = child.tag.upper()
        txt = inline_text(child)
        if tag in {"I", "EM"}:
            parts.append(f"*{txt.strip()}*")
        elif tag in {"B", "STRONG"}:
            parts.append(f"**{txt.strip()}**")
        else:
            parts.append(txt)
        if child.tail:
            parts.append(child.tail)
    return re.sub(r"[ \t]+", " ", "".join(parts)).strip()


def render_node(elem: ET.Element, lines: list[str], depth: int = 2) -> None:
    tag = elem.tag.upper()
    if tag == "HEAD":
        txt = inline_text(elem)
        if txt:
            lines.append(f"{'#' * min(depth, 4)} {txt}\n")
        return
    if tag in {"HD1", "HD2", "HD3", "HD4", "HD5"}:
        txt = inline_text(elem)
        if txt:
            level = 3 if tag == "HD1" else 4
            lines.append(f"{'#' * level} {txt}\n")
        return
    if tag in {"P", "FP", "FP-1", "FP-2"}:
        txt = inline_text(elem)
        if txt:
            lines.append(f"{txt}\n")
        return
    if tag == "NOTE":
        txt = inline_text(elem)
        if txt:
            lines.append(f"> {txt}\n")
        return
    if tag.startswith("DIV"):
        next_depth = depth + 1 if elem.attrib.get("TYPE") in {"SUBPART", "SECTION", "APPENDIX"} else depth
        for child in elem:
            render_node(child, lines, next_depth)
        return
    for child in elem:
        render_node(child, lines, depth)


def write_part_markdown(
    xml_bytes: bytes, out_dir: Path, title: int, part: str, date: str, label: str
) -> list[Path]:
    root = ET.fromstring(xml_bytes)
    part_div = next(
        (e for e in root.iter() if e.tag.upper().startswith("DIV") and e.attrib.get("TYPE") == "PART"),
        root,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    header = (
        f"<!-- Source: eCFR Title {title}, Part {part} ({label}), as of {date} -->\n"
        f"<!-- URL: {FULL_URL.format(date=date, title=title, part=part)} -->\n\n"
    )
    sub_units = [
        c for c in part_div
        if c.tag.upper().startswith("DIV") and c.attrib.get("TYPE") in {"SUBPART", "APPENDIX"}
    ]
    if not sub_units:
        lines = [header]
        render_node(part_div, lines, depth=1)
        out_path = out_dir / f"part_{part}.md"
        out_path.write_text("\n".join(lines), encoding="utf-8")
        return [out_path]

    written: list[Path] = []
    head_lines = [header]
    for child in part_div:
        if child not in sub_units:
            render_node(child, head_lines, depth=1)
    if len(head_lines) > 1:
        p0 = out_dir / "00_overview.md"
        p0.write_text("\n".join(head_lines), encoding="utf-8")
        written.append(p0)

    for idx, unit in enumerate(sub_units, start=1):
        head_el = next((c for c in unit if c.tag.upper() == "HEAD"), None)
        head_txt = inline_text(head_el) if head_el is not None else unit.attrib.get("N", f"unit_{idx}")
        lines = [header]
        render_node(unit, lines, depth=2)
        out_path = out_dir / f"{idx:02d}_{slugify(head_txt)}.md"
        out_path.write_text("\n".join(lines), encoding="utf-8")
        written.append(out_path)
    return written


def write_pdf_markdown(pdf_bytes: bytes, manuals_dir: Path, name: str, url: str, chunk_pages: int) -> list[Path]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    total = len(reader.pages)
    header = f"<!-- Source: {name} ({total} pages) -->\n<!-- URL: {url} -->\n\n"
    written: list[Path] = []

    if chunk_pages <= 0 or total <= chunk_pages:
        manuals_dir.mkdir(parents=True, exist_ok=True)
        chunks = [header, f"# {name}\n"]
        for i, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                chunks.append(f"\n## Page {i}\n\n{txt}\n")
        out_path = manuals_dir / f"{name}.md"
        out_path.write_text("\n".join(chunks), encoding="utf-8")
        return [out_path]

    sub_dir = manuals_dir / name
    sub_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, total, chunk_pages):
        end = min(start + chunk_pages, total)
        chunks = [header, f"# {name} (Pages {start + 1}–{end})\n"]
        for i in range(start, end):
            txt = (reader.pages[i].extract_text() or "").strip()
            if txt:
                chunks.append(f"\n## Page {i + 1}\n\n{txt}\n")
        out_path = sub_dir / f"pages_{start + 1:04d}_{end:04d}.md"
        out_path.write_text("\n".join(chunks), encoding="utf-8")
        written.append(out_path)
    return written


def parse_spec(spec: str) -> tuple[int, str, str]:
    if ":" not in spec:
        raise ValueError(f"Expected TITLE:PART (e.g. 12:1005), got {spec!r}")
    t_str, p_str = spec.split(":", 1)
    return int(t_str.strip()), p_str.strip(), f"title_{t_str.strip()}_part_{p_str.strip()}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch eCFR parts and federal exam manuals into corpus/.")
    parser.add_argument("specs", nargs="*", help="Parts as TITLE:PART (e.g. 12:1005 31:1020)")
    parser.add_argument("--preset", choices=["fintech"], help="Fetch the 13-part FinTech eCFR preset")
    parser.add_argument("--manuals", action="store_true", help="Fetch FTC/CFPB/FFIEC/Interagency exam manuals")
    parser.add_argument("--date", help="Pin eCFR date (YYYY-MM-DD); defaults to latest")
    parser.add_argument("--skip-existing", action="store_true", help="Skip parts/manuals already present")
    parser.add_argument("--out", type=Path, default=Path("corpus"), help="Root corpus directory")
    args = parser.parse_args()

    targets: list[tuple[int, str, str]] = []
    if args.preset == "fintech":
        targets.extend(FINTECH_PRESET)
    for spec in args.specs:
        targets.append(parse_spec(spec))

    if not targets and not args.manuals:
        parser.error("Provide --preset fintech, --manuals, or TITLE:PART specs")

    if targets:
        primary_dir = args.out / "primary"
        title_dates = {} if args.date else get_title_dates()
        for title, part, label in targets:
            part_dir = primary_dir / f"{title}_cfr_{part}_{label}"
            if args.skip_existing and part_dir.exists() and any(part_dir.glob("*.md")):
                print(f"[primary] Skipping existing {title} CFR {part} ({label})", file=sys.stderr)
                continue
            date = args.date or title_dates.get(title)
            if not date:
                print(f"SKIP {title} CFR {part}: no date found", file=sys.stderr)
                continue
            url = FULL_URL.format(date=date, title=title, part=part)
            print(f"[primary] Fetching {title} CFR {part} ({label}, {date})...", file=sys.stderr)
            try:
                files = write_part_markdown(http_get(url), part_dir, title, part, date, label)
                print(f"  -> {len(files)} file(s)", file=sys.stderr)
            except Exception as exc:
                print(f"  ERROR {title} CFR {part}: {exc}", file=sys.stderr)

    if args.manuals:
        manuals_dir = args.out / "exam_manuals"
        for name, urls, chunk_pages in EXAM_MANUALS:
            existing_file = manuals_dir / f"{name}.md"
            existing_dir = manuals_dir / name
            if args.skip_existing and (existing_file.exists() or (existing_dir.exists() and any(existing_dir.glob("*.md")))):
                print(f"[manual] Skipping existing {name}", file=sys.stderr)
                continue
            print(f"[manual] Fetching {name}...", file=sys.stderr)
            try:
                pdf_bytes, used_url = fetch_first(urls)
                files = write_pdf_markdown(pdf_bytes, manuals_dir, name, used_url, chunk_pages)
                print(f"  -> {len(files)} file(s)", file=sys.stderr)
            except Exception as exc:
                print(f"  ERROR {name}: {exc}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
