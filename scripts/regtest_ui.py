#!/usr/bin/env python3
"""Local RegTest Web UI server (zero external dependencies, 100% local).

Wires a clean local compliance workbench directly to `scripts/local_pipeline.py`'s
`schema_version: "2.0"` output contract and `corpus/.corpus_index.sqlite`.

Usage:
  FERMION_API_KEY=<your-local-key> python3 scripts/regtest_ui.py --port 8787
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import local_pipeline as lp  # noqa: E402

UI_DIR = ROOT / "ui"
DEFAULT_RUNS_DIR = ROOT / "drafts" / "ui_runs"
DEFAULT_MODELS_YAML = ROOT / "evals" / "models.yaml"
DEFAULT_CORPUS_DIR = ROOT / "corpus"


class RegTestAppState:
    """Thread-safe state for local jobs, saved runs, corpus metadata, and GPU pool."""

    def __init__(
        self,
        *,
        corpus_dir: Path = DEFAULT_CORPUS_DIR,
        runs_dir: Path = DEFAULT_RUNS_DIR,
        models_yaml: Path = DEFAULT_MODELS_YAML,
        pool: lp.ResilientEndpointPool | None = None,
        phase3_runs_root: Path | None = None,
    ) -> None:
        self.corpus_dir = corpus_dir
        self.runs_dir = runs_dir
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.models_yaml = models_yaml
        self.pool = pool or lp.ResilientEndpointPool.from_env(
            None, models_yaml=models_yaml if models_yaml.exists() else None
        )
        self.phase3_runs_root = phase3_runs_root or (ROOT / "evals" / "runs")
        self._lock = threading.Lock()
        self.jobs: dict[str, dict[str, Any]] = {}

    def corpus_stats(self) -> dict[str, Any]:
        db_path = self.corpus_dir / ".corpus_index.sqlite"
        if not db_path.exists():
            return {"indexed": False, "chunks": 0, "authorities": 0, "files": 0}
        try:
            conn = sqlite3.connect(db_path)
            chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            auths = conn.execute("SELECT COUNT(*) FROM authorities").fetchone()[0]
            files = conn.execute("SELECT COUNT(DISTINCT path) FROM chunks").fetchone()[0]
            conn.close()
            return {"indexed": True, "chunks": chunks, "authorities": auths, "files": files}
        except Exception as exc:
            return {"indexed": False, "error": str(exc)}

    def pool_summary(self) -> dict[str, Any]:
        eps = [
            {"name": ep.get("name", "local"), "slots": int(ep.get("slots", 1))}
            for ep in self.pool.endpoints
        ]
        return {"endpoints": eps, "total_slots": self.pool.max_workers}

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        # 1. Saved UI runs (newest first)
        for p in sorted(self.runs_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                items.append({
                    "id": p.stem,
                    "source": "ui",
                    "created_at": data.get("created_at") or datetime.fromtimestamp(
                        p.stat().st_mtime, tz=timezone.utc
                    ).isoformat(timespec="seconds"),
                    "question": str(data.get("question") or "")[:160],
                    "disposition": data.get("disposition", "unknown"),
                    "total_s": (data.get("timings_s") or {}).get("total_s"),
                    "lint_count": len(data.get("lint_errors") or []),
                    "evidence_count": len(data.get("evidence") or []),
                })
            except Exception:
                continue

        # 2. Latest Phase 3 validation run memos (read-only library)
        if self.phase3_runs_root.exists():
            p3_dirs = sorted(
                (d for d in self.phase3_runs_root.glob("phase3_*") if (d / "local_summary.json").exists()),
                key=lambda d: d.stat().st_mtime,
                reverse=True,
            )
            if p3_dirs:
                full_p3 = [d for d in p3_dirs if len(list(d.glob("H*/pipeline.json"))) >= 10]
                latest = full_p3[0] if full_p3 else p3_dirs[0]
                for pfile in sorted(latest.glob("H*/pipeline.json")):
                    cid = pfile.parent.name
                    try:
                        data = json.loads(pfile.read_text(encoding="utf-8"))
                        sel = (data.get("retrieval_diagnostics") or {}).get("selected") or []
                        items.append({
                            "id": f"p3:{latest.name}:{cid}",
                            "source": "phase3",
                            "created_at": latest.name.replace("phase3_", ""),
                            "question": f"{cid} — {', '.join(sel) or 'Phase 3 holdout'}",
                            "disposition": data.get("disposition", "unknown"),
                            "total_s": (data.get("timings_s") or {}).get("total_s"),
                            "lint_count": len(data.get("lint_errors") or []),
                            "evidence_count": len(data.get("evidence") or []),
                        })
                    except Exception:
                        continue
        return items[:limit]

    def load_run(self, run_id: str) -> dict[str, Any] | None:
        if run_id.startswith("p3:"):
            parts = run_id.split(":", 2)
            if len(parts) != 3:
                return None
            _, dir_name, cid = parts
            if "/" in dir_name or ".." in dir_name or "/" in cid or ".." in cid:
                return None
            pfile = self.phase3_runs_root / dir_name / cid / "pipeline.json"
            if not pfile.exists():
                return None
            data = json.loads(pfile.read_text(encoding="utf-8"))
            data.setdefault("question", f"Phase 3 Holdout {cid} ({dir_name})")
            data["ui_run_id"] = run_id
            return data

        if "/" in run_id or ".." in run_id:
            return None
        rfile = self.runs_dir / f"{run_id}.json"
        if not rfile.exists():
            return None
        return json.loads(rfile.read_text(encoding="utf-8"))

    def start_job(self, question: str, *, stage5_auto_patch: bool = False) -> str:
        job_id = str(uuid.uuid4())[:12]
        now = time.monotonic()
        with self._lock:
            self.jobs[job_id] = {
                "job_id": job_id,
                "status": "running",
                "question": question,
                "stage5_auto_patch": stage5_auto_patch,
                "started_mono": now,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "result": None,
                "error": None,
            }

        def _worker() -> None:
            try:
                res = lp.run_local_pipeline(
                    question,
                    self.pool,
                    corpus_dir=self.corpus_dir,
                    stage5_auto_patch=stage5_auto_patch,
                    embed_url="",
                )
                created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                record = {
                    **res,
                    "ui_run_id": job_id,
                    "question": question,
                    "created_at": created_at,
                }
                (self.runs_dir / f"{job_id}.json").write_text(
                    json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                memo = (res.get("memo_markdown") or "").strip()
                if memo:
                    (self.runs_dir / f"{job_id}.md").write_text(memo + "\n", encoding="utf-8")
                with self._lock:
                    self.jobs[job_id]["status"] = "done"
                    self.jobs[job_id]["result"] = record
            except Exception as exc:
                with self._lock:
                    self.jobs[job_id]["status"] = "error"
                    self.jobs[job_id]["error"] = str(exc)

        threading.Thread(target=_worker, daemon=True).start()
        return job_id

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            elapsed = round(time.monotonic() - job["started_mono"], 1)
            return {
                "job_id": job["job_id"],
                "status": job["status"],
                "elapsed_s": elapsed,
                "question": job["question"],
                "result": job["result"],
                "error": job["error"],
            }


def make_handler(state: RegTestAppState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep terminal output quiet unless debugging
            pass

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, path: Path) -> None:
            if not path.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "UI file not found")
                return
            body = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send_html(UI_DIR / "index.html")
                return
            if path == "/api/status":
                self._send_json({
                    "schema_version": "2.0",
                    "engine": "local",
                    "corpus": state.corpus_stats(),
                    "pool": state.pool_summary(),
                })
                return
            if path == "/api/runs":
                self._send_json({"runs": state.list_runs()})
                return
            if path.startswith("/api/runs/"):
                run_id = path[len("/api/runs/"):]
                data = state.load_run(run_id)
                if data is None:
                    self._send_json({"error": "Run not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(data)
                return
            if path.startswith("/api/jobs/"):
                job_id = path[len("/api/jobs/"):]
                job = state.get_job(job_id)
                if job is None:
                    self._send_json({"error": "Job not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(job)
                return
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/run":
                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                self._send_json({"error": "Invalid JSON body"}, HTTPStatus.BAD_REQUEST)
                return
            question = str(payload.get("question") or "").strip()
            if not question:
                self._send_json({"error": "Question is required"}, HTTPStatus.BAD_REQUEST)
                return
            stage5_auto_patch = bool(payload.get("stage5_auto_patch", False))
            job_id = state.start_job(question, stage5_auto_patch=stage5_auto_patch)
            self._send_json({"job_id": job_id, "status": "running"}, HTTPStatus.ACCEPTED)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="RegTest 100% Local Compliance Web UI")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="Bind port (default: 8787)")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_DIR, help="Corpus directory")
    parser.add_argument("--models-config", type=Path, default=DEFAULT_MODELS_YAML, help="Path to models.yaml")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR, help="Directory for saved UI runs")
    args = parser.parse_args()

    state = RegTestAppState(
        corpus_dir=args.corpus.resolve(),
        runs_dir=args.runs_dir.resolve(),
        models_yaml=args.models_config.resolve(),
    )
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    pool = state.pool_summary()
    corpus = state.corpus_stats()
    print(
        f"RegTest Local UI running at http://{args.host}:{args.port}\n"
        f"  Engine: local (schema_version 2.0) | Pool: {pool['total_slots']} slots "
        f"({', '.join(f'{e['name']}:{e['slots']}' for e in pool['endpoints'])})\n"
        f"  Corpus: {corpus.get('files', 0)} files, {corpus.get('authorities', 0):,} authorities",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down RegTest Local UI.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
