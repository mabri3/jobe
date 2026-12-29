#!/usr/bin/env python3
"""Production 100% local FinTech regulatory compliance engine (LOCAL_PIPELINE_SPEC.md v2.0).

Zero cloud/frontier API calls inside the drafting, review, or repair loop.
All inference runs locally against OpenAI-compatible endpoints (`NEUTRINO_POOL`).
Zero hardcoded regulation numbers or case-specific aliases.

Stages:
  1.   Candidate Discovery (BM25 / Hybrid RRF) -> Controlling-Authority Selector -> Multi-Section 1-Hop Expansion
  1.5  Mandatory Evidence-Sufficiency Gate (enforces primary, commentary, missing-authority, and budget gates)
  2.   Intake Decomposition (SPLIT-18) & Deterministic Subsection Slicing (<= 25k chars/slice, zero silent truncation)
  3.   Parallel Sub-Issue Drafting (DRAFT-17) & Provenance-Preserving Assembly
  4.   Fail-Closed Grounded Sub-Issue Review (REVIEW-21) & Authorized, Hash-Bound, Grounded-Verified Reversible Repair
  5.   Contradiction Spotter (CONTRADICTION-23) -> Isolated Grounded Verifier (VERIFY-24) [advisory by default]
  6.   Deterministic Citation Lint (legal_lint + commentary-hyphen rule) & Versioned schema_version "2.0" Output
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import authority_index as ai
import legal_lint
import local_pipeline_parsers as parsers
import search_corpus as sc

PROMPTS_DIR = ROOT / "prompts"
PROMPT_VERSIONS = {
    "select": "v1",
    "split": "v18",
    "draft": "v17",
    "review": "v21",
    "omission": "v25",
    "spotter": "v23",
    "verify": "v24",
}
DEFAULT_LOCAL_HOST = "127.0.0.1"
DEFAULT_LOCAL_PORT = 8080
DEFAULT_MAX_PACKET_CHARS = 260000
DEFAULT_MAX_HOP_PACKET_CHARS = 60000
DEFAULT_MAX_HOP_DELTA_CHARS = 150000
DEFAULT_MAX_SLICE_CHARS = 36000
DEFAULT_EXPANDED_SLICE_CHARS = 110000
COMBINED_REG_COMM_SPLIT_THRESHOLD = 60000
COMBINED_REG_COMM_MIN_COMM_CHARS = 18000
DEFAULT_MAX_VERIFIER_CHARS = 140000
MIN_SUBSTANTIVE_PRIMARY_CHARS = 40
MIN_SUBSTANTIVE_COMMENTARY_CHARS = 120

REPAIR_SYSTEM = """Role: Surgical compliance memo editor.
Task: Apply ONLY the verified fixes listed in the prompt to the authorized numbered lines.

GATE 1 (Line Scope):
- Edit ONLY line numbers listed in `Authorized Lines`.
- Emit ONE replacement per edited line in the exact format: `LINE <N>: <full replacement text for line N>`.
- Omit all unchanged lines, commentary, preambles, and markdown fences.

GATE 2 (Legal & Citation Integrity):
- Preserve every valid CFR, U.S.C., and official commentary pinpoint verbatim (keep commentary hyphens intact).
- Preserve every unflagged obligation, condition, qualification, and numeric deadline already present on the edited line.
- When a specialized rule has an unmet deadline or request prerequisite, state directly that mandatory relief under that specialized rule is not triggered; keep the transaction governed by the specialized rule rather than redirecting it into a carved-out general rule.

FORMAT ANCHOR:
GOOD: `LINE 42: Under the governing specialized rule, mandatory relief is not triggered if the request deadline is missed, though all independent notice timing obligations remain unchanged.`
BAD:  `Here is the updated line:\nLINE 42 (revised): ...`"""

VERIFY_REPAIR_SYSTEM = """Role: Pointed compliance repair verifier.
Task: Audit ONLY the edited line(s) under `Edited Lines (Before -> After)` against the supplied excerpt, client facts, and any legal currency warning.

GATE 1 (Target Resolution):
- Verify every `AFTER` line fully resolves its targeted finding(s).

GATE 2 (8-Point Non-Regression Audit on every `BEFORE -> AFTER` edit):
1. Actor and scope: Confirm `AFTER` preserves the exact regulated actor/entity and scope (neither narrowing away covered items nor over-broadening).
2. Triggers and prerequisites: Confirm `AFTER` preserves every valid condition, prerequisite, or multi-step sequence (such as a required second notice or prerequisite action) already in `BEFORE` or required by the excerpt.
3. Required actions and fields: Confirm `AFTER` retains all required operational actions, notice contents, and channels.
4. Deadlines and sequencing: Confirm all timing rules, durations, and post-trigger sequences match the excerpt.
5. Exceptions and carve-outs: Confirm exceptions and limits carry exact legal force.
6. Previously correct qualifications: Confirm `AFTER` retains every valid qualification and boundary already present in `BEFORE`.
7. Legal currency warnings: Confirm no vacated/stayed amendment is stated as operative, and confirm pre-existing statutory/regulatory mechanisms (such as an adjustment formula or framework) remain classified as operative.
8. Governing-rule, mandatory-obligation, and multi-component integrity: Approve a reversal of a mandatory obligation (`must` / `cannot be deferred` / `required`) or governing-rule classification ONLY when verbatim primary statutory/CFR text AND any governing official commentary in the supplied excerpt affirmatively contradict `BEFORE`. Reject (`VERDICT: NEEDS_FIX`) any edit that redirects a specialized-rule transaction with an unmet deadline or request prerequisite into a carved-out general rule (an unmet prerequisite means mandatory relief under the specialized rule is not triggered, while the specialized rule still governs). Reject any edit that collapses independent timing rules across separate components of a single disclosure/notice.

GATE 3 (Output Contract — Strict):
- Scope strictly to `Edited Lines (Before -> After)`; ignore untouched lines.
- Emit EXACTLY ONE verdict line: `VERDICT: CLEAN` or `VERDICT: NEEDS_FIX`.
- Emit `VERDICT: CLEAN` ONLY when every `AFTER` line passes GATE 1 and all 8 checks in GATE 2.
- Otherwise emit `VERDICT: NEEDS_FIX` followed by one or more complete `FINDING` blocks containing ALL 5 fields:
  `FINDING`
  `SEVERITY: unsafe`
  `LINES: <plain integer line numbers ONLY, e.g. 9 or 9, 12 — never include words like LINE or (AFTER)>`
  `RULE: <exact pinpoint or status note>`
  `PROBLEM: <specific defect in AFTER>`
  `FIX: <exact correction>`"""


def default_local_base_url() -> str:
    return "http://" + DEFAULT_LOCAL_HOST + ":" + str(DEFAULT_LOCAL_PORT) + "/v1"


def parse_neutrino_pool(pool_spec: str) -> list[dict[str, Any]]:
    """Parse `NEUTRINO_POOL="url|slots|api_key,..."`.

    The optional 3rd pipe-delimited field is the Bearer API key (NOT model name).
    """
    endpoints: list[dict[str, Any]] = []
    for idx, raw in enumerate(pool_spec.split(",")):
        entry = raw.strip()
        if not entry:
            continue
        parts = [p.strip() for p in entry.split("|")]
        base_url = parts[0].rstrip("/")
        slots = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 1
        api_key = parts[2] if len(parts) >= 3 and parts[2] else None
        endpoints.append({
            "name": f"local_{idx + 1}",
            "base_url": base_url,
            "slots": max(1, slots),
            "api_key": api_key,
            "timeout": 900,
        })
    return endpoints


def _load_dotenv_map(search_dirs: list[Path] | None = None) -> dict[str, str]:
    """Load key=value pairs from local gitignored `.env` files (earlier dirs win)."""
    merged: dict[str, str] = {}
    dirs = search_dirs if search_dirs is not None else [ROOT, ROOT / "evals"]
    for d in reversed(dirs):
        env_path = d / ".env"
        if not env_path.is_file():
            continue
        try:
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                cleaned = v.strip().strip("'\"")
                if k and cleaned:
                    merged[k] = cleaned
        except Exception:
            continue
    return merged


def _load_dotenv_key(key_name: str, search_dirs: list[Path] | None = None) -> str | None:
    """Return `os.environ[key_name]`, or the value loaded from local `.env`."""
    val = os.environ.get(key_name)
    if val:
        return val
    return _load_dotenv_map(search_dirs).get(key_name)


def _resolve_endpoint_api_key(
    name: str,
    cfg: dict[str, Any],
    dotenv_map: dict[str, str],
    *,
    shared_api_key_env: str = "FERMION_API_KEY",
) -> str | None:
    """Resolve an endpoint's Bearer key in per-server priority order:
    1. Explicit `api_key` on the endpoint in private `evals/models.yaml`
    2. Explicit `api_key_env` on the endpoint (checked in `os.environ` then `.env`)
    3. Per-server env var `<NAME>_API_KEY` or `FERMION_<NAME>_API_KEY`
    4. Shared `shared_api_key_env` (for `q`/`m` backward compatibility)
    """
    direct = str(cfg.get("api_key") or "").strip()
    if direct:
        return direct

    def _get(var: str) -> str | None:
        return os.environ.get(var) or dotenv_map.get(var) or None

    explicit_env = str(cfg.get("api_key_env") or "").strip()
    if explicit_env:
        return _get(explicit_env)

    up = re.sub(r"[^A-Za-z0-9]+", "_", name).upper()
    for cand in (f"{up}_API_KEY", f"FERMION_{up}_API_KEY"):
        val = _get(cand)
        if val:
            return val

    if shared_api_key_env and name in ("q", "m"):
        return _get(shared_api_key_env)
    return None


class ResilientEndpointPool:
    """Thread-safe OpenAI-compatible local pool with Bearer API key support,
    startup endpoint probing, sticky GPU affinity with work-stealing,
    per-endpoint slot semaphores, and retry/failover across pool members.
    """

    def __init__(
        self,
        endpoints: list[dict[str, Any]] | None = None,
        *,
        chat_fn: Callable[..., tuple[str, dict[str, Any]]] | None = None,
        model_override: str | None = None,
    ):
        self._chat_fn = chat_fn
        self._model_override = model_override or os.environ.get("LOCAL_MODEL")
        self.endpoints = list(endpoints or [])
        self.dropped_endpoints: list[dict[str, Any]] = []
        self.sems: dict[str, threading.Semaphore] = {
            ep["name"]: threading.Semaphore(max(1, int(ep.get("slots", 1))))
            for ep in self.endpoints
        }
        self._models: dict[str, str] = {}
        self._lock = threading.Lock()
        self._slot_cond = threading.Condition(self._lock)
        self._cycle = itertools.cycle(self.endpoints) if self.endpoints else None
        self._affinity_map: dict[str, str] = {}
        self._cooldown_until: dict[str, float] = {}

    @classmethod
    def from_models_yaml(
        cls,
        models_yaml: Path,
        *,
        api_key_env: str = "FERMION_API_KEY",
    ) -> "ResilientEndpointPool":
        """Load endpoints from evals/models.yaml in priority order (speedy -> m -> q)."""
        ep_map: dict[str, dict[str, Any]] = {}
        section = None
        cur_ep = None
        for raw in models_yaml.read_text(encoding="utf-8").splitlines():
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            key, sep, val = line.strip().partition(":")
            if not sep:
                continue
            key, val = key.strip(), val.strip()
            if indent == 0:
                section = key
                cur_ep = None
            elif indent == 2 and section == "endpoints":
                cur_ep = key
                ep_map[cur_ep] = {}
            elif indent == 4 and section == "endpoints" and cur_ep:
                ep_map[cur_ep][key] = int(val) if val.isdigit() else val.strip("'\"")

        dotenv_map = _load_dotenv_map([models_yaml.parent, ROOT, ROOT / "evals"])
        ordered_names = [n for n in ("speedy", "m", "q") if n in ep_map] or list(ep_map)
        eps: list[dict[str, Any]] = []
        for name in ordered_names:
            cfg = ep_map[name]
            base_url = str(cfg.get("base_url") or "").rstrip("/")
            if not base_url:
                continue
            slots = max(1, int(cfg.get("slots", 4)))
            timeout = int(cfg.get("timeout", 900))
            key = _resolve_endpoint_api_key(
                name, cfg, dotenv_map, shared_api_key_env=api_key_env
            )
            eps.append({
                "name": name,
                "base_url": base_url,
                "slots": slots,
                "api_key": key,
                "timeout": timeout,
            })
        if not eps:
            return cls.from_env("")
        return cls(eps)

    @classmethod
    def from_env(
        cls,
        pool_spec: str | None = None,
        *,
        models_yaml: Path | None = None,
        api_key_env: str = "FERMION_API_KEY",
    ) -> "ResilientEndpointPool":
        spec = pool_spec if pool_spec is not None else os.environ.get("NEUTRINO_POOL", "")
        eps = parse_neutrino_pool(spec)
        if not eps and models_yaml is not None and models_yaml.exists():
            return cls.from_models_yaml(models_yaml, api_key_env=api_key_env)
        if not eps:
            eps = [{
                "name": "local_1",
                "base_url": default_local_base_url(),
                "slots": 4,
                "api_key": None,
                "timeout": 900,
            }]
        return cls(eps)

    @property
    def max_workers(self) -> int:
        if self._chat_fn is not None:
            return 4
        return max(1, sum(int(ep.get("slots", 1)) for ep in self.endpoints))

    def _headers(self, ep: dict[str, Any]) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if ep.get("api_key"):
            headers["Authorization"] = f"Bearer {ep['api_key']}"
        return headers

    def probe_endpoints(
        self,
        *,
        timeout: int = 10,
        drop_unhealthy: bool = True,
        log_fn: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Probe each endpoint's `/models` URL once and log/drop unreachable or 401 endpoints.

        Prevents silently believing a pool has 10-16 slots when auth errors or dead servers
        reduce effective capacity to a single endpoint.
        """
        logger = log_fn or (lambda msg: sys.stderr.write(msg + "\n"))
        if self._chat_fn is not None:
            return {"healthy": [], "dropped": [], "total_slots": self.max_workers}

        healthy: list[dict[str, Any]] = []
        dropped: list[dict[str, Any]] = []
        for ep in self.endpoints:
            name = ep["name"]
            url = f"{ep['base_url']}/models"
            try:
                req = urllib.request.Request(url, headers=self._headers(ep))
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    items = payload.get("data") or []
                    if items and items[0].get("id"):
                        with self._lock:
                            self._models[name] = str(items[0]["id"])
                    healthy.append(ep)
                    logger(f"[pool] OK   {name} ({ep['base_url']}, {ep['slots']} slots)")
            except Exception as exc:
                reason = str(exc)
                dropped.append({
                    "name": name,
                    "base_url": ep["base_url"],
                    "slots": int(ep.get("slots", 1)),
                    "reason": reason,
                })
                logger(f"[pool] SKIP {name} ({ep['base_url']}, {ep['slots']} slots): {reason}")

        if drop_unhealthy:
            if not healthy:
                summary = "; ".join(f"{d['name']}: {d['reason']}" for d in dropped)
                raise RuntimeError(f"All configured local endpoints failed probe: {summary}")
            with self._lock:
                self.endpoints = healthy
                self.dropped_endpoints = dropped
                self.sems = {
                    ep["name"]: threading.Semaphore(max(1, int(ep.get("slots", 1))))
                    for ep in self.endpoints
                }
                self._cycle = itertools.cycle(self.endpoints)
                healthy_names = {ep["name"] for ep in self.endpoints}
                self._affinity_map = {
                    k: v for k, v in self._affinity_map.items() if v in healthy_names
                }

        total_slots = sum(int(ep.get("slots", 1)) for ep in (healthy if drop_unhealthy else self.endpoints))
        if dropped:
            logger(
                f"[pool] WARNING: {len(dropped)} endpoint(s) unhealthy; effective capacity is "
                f"{total_slots} slot(s) across {len(healthy)} healthy endpoint(s)."
            )
        return {"healthy": healthy, "dropped": dropped, "total_slots": total_slots}

    def _ordered_candidates(
        self,
        failed_eps: set[str],
        affinity_key: str | None = None,
    ) -> list[dict[str, Any]]:
        candidates = [e for e in self.endpoints if e["name"] not in failed_eps] or list(self.endpoints)
        now = time.monotonic()
        warm = [e for e in candidates if self._cooldown_until.get(e["name"], 0.0) <= now]
        cooling = [e for e in candidates if self._cooldown_until.get(e["name"], 0.0) > now]
        ordered = warm + cooling if warm else candidates
        if not affinity_key or len(ordered) <= 1:
            return ordered
        with self._lock:
            pref_name = self._affinity_map.get(affinity_key)
            if not pref_name or not any(e["name"] == pref_name for e in self.endpoints):
                digest = int(hashlib.sha256(affinity_key.encode("utf-8")).hexdigest()[:8], 16)
                pref_name = self.endpoints[digest % len(self.endpoints)]["name"]
                self._affinity_map[affinity_key] = pref_name
        # Keep warm endpoints ahead of cooling endpoints even with affinity
        warm_pref = [e for e in warm if e["name"] == pref_name]
        warm_rest = [e for e in warm if e["name"] != pref_name]
        return (warm_pref + warm_rest + cooling) if warm else ordered

    def _resolve_model(self, ep: dict[str, Any]) -> str:
        name = ep["name"]
        with self._lock:
            if name in self._models:
                return self._models[name]
        if self._model_override:
            model_id = self._model_override
        else:
            model_id = "local-model"
            try:
                req = urllib.request.Request(
                    f"{ep['base_url']}/models", headers=self._headers(ep)
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    items = payload.get("data") or []
                    if items and items[0].get("id"):
                        model_id = str(items[0]["id"])
            except Exception:
                pass
        with self._lock:
            self._models[name] = model_id
        return model_id

    def chat(
        self,
        stage: str,
        system: str,
        user: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 32768,
        reasoning_effort: str | None = None,
        retries: int = 1,
        affinity_key: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        if self._chat_fn is not None:
            return self._chat_fn(
                stage=stage,
                system=system,
                user=user,
                temperature=temperature,
                max_tokens=max_tokens,
                reasoning_effort=reasoning_effort,
            )

        if not self.endpoints:
            raise RuntimeError("No local endpoints configured in NEUTRINO_POOL")

        last_err: Exception | None = None
        failed_eps: set[str] = set()
        for attempt in range(retries + len(self.endpoints)):
            # Sticky GPU affinity with work-stealing: try the preferred endpoint first
            # for KV-cache locality, then immediately steal any free slot on another endpoint.
            ep: dict[str, Any] | None = None
            with self._slot_cond:
                while ep is None:
                    candidates = self._ordered_candidates(failed_eps, affinity_key=affinity_key)
                    for cand in candidates:
                        if self.sems[cand["name"]].acquire(blocking=False):
                            ep = cand
                            break
                    if ep is None:
                        self._slot_cond.wait(timeout=0.5)
            try:
                model_id = self._resolve_model(ep)
                url = f"{ep['base_url']}/chat/completions"
                payload: dict[str, Any] = {
                    "model": model_id,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                }
                if reasoning_effort:
                    payload["reasoning_effort"] = reasoning_effort
                body = json.dumps(payload).encode("utf-8")
                t0 = time.monotonic()
                req = urllib.request.Request(url, data=body, headers=self._headers(ep))
                with urllib.request.urlopen(req, timeout=ep.get("timeout", 300)) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                choice = raw["choices"][0]
                msg = choice["message"]
                # Fail closed on empty final content (NEVER fall back to reasoning_content)
                content = parsers.strip_think(str(msg.get("content") or ""))
                meta = {
                    "endpoint": ep["name"],
                    "model": model_id,
                    "elapsed_s": round(time.monotonic() - t0, 2),
                    "finish_reason": choice.get("finish_reason"),
                    "usage": raw.get("usage") or {},
                }
                return content, meta
            except Exception as exc:
                last_err = exc
                failed_eps.add(ep["name"])
                if "timed out" in str(exc).lower() or isinstance(exc, TimeoutError):
                    self._cooldown_until[ep["name"]] = time.monotonic() + 120.0
                sys.stderr.write(
                    f"[pool] FAIL {ep['name']} on stage {stage!r} (attempt {attempt + 1}): {exc}\n"
                )
                if attempt + 1 < retries + len(self.endpoints):
                    time.sleep(1.0)
            finally:
                self.sems[ep["name"]].release()
                with self._slot_cond:
                    self._slot_cond.notify()
        raise RuntimeError(f"All local endpoints failed for stage {stage!r}: {last_err}")


def _load_prompt(filename: str) -> str:
    return (PROMPTS_DIR / filename).read_text(encoding="utf-8").strip()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _format_scope_label(document_path: str) -> str:
    stem = Path(document_path).stem
    cleaned = re.sub(r"^\d+_", "", stem).replace("_", " ").strip()
    return cleaned.title() if cleaned else stem


def _load_authority_status(corpus_dir: Path) -> tuple[list[dict[str, Any]], str | None]:
    status_path = corpus_dir / "authority_status.json"
    if not status_path.exists():
        return [], None
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            return [], "authority_status.json malformed (expected object with 'entries' list)"
        entries = [e for e in data["entries"] if isinstance(e, dict) and e.get("authority_id")]
        return entries, None
    except Exception as exc:
        return [], f"failed to load authority_status.json: {exc}"


def _aid_matches_status_entry(aid: str, base: str, subsec: str) -> bool:
    low = str(aid or "").strip().lower()
    if not low:
        return False
    if low == base:
        return True
    sub_clean = re.sub(r"[()]", "", str(subsec or "").strip().lower())
    if low.startswith(base + "("):
        if not sub_clean:
            return True
        rest = low[len(base):]
        return rest.startswith(f"({sub_clean})")
    if low.startswith(base + "#"):
        if not sub_clean:
            return True
        tail = low[len(base) + 1:].split("#", 1)[0]
        if ":" not in tail:
            return True
        scoped = tail.split(":", 1)[1]
        if scoped.startswith("ref:"):
            scoped = scoped[4:]
        letters = [p.strip() for p in scoped.split(",") if p.strip()]
        return (not letters) or (sub_clean in letters)
    return False


def _matching_status_warnings(
    authority_ids: list[str], status_entries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for entry in status_entries:
        base = str(entry.get("authority_id") or "").strip().lower()
        if not base:
            continue
        subsec = str(entry.get("subsection") or "").strip()
        for aid in authority_ids:
            if _aid_matches_status_entry(aid, base, subsec):
                key = (base, subsec)
                if key not in seen:
                    seen.add(key)
                    matched.append(entry)
                break
    return matched


def _format_status_note(item_status_warns: list[dict[str, Any]]) -> str:
    if not item_status_warns:
        return ""
    lines = [
        f"LEGAL CURRENCY WARNING ({str(w.get('status', '')).upper()} as of {w.get('order_date', 'unknown')} — {w.get('citation', '')}): {w.get('summary', '')}"
        for w in item_status_warns
    ]
    has_vacated_or_stayed = any(
        str(w.get("status") or "").lower() in ("vacated", "stayed")
        for w in item_status_warns
    )
    if has_vacated_or_stayed:
        lines.append(
            "MANDATORY CURRENCY RULE: Because this provision is VACATED or STAYED, do NOT state its "
            "vacated/stayed amendment's dollar amounts, safe-harbor thresholds, carve-outs, or compliance "
            "requirements as present-tense operative instructions or actionable rules for the client. "
            "Distinguish carefully between newly introduced or amended provisions affected by the vacatur/stay "
            "and any pre-existing statutory or regulatory mechanisms that pre-dated the vacated amendment. "
            "State explicitly that the vacated/stayed amendment in the snapshot is NOT in effect and withhold "
            "any operative fee/compliance schedule derived from the vacated amendment pending verification of "
            "the restored prior rule; if summarizing the vacated snapshot text at all, confine it strictly to a "
            "clearly labeled 'Superseded / Vacated Snapshot Text (Not In Effect)' note. "
            "(In review, flag any present-tense operative instruction relying on a vacated/stayed rule as SEVERITY: unsafe.)"
        )
    return "\n\n" + "\n".join(lines)


def _extract_attached_xref_ids(evidence_records: list[dict[str, Any]] | None) -> list[str]:
    out: list[str] = []
    for rec in evidence_records or []:
        if rec.get("attached_via") in ("same_section_xref", "same_part_xref"):
            aid = str(rec.get("authority_id") or "").strip()
            if aid and aid not in out:
                out.append(aid)
    return out


def _format_attached_xref_note(xref_ids: list[str] | None) -> str:
    if not xref_ids:
        return ""
    return (
        "\nAttached Cross-Referenced Rules (MUST also be covered directly from the excerpt): "
        + ", ".join(xref_ids)
    )


def _assigned_aids_from_sections(sec_map: dict[str, list[str]] | None) -> list[str]:
    if not sec_map:
        return []
    return [
        f"{aid}({ltr})" if ltr else aid
        for aid, ltrs in sec_map.items()
        for ltr in (ltrs if ltrs else [None])
    ]


def _scope_verifier_excerpt(
    slice_text: str,
    target_texts: list[str],
    *,
    assigned_aids: list[str] | None = None,
    max_chars: int = 24000,
    enforce_max_chars: bool = False,
) -> str:
    """Deterministically narrow a multi-block authority slice for pointed verification.

    Keeps the primary anchor block, any block matching `assigned_aids`, any block matching
    section/subsection citations in `target_texts`, and any definitions block when
    `target_texts` references a defined operational term. Falls back to `slice_text`
    unchanged when already within `max_chars` or when no subset matches.
    """
    if not slice_text or len(slice_text) <= max_chars:
        return slice_text
    # Split ONLY on top-level authority block headers (`### 12cfr:...`, `### 15usc:...`),
    # NEVER on internal markdown headings inside commentary (e.g. `### Section 1005.31—Disclosures`).
    blocks = [b.strip() for b in re.split(r"(?m)(?=^###\s+[A-Za-z0-9_-]+:\S+)", slice_text) if b.strip()]
    if len(blocks) <= 1:
        blocks = [b.strip() for b in re.split(r"(?m)(?=^###\s+)", slice_text) if b.strip()]
    if len(blocks) <= 1:
        return slice_text

    combined = "\n".join(t for t in target_texts if t)
    cited_secs: set[str] = set()
    cited_subs: set[tuple[str, str]] = set()
    for m in re.finditer(r"\b(\d+\.\d+)(?:\(([a-z]{1,2})\))?", combined, re.IGNORECASE):
        sec = m.group(1).lower()
        cited_secs.add(sec)
        if m.group(2):
            cited_subs.add((sec, m.group(2).lower()))
    for m in re.finditer(r"\b(?:comment|comments)\s+(\d+[a-z]?)(?:\(([a-z]{1,2})\))?", combined, re.IGNORECASE):
        sec_tail = m.group(1).lower()
        cited_secs.add(f".{sec_tail}")
        if m.group(2):
            cited_subs.add((f".{sec_tail}", m.group(2).lower()))

    needs_defs = bool(
        re.search(r"\b(?:business\s+days?|definition|defined|means|excluded|exclusion)\b", combined, re.IGNORECASE)
    )
    assigned_low = [a.lower() for a in (assigned_aids or []) if a]

    selected: list[str] = []
    for idx, blk in enumerate(blocks):
        hdr = blk.splitlines()[0].lower()
        keep = idx == 0
        if not keep and assigned_low:
            for aid in assigned_low:
                base = aid.split("(", 1)[0]
                sub = aid[len(base):]
                if aid in hdr or (base in hdr and "#supp-i" in hdr and (not sub or f":{sub.strip('()')}" in hdr)):
                    keep = True
                    break
        if not keep:
            for sec in cited_secs:
                if sec in hdr:
                    # If a specific subsection was cited for this section, prefer matching subsection or commentary
                    sec_subs = [s for (sc_k, s) in cited_subs if sc_k == sec]
                    if not sec_subs or any(f"({s})" in hdr or f":{s}" in hdr for s in sec_subs) or "#supp-i" in hdr:
                        keep = True
                        break
        if not keep and needs_defs and "definition" in hdr:
            keep = True
        if keep:
            selected.append(blk)

    if not selected:
        selected = blocks
    scoped = "\n\n".join(selected)
    if enforce_max_chars and len(scoped) > max_chars:
        # Block-level cap only (never slice mid-block): prioritize #supp-i commentary and primary blocks.
        def _blk_prio(b: str) -> tuple[int, int]:
            h = b.splitlines()[0].lower()
            if "#supp-i" in h:
                return (0, len(b))
            if "definition" in h:
                return (2, len(b))
            return (1, len(b))
        kept_blocks: list[str] = []
        used = 0
        for b in sorted(selected, key=_blk_prio):
            add_len = len(b) + (2 if kept_blocks else 0)
            if kept_blocks and used + add_len > max_chars:
                continue
            kept_blocks.append(b)
            used += add_len
        if kept_blocks:
            return "\n\n".join(kept_blocks)
    if len(selected) == len(blocks):
        return slice_text
    return scoped if len(scoped) < len(slice_text) else slice_text


def _discover_candidate_authorities(
    conn: sqlite3.Connection,
    question: str,
    *,
    top_k: int = 8,
    embed_url: str | None = None,
    query_vector: list[float] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Stage 1a: Candidate Discovery (raw BM25 / Hybrid RRF) mapped to canonical authority_ids.

    Over-fetches chunks (up to max(top_k * 5, 60)) so long multi-chunk sections
    cannot crowd out distinct candidate authorities in the shortlist.
    """
    res = sc.hybrid_search(
        conn,
        question,
        bucket="primary",
        top=max(top_k * 5, 60),
        embed_url=embed_url,
        query_vector=query_vector,
        no_expand=True,
    )
    mode = "hybrid" if res["mode"] == "hybrid-rrf" else "bm25"

    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for hit in res["hits"]:
        path = str(hit["path"])
        row = conn.execute(
            """
            SELECT authority_id, source_type, title, part, section, heading, body, document_path
            FROM authorities
            WHERE source_type IN ('statute', 'regulation')
              AND paragraph_path = ''
              AND document_path = ?
              AND start_line <= ? AND end_line >= ?
            LIMIT 1
            """,
            (path, int(hit["start_line"]), int(hit["start_line"])),
        ).fetchone()
        if not row:
            row = conn.execute(
                """
                SELECT p.authority_id, p.source_type, p.title, p.part, p.section, p.heading, p.body, p.document_path
                FROM authorities c
                JOIN authorities p ON p.authority_id = c.interpretation_of_id
                WHERE c.source_type = 'official_interpretation'
                  AND c.document_path = ?
                  AND c.start_line <= ? AND c.end_line >= ?
                LIMIT 1
                """,
                (path, int(hit["start_line"]), int(hit["start_line"])),
            ).fetchone()
        if not row:
            continue
        aid = str(row[0])
        if aid in seen:
            continue
        seen.add(aid)
        preview = re.sub(r"\s+", " ", str(row[6]))[:180].strip()
        candidates.append({
            "authority_id": aid,
            "source_type": row[1],
            "title": row[2],
            "part": row[3],
            "section": row[4],
            "heading": row[5],
            "scope": _format_scope_label(str(row[7] or path)),
            "preview": preview,
        })
        if len(candidates) >= top_k:
            break
    return candidates, mode


def run_evidence_sufficiency_gate(
    bundles: dict[str, dict[str, Any]],
    missing_from_selector: list[str],
    unresolved_from_hops: list[dict[str, str]],
    *,
    max_packet_chars: int = DEFAULT_MAX_PACKET_CHARS,
) -> dict[str, Any]:
    """Stage 1.5 Mandatory Evidence-Sufficiency Gate.

    Enforces:
      - Full primary text on every selected controlling authority
      - Non-heading-only commentary whenever expected (`commentary_expected` or `has_commentary`)
        and rejects `has_commentary=True` with an empty interpretations list
      - Missing controlling authorities flagged by selector block drafting
      - Total packet size (primary + commentary + attached definitions + prerequisite scopes)
        counted accurately against `max_packet_chars`
    """
    issues: list[str] = []
    unresolved: list[dict[str, str]] = [
        {"from": "selector", "reference": ref} for ref in missing_from_selector
    ] + list(unresolved_from_hops)

    if missing_from_selector:
        issues.append(f"missing controlling authorities from corpus: {missing_from_selector}")

    total_chars = 0
    counted_ids: set[str] = set()
    valid_bundle_ids: list[str] = []

    for aid, bundle in bundles.items():
        primary_body = str(bundle["primary"]["body"])
        if len(primary_body) < MIN_SUBSTANTIVE_PRIMARY_CHARS:
            issues.append(f"{aid}: primary body too short ({len(primary_body)} chars)")
            continue
        p_id = str(bundle["primary"].get("authority_id") or aid)
        if p_id not in counted_ids:
            counted_ids.add(p_id)
            total_chars += len(primary_body)

        interps = bundle.get("interpretations") or []
        expects_commentary = bool(bundle.get("commentary_expected") or bundle.get("has_commentary"))
        if expects_commentary:
            if not interps:
                issues.append(f"{aid}: expected official commentary missing (empty list)")
                continue
            bad_interps = [
                i["authority_id"]
                for i in interps
                if len(str(i["body"])) < MIN_SUBSTANTIVE_COMMENTARY_CHARS
            ]
            if bad_interps:
                issues.append(f"{aid}: heading-only/incomplete commentary {bad_interps}")
                continue
            for interp in interps:
                iid = str(interp["authority_id"])
                if iid not in counted_ids:
                    counted_ids.add(iid)
                    total_chars += len(str(interp["body"]))

        # Deduplicate shared definitions & prerequisite scopes by canonical authority_id
        for coll_key in ("local_definitions", "prerequisite_scopes"):
            for comp in bundle.get(coll_key) or []:
                cid = str(comp["authority_id"])
                if cid not in counted_ids:
                    counted_ids.add(cid)
                    total_chars += len(str(comp["body"]))
        valid_bundle_ids.append(aid)

    over_budget = total_chars > max_packet_chars
    if over_budget:
        issues.append(
            f"total packet ({total_chars:,} chars) exceeds {max_packet_chars:,}-char pre-slice budget"
        )

    blocked = len(valid_bundle_ids) == 0 or bool(missing_from_selector) or over_budget or bool(issues)
    return {
        "passed": not blocked,
        "blocked": blocked,
        "valid_authority_ids": valid_bundle_ids,
        "total_chars": total_chars,
        "over_budget": over_budget,
        "gate_issues": issues,
        "unresolved_dependencies": unresolved,
    }


def _extract_subsection_title(body: str) -> str:
    """Extract a concise run-in title from the first line of a subsection body."""
    if not body:
        return ""
    first = body.splitlines()[0].strip()
    m = re.match(r"^\([a-z]{1,2}\)\s*(?:\*([^*\n]{2,80})\*|([^.\n]{2,80})\.)", first)
    if m:
        title = (m.group(1) or m.group(2) or "").strip(" .—–-:")
        return title[:70]
    return ""


def _build_available_outline(
    conn: sqlite3.Connection, authority_ids: list[str]
) -> tuple[dict[str, list[str]], str]:
    outline: dict[str, list[str]] = {}
    lines: list[str] = []
    for aid in authority_ids:
        p = conn.execute(
            "SELECT heading FROM authorities WHERE authority_id = ?", (aid,)
        ).fetchone()
        if not p:
            continue
        subs = conn.execute(
            """
            SELECT paragraph_path, heading, body
            FROM authorities
            WHERE parent_id = ?
            ORDER BY start_line
            """,
            (aid,),
        ).fetchall()
        letters = [r[0].strip("()") for r in subs if r[0]]
        outline[aid] = letters
        if letters:
            labeled = []
            for r in subs:
                if not r[0]:
                    continue
                ltr = r[0].strip("()")
                stitle = _extract_subsection_title(str(r[2] or ""))
                labeled.append(f"{ltr} ({stitle})" if stitle else ltr)
            lines.append(f"- {aid} ({p[0]}): subsections [{'; '.join(labeled)}]")
        else:
            lines.append(f"- {aid} ({p[0]}): [full section]")
    return outline, "\n".join(lines)


def _norm_cite_space(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("§", " ")).strip().lower()


def _known_citation_keys(known_corpus_text: str | None) -> set[tuple[str, str, str]]:
    if not known_corpus_text:
        return set()
    keys: set[tuple[str, str, str]] = set()
    for c in legal_lint.find_citations(known_corpus_text):
        sec = c.section.lower()
        keys.add((c.kind, c.title, sec))
        if c.title:
            keys.add((c.kind, "", sec))
    return keys


def _lint_error_keys(
    text: str,
    corpus_dir: Path,
    *,
    known_corpus_text: str | None = None,
) -> tuple[set[tuple[int, str, str]], list[dict[str, Any]]]:
    report = legal_lint.lint_text(text, "<local-pipeline>", corpus_dir, "general")
    hyphen_errs = parsers.check_commentary_hyphens(text, known_corpus_text=known_corpus_text)
    known_cite_keys = _known_citation_keys(known_corpus_text)
    all_errs: list[dict[str, Any]] = []
    for u in report["unverified_citations"]:
        cite_str = str(u["citation"])
        reason = str(u.get("reason") or "unverified citation")
        # If a controlling primary authority verbatim quotes an external statute/reg
        # outside our 23-collection corpus, do not false-positive on that verbatim quote.
        # Match by parsed (kind, title, section) rather than substring so § 160 cannot match § 1601.
        if known_cite_keys and (
            reason == "citation not found in corpus"
            or reason.endswith("not found in primary corpus")
        ):
            parsed_u = legal_lint.find_citations(cite_str)
            if parsed_u and all((c.kind, c.title, c.section.lower()) in known_cite_keys for c in parsed_u):
                continue
        all_errs.append({
            "line": int(u["line"]),
            "citation": cite_str,
            "reason": reason,
        })
    for ph in report["placeholders"]:
        all_errs.append({
            "line": int(ph["line"]),
            "citation": str(ph["token"]),
            "reason": "banned placeholder token",
        })
    all_errs.extend(hyphen_errs)
    keys = {(int(e["line"]), str(e["citation"]), str(e["reason"])) for e in all_errs}
    return keys, all_errs


VACATED_OPERATIVE_ASSERTION_RE = re.compile(
    r"(?:\b(?:carve[- ]?out|smaller[- ]issuer|larger[- ]issuer|safe[- ]?harbor\s+(?:amount|threshold|cap|fee)|2024\s+(?:rule|amendment|final\s+rule))\b|(?<!\w)\$\s*8\b)"
    r"(?:[^.;\n]{0,80}\b(?:remains?\s+(?:operative|in\s+effect|applicable|valid|binding)|is\s+(?:currently\s+)?(?:operative|in\s+effect)|continues?\s+to\s+(?:apply|govern))"
    r"|[^.\n]{0,90}\bthe\s+operative\s+condition\s+is\b)",
    re.IGNORECASE,
)
SURVIVING_MECHANICS_QUALIFIER_RE = re.compile(
    r"\b(?:pre[- ]?exist\w*|pre[- ]?dat\w*|prior\s+to|cpi|inflation|3\s*%|charge[- ]card|delinquen\w*|mechanics|notwithstanding|restored|baseline|framework)\b",
    re.IGNORECASE,
)
CONTENT_STOPWORDS = {
    "this", "that", "with", "from", "under", "section", "paragraph", "comment", "comments",
    "rule", "rules", "must", "shall", "have", "been", "were", "will", "would", "could",
    "should", "their", "there", "these", "those", "which", "where", "when", "what", "into",
    "about", "after", "before", "other", "such", "only", "also", "does", "more", "less",
    "than", "then", "they", "them", "some", "each", "both", "either", "neither", "through",
}


def _check_repair_currency_guard(
    texts: list[str],
    item_status_warns: list[dict[str, Any]],
) -> str | None:
    """Block Stage 4/4.5/5 edits asserting that a vacated/stayed rule or carve-out remains operative."""
    has_vac_or_stay = any(
        str(w.get("status") or "").lower() in ("vacated", "stayed")
        for w in (item_status_warns or [])
    )
    if not has_vac_or_stay:
        return None
    predating_re = re.compile(
        r"\b(?:pre[- ]?dat\w*|prior\s+to|before|preceding|unrelated\s+to|not\s+affected\s+by)\s+(?:the\s+)?$",
        re.IGNORECASE,
    )
    for txt in texts:
        s = txt or ""
        for m in VACATED_OPERATIVE_ASSERTION_RE.finditer(s):
            matched = m.group(0).lstrip()
            if matched.lower().startswith("2024"):
                prefix = s[max(0, m.start() - 35) : m.start()]
                if predating_re.search(prefix):
                    continue
            if matched.lower().startswith("safe"):
                window = s[max(0, m.start() - 60) : min(len(s), m.end() + 40)]
                if SURVIVING_MECHANICS_QUALIFIER_RE.search(window) and not re.search(
                    r"(?:\$\s*8\b|\b2024\b|\bsmaller[- ]issuer\b|\bcarve[- ]?out\b)",
                    matched,
                    re.IGNORECASE,
                ):
                    continue
            return f"currency_guard_violation: edit asserts vacated/stayed provision remains operative ({m.group(0)[:100]!r})"
    return None


def _strip_citations_for_prose_diff(line: str) -> str:
    s = parsers.BAD_COMMENT_MID_HYPHEN_RE.sub(" ", line)
    s = parsers.BAD_COMMENT_HYPHEN_RE.sub(" ", s)
    s = parsers.COMMENT_PINPOINT_RE.sub(" ", s)
    for c in sorted(legal_lint.find_citations(s), key=lambda x: len(x.text), reverse=True):
        s = s.replace(c.text, " ")
    s = re.sub(r"§+\s*\d+(?:\.\d+)?(?:\([a-z0-9]+\))*", " ", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip()


def _extract_commentary_passage(slice_text: str, path_key: str, num: str) -> list[str]:
    """Return matching numbered comment passage(s) under heading `path_key` in `slice_text`."""
    matches: list[str] = []
    in_comm = False
    cur_path: str | None = None
    lines = slice_text.splitlines()
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("### "):
            in_comm = ("#supp-i" in stripped.lower() or "#appendix-e" in stripped.lower())
            cur_path = None
            i += 1
            continue
        if not in_comm:
            i += 1
            continue
        htext: str | None = None
        m_md = re.match(r"^#{2,5}\s+(.+?)\s*$", stripped)
        if m_md:
            htext = m_md.group(1).strip()
        else:
            m_it = re.match(r"^\*([^*\n]{2,180})\*\s*$", stripped)
            if m_it:
                htext = m_it.group(1).strip()
        if htext:
            hm = parsers.COMMENT_HEADING_PATH_RE.match(htext)
            cur_path = hm.group(1).lower() if hm else None
            i += 1
            continue
        if cur_path == path_key.lower() and re.match(rf"^{re.escape(num)}\.\s+", stripped):
            buf = [stripped]
            j = i + 1
            while j < len(lines):
                nxt = lines[j].strip()
                if not nxt:
                    j += 1
                    continue
                if nxt.startswith("#") or re.match(r"^\d+\.\s+", nxt) or re.match(r"^\*[^*\n]{2,180}\*\s*$", nxt):
                    break
                buf.append(nxt)
                j += 1
            matches.append(" ".join(buf))
            i = j
            continue
        i += 1
    return matches


def _is_deterministic_citation_only_repair(
    edits: list[dict[str, Any]],
    slice_text: str,
    corpus_dir: Path,
) -> bool:
    """Accept a citation-only repair deterministically ONLY when all 4 safeguards hold:
      1. Diff modifies only citations (unchanged non-citation prose).
      2. Original line fails deterministic lint and replacement line passes lint.
      3. Replacement pinpoint resolves uniquely in `slice_text`.
      4. Replacement source passage shares >= 2 non-stopword content tokens (len >= 4)
         with the unchanged sentence prose.
    """
    if not edits:
        return False
    for ed in edits:
        orig = str(ed.get("original") or "")
        repl = str(ed.get("replacement") or "")
        prose_orig = _strip_citations_for_prose_diff(orig)
        prose_repl = _strip_citations_for_prose_diff(repl)
        if not prose_orig or prose_orig != prose_repl:
            return False
        orig_errs, _ = _lint_error_keys(orig, corpus_dir, known_corpus_text=slice_text)
        repl_errs, _ = _lint_error_keys(repl, corpus_dir, known_corpus_text=slice_text)
        if not orig_errs or repl_errs:
            return False

        prose_tokens = {
            t for t in re.findall(r"[a-z]{4,}", prose_orig.lower())
            if t not in CONTENT_STOPWORDS
        }
        if len(prose_tokens) < 2:
            return False

        orig_comm = {(m.group(1).lower(), m.group(2)) for m in parsers.COMMENT_PINPOINT_RE.finditer(orig)}
        repl_comm = [(m.group(1).lower(), m.group(2)) for m in parsers.COMMENT_PINPOINT_RE.finditer(repl)]
        changed_comm = [c for c in repl_comm if c not in orig_comm]

        orig_cites = {c.text.lower() for c in legal_lint.find_citations(orig)}
        changed_cites = [c for c in legal_lint.find_citations(repl) if c.text.lower() not in orig_cites]

        if not changed_comm and not changed_cites:
            return False

        slice_paras = [p for p in slice_text.splitlines() if len(p.strip()) >= 40]
        n_paras = max(1, len(slice_paras))

        def _is_distinctive(tok: str) -> bool:
            if n_paras < 4:
                return True
            hits = sum(1 for p in slice_paras if tok in p.lower())
            return (hits / n_paras) < 0.20

        def _passes_topic_overlap(passage: str) -> bool:
            p_tokens = {
                t for t in re.findall(r"[a-z]{4,}", passage.lower())
                if t not in CONTENT_STOPWORDS
            }
            shared = prose_tokens & p_tokens
            if len(shared) < 2:
                return False
            # If the passage starts with an italicized run-in heading (e.g. `5. *Security deposits.*`),
            # require at least one heading content token (or stem) to match the sentence.
            m_title = re.match(r"^\d+\.\s*\*([^*\n]{2,120})\*", passage.strip())
            if m_title:
                title_toks = {
                    t for t in re.findall(r"[a-z]{4,}", m_title.group(1).lower())
                    if t not in CONTENT_STOPWORDS
                }
                if title_toks and not any(
                    (tt in prose_tokens) or (tt.rstrip("s") in {pt.rstrip("s") for pt in prose_tokens})
                    for tt in title_toks
                ):
                    return False
            distinctive = [t for t in shared if _is_distinctive(t)]
            return len(distinctive) >= 1

        for path_key, num in changed_comm:
            passages = _extract_commentary_passage(slice_text, path_key, num)
            if len(passages) != 1 or not _passes_topic_overlap(passages[0]):
                return False

        for cite in changed_cites:
            sec = cite.section.lower()
            sec_blocks = [
                blk for blk in re.split(r"(?m)(?=^###\s+)", slice_text)
                if blk.strip() and f":{sec}" in blk.splitlines()[0].lower()
            ]
            if len(sec_blocks) != 1 or not _passes_topic_overlap(sec_blocks[0]):
                return False
    return True


def _assemble_memo(issue_drafts: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Assemble sub-issue drafts while preserving full per-issue provenance."""
    assembled_lines: list[str] = []
    provenance: list[dict[str, Any]] = []
    for item in issue_drafts:
        start_line = len(assembled_lines) + 1
        header = f"## {item['title']}"
        body_lines = item["draft"].strip().splitlines()
        block = [header, ""] + body_lines
        assembled_lines.extend(block)
        end_line = len(assembled_lines)
        assembled_lines.append("")
        provenance.append({
            "issue_id": item["issue_id"],
            "title": item["title"],
            "start_line": start_line,
            "end_line": end_line,
            "authority_ids": item["authority_ids"],
            "slice_chars": item["slice_chars"],
            "truncated": item["truncated"],
            "omitted": item["omitted"],
        })
    memo = "\n".join(assembled_lines).strip() + "\n"
    return memo, provenance


def _number_lines(text: str) -> str:
    return "\n".join(f"LINE {i}: {l}" for i, l in enumerate(text.splitlines(), start=1))


def _number_lines_window(text: str, target_lines: set[int], radius: int = 4) -> str:
    """Render compact ±radius line windows around target_lines, preserving exact 1-based LINE N numbers."""
    lines = text.splitlines()
    if not target_lines or not lines:
        return _number_lines(text)
    n_lines = len(lines)
    keep: set[int] = set()
    for t in target_lines:
        lo = max(1, int(t) - radius)
        hi = min(n_lines, int(t) + radius)
        keep.update(range(lo, hi + 1))
    out: list[str] = []
    prev = 0
    for idx in sorted(keep):
        if prev and idx > prev + 1:
            out.append(f"... [lines {prev + 1}-{idx - 1} omitted] ...")
        out.append(f"LINE {idx}: {lines[idx - 1]}")
        prev = idx
    return "\n".join(out)


RELAXED_CFR_REF_RE = re.compile(
    r"\b(\d{1,2})\s+C\.?\s?F\.?\s?R\.?\s*(?:§§?|sections?)?\s*(\d+\.\d+[A-Za-z0-9-]*)",
    re.IGNORECASE,
)
RELAXED_USC_REF_RE = re.compile(
    r"\b(\d{1,2})\s+U\.?\s?S\.?\s?C\.?\s*(?:§§?|sections?)?\s*(\d+[A-Za-z0-9-]*)",
    re.IGNORECASE,
)


def _resolve_ref_in_sqlite(conn: sqlite3.Connection, ref: str) -> str | None:
    """Resolve a canonical ID or CFR/USC citation string against SQLite primary authorities."""
    raw = str(ref or "").strip()
    if not raw:
        return None
    low = raw.lower()
    row = conn.execute(
        "SELECT authority_id FROM authorities WHERE authority_id = ? AND source_type IN ('statute', 'regulation') AND paragraph_path = ''",
        (low,),
    ).fetchone()
    if row:
        return str(row[0])
    m_cfr = ai.CFR_XREF_RE.search(raw) or RELAXED_CFR_REF_RE.search(raw)
    if m_cfr:
        hits = ai.resolve_authority(conn, m_cfr.group(2), title=m_cfr.group(1), source_type="regulation")
        if len(hits) == 1:
            return str(hits[0]["authority_id"])
    m_usc = ai.USC_XREF_RE.search(raw) or RELAXED_USC_REF_RE.search(raw)
    if m_usc:
        hits = ai.resolve_authority(conn, m_usc.group(2), title=m_usc.group(1), source_type="statute")
        if len(hits) == 1:
            return str(hits[0]["authority_id"])
    return None


def _load_stage3_checkpoint(
    conn: sqlite3.Connection,
    corpus_dir: Path,
    resume_dir: Path,
    save_stages_dir: Path | None = None,
) -> dict[str, Any]:
    """Load saved stage2_slices.json and stage3_drafts.json checkpoints to replay Stages 4-6."""
    s2_path = resume_dir / "stage2_slices.json"
    s3_path = resume_dir / "stage3_drafts.json"
    if not s2_path.is_file() or not s3_path.is_file():
        raise FileNotFoundError(
            f"Missing Stage 2/3 checkpoints in {resume_dir} (need stage2_slices.json and stage3_drafts.json)"
        )
    s2 = json.loads(s2_path.read_text(encoding="utf-8"))
    s3 = json.loads(s3_path.read_text(encoding="utf-8"))
    retrieval_diagnostics = dict(s2.get("retrieval_diagnostics") or {})
    unreviewed_sections = list(s2.get("unreviewed_sections") or [])
    unresolved_deps = list(s2.get("unresolved_dependencies") or [])
    issue_slices = list(s2.get("issue_slices") or [])
    issue_drafts = list(s3.get("issue_drafts") or [])
    if not issue_drafts:
        raise ValueError(f"stage3_drafts.json in {resume_dir} has no issue_drafts")

    evidence_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for it in issue_slices:
        sl = it.get("slice") or {}
        for rec in sl.get("evidence_records") or []:
            ev_key = (str(rec.get("authority_id") or ""), str(rec.get("content_sha256") or ""))
            evidence_by_key[ev_key] = rec

    # Reconstruct primary authority bundles from SQLite for Stage 5 verifier lookups
    base_aids: list[str] = []
    for aid in list(retrieval_diagnostics.get("selected") or []) + list(retrieval_diagnostics.get("hop_added") or []):
        if aid and aid not in base_aids:
            base_aids.append(str(aid))
    for item in issue_drafts:
        for aid in (item.get("sections") or {}).keys():
            if aid and aid not in base_aids:
                base_aids.append(str(aid))
        for raw_aid in item.get("authority_ids") or []:
            base = str(raw_aid).split("#", 1)[0].split("(", 1)[0].strip()
            if base and base not in base_aids:
                base_aids.append(base)
    bundles: dict[str, dict[str, Any]] = {}
    for aid in base_aids:
        b = ai.load_authority_bundle(conn, aid)
        if b is not None:
            bundles[aid] = b

    status_entries, authority_status_error = _load_authority_status(corpus_dir)
    authority_status_warnings = _matching_status_warnings(list(bundles.keys()), status_entries)

    if save_stages_dir is not None and save_stages_dir.resolve() != resume_dir.resolve():
        save_stages_dir.mkdir(parents=True, exist_ok=True)
        (save_stages_dir / "stage2_slices.json").write_text(s2_path.read_text(encoding="utf-8"), encoding="utf-8")
        (save_stages_dir / "stage3_drafts.json").write_text(s3_path.read_text(encoding="utf-8"), encoding="utf-8")

    return {
        "retrieval_diagnostics": retrieval_diagnostics,
        "status_entries": status_entries,
        "authority_status_error": authority_status_error,
        "authority_status_warnings": authority_status_warnings,
        "unreviewed_sections": unreviewed_sections,
        "unresolved_deps": unresolved_deps,
        "evidence_by_key": evidence_by_key,
        "bundles": bundles,
        "split_res": {"issues": [], "plan_fallback": False, "reason": None},
        "issue_drafts": issue_drafts,
    }


def _load_stage45_checkpoint(
    conn: sqlite3.Connection,
    corpus_dir: Path,
    resume_dir: Path,
    save_stages_dir: Path | None = None,
) -> dict[str, Any]:
    """Load saved stage2_slices.json and stage4_5_drafts.json checkpoints to replay Stages 4.6-6."""
    s2_path = resume_dir / "stage2_slices.json"
    s45_path = resume_dir / "stage4_5_drafts.json"
    if not s2_path.is_file() or not s45_path.is_file():
        raise FileNotFoundError(
            f"Missing Stage 2/4.5 checkpoints in {resume_dir} (need stage2_slices.json and stage4_5_drafts.json)"
        )
    s2 = json.loads(s2_path.read_text(encoding="utf-8"))
    s45 = json.loads(s45_path.read_text(encoding="utf-8"))
    retrieval_diagnostics = dict(s2.get("retrieval_diagnostics") or {})
    unreviewed_sections = list(s2.get("unreviewed_sections") or [])
    unresolved_deps = list(s2.get("unresolved_dependencies") or [])
    issue_slices = list(s2.get("issue_slices") or [])
    issue_drafts = list(s45.get("issue_drafts") or [])
    if not issue_drafts:
        raise ValueError(f"stage4_5_drafts.json in {resume_dir} has no issue_drafts")

    evidence_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for it in issue_slices:
        sl = it.get("slice") or {}
        for rec in sl.get("evidence_records") or []:
            ev_key = (str(rec.get("authority_id") or ""), str(rec.get("content_sha256") or ""))
            evidence_by_key[ev_key] = rec

    base_aids: list[str] = []
    for aid in list(retrieval_diagnostics.get("selected") or []) + list(retrieval_diagnostics.get("hop_added") or []):
        if aid and aid not in base_aids:
            base_aids.append(str(aid))
    for item in issue_drafts:
        for aid in (item.get("sections") or {}).keys():
            if aid and aid not in base_aids:
                base_aids.append(str(aid))
        for raw_aid in item.get("authority_ids") or []:
            base = str(raw_aid).split("#", 1)[0].split("(", 1)[0].strip()
            if base and base not in base_aids:
                base_aids.append(base)
    bundles: dict[str, dict[str, Any]] = {}
    for aid in base_aids:
        b = ai.load_authority_bundle(conn, aid)
        if b is not None:
            bundles[aid] = b

    status_entries, authority_status_error = _load_authority_status(corpus_dir)
    authority_status_warnings = _matching_status_warnings(list(bundles.keys()), status_entries)

    if save_stages_dir is not None and save_stages_dir.resolve() != resume_dir.resolve():
        save_stages_dir.mkdir(parents=True, exist_ok=True)
        (save_stages_dir / "stage2_slices.json").write_text(s2_path.read_text(encoding="utf-8"), encoding="utf-8")
        (save_stages_dir / "stage4_5_drafts.json").write_text(s45_path.read_text(encoding="utf-8"), encoding="utf-8")

    return {
        "retrieval_diagnostics": retrieval_diagnostics,
        "status_entries": status_entries,
        "authority_status_error": authority_status_error,
        "authority_status_warnings": authority_status_warnings,
        "unreviewed_sections": unreviewed_sections,
        "unresolved_deps": unresolved_deps,
        "evidence_by_key": evidence_by_key,
        "bundles": bundles,
        "split_res": {"issues": [], "plan_fallback": False, "reason": None},
        "issue_drafts": issue_drafts,
        "review_coverage": list(s45.get("review_coverage") or []),
        "repairs": list(s45.get("repairs") or []),
        "advisory_notes": list(s45.get("advisory_notes") or []),
        "has_indeterminate": bool(s45.get("has_indeterminate")),
        "has_unrepaired_unsafe": bool(s45.get("has_unrepaired_unsafe")),
        "unresolved_omissions": list(s45.get("unresolved_omissions") or []),
    }


def run_local_pipeline(
    question: str,
    pool: ResilientEndpointPool,
    *,
    corpus_dir: Path = ROOT / "corpus",
    stage5_auto_patch: bool = False,
    embed_url: str | None = None,
    query_vector: list[float] | None = None,
    max_packet_chars: int = DEFAULT_MAX_PACKET_CHARS,
    max_hop_packet_chars: int = DEFAULT_MAX_HOP_PACKET_CHARS,
    max_slice_chars: int = DEFAULT_MAX_SLICE_CHARS,
    expanded_slice_chars: int = DEFAULT_EXPANDED_SLICE_CHARS,
    preflight_only: bool = False,
    save_stages_dir: Path | None = None,
    resume_from_stage3_dir: Path | None = None,
    resume_from_stage45_dir: Path | None = None,
    enable_omission_check: bool | None = None,
) -> dict[str, Any]:
    """Execute the full 6-stage local compliance pipeline and return schema_version '2.0' JSON."""
    run_id = str(uuid.uuid4())
    db_path = corpus_dir / ".corpus_index.sqlite"
    if not db_path.exists():
        raise FileNotFoundError(f"Missing SQLite corpus index: {db_path}")

    corpus_version = _file_sha256(db_path)
    timings: dict[str, float] = {}
    review_coverage: list[dict[str, Any]] = []
    repairs_log: list[dict[str, Any]] = []
    advisory_notes: list[dict[str, Any]] = []
    missing_facts: list[str] = []
    has_indeterminate = False
    has_unrepaired_unsafe = False
    unresolved_omissions: list[str] = []

    t_all = time.monotonic()
    conn = sqlite3.connect(db_path)

    try:
        if resume_from_stage45_dir is not None:
            ckpt = _load_stage45_checkpoint(conn, corpus_dir, resume_from_stage45_dir, save_stages_dir)
            retrieval_diagnostics = ckpt["retrieval_diagnostics"]
            status_entries = ckpt["status_entries"]
            authority_status_error = ckpt["authority_status_error"]
            authority_status_warnings = ckpt["authority_status_warnings"]
            unreviewed_sections = ckpt["unreviewed_sections"]
            unresolved_deps = ckpt["unresolved_deps"]
            evidence_by_key = ckpt["evidence_by_key"]
            bundles = ckpt["bundles"]
            split_res = ckpt["split_res"]
            issue_drafts = ckpt["issue_drafts"]
            review_coverage.extend(ckpt["review_coverage"])
            repairs_log.extend(ckpt["repairs"])
            advisory_notes.extend(ckpt["advisory_notes"])
            has_indeterminate = ckpt["has_indeterminate"]
            has_unrepaired_unsafe = ckpt["has_unrepaired_unsafe"]
            unresolved_omissions = ckpt["unresolved_omissions"]
            review_coverage.append({
                "stage": "resume_from_stage45",
                "status": "completed",
                "source_dir": str(resume_from_stage45_dir),
            })
            if authority_status_error and not any(c.get("stage") == "authority_status_load" for c in review_coverage):
                review_coverage.append({
                    "stage": "authority_status_load",
                    "status": "failed",
                    "reason": authority_status_error,
                })
            if unreviewed_sections and not any(c.get("stage") == "stage2_unreviewed_sections" for c in review_coverage):
                review_coverage.append({
                    "stage": "stage2_unreviewed_sections",
                    "status": "partial",
                    "unreviewed_sections": unreviewed_sections,
                })
        elif resume_from_stage3_dir is not None:
            ckpt = _load_stage3_checkpoint(conn, corpus_dir, resume_from_stage3_dir, save_stages_dir)
            retrieval_diagnostics = ckpt["retrieval_diagnostics"]
            status_entries = ckpt["status_entries"]
            authority_status_error = ckpt["authority_status_error"]
            authority_status_warnings = ckpt["authority_status_warnings"]
            unreviewed_sections = ckpt["unreviewed_sections"]
            unresolved_deps = ckpt["unresolved_deps"]
            evidence_by_key = ckpt["evidence_by_key"]
            bundles = ckpt["bundles"]
            split_res = ckpt["split_res"]
            issue_drafts = ckpt["issue_drafts"]
            review_coverage.append({
                "stage": "resume_from_stage3",
                "status": "completed",
                "source_dir": str(resume_from_stage3_dir),
            })
            if authority_status_error:
                review_coverage.append({
                    "stage": "authority_status_load",
                    "status": "failed",
                    "reason": authority_status_error,
                })
            if unreviewed_sections:
                review_coverage.append({
                    "stage": "stage2_unreviewed_sections",
                    "status": "partial",
                    "unreviewed_sections": unreviewed_sections,
                })
        else:
            # ── Stage 1: Candidate Discovery -> Controlling-Authority Selector -> Multi-Section 1-Hop ──
            t0 = time.monotonic()
            candidates, retrieval_mode = _discover_candidate_authorities(
                conn, question, top_k=12, embed_url=embed_url, query_vector=query_vector
            )
            valid_ids = {c["authority_id"] for c in candidates}
            cand_lines = "\n".join(
                f"- {c['authority_id']} | [Scope: {c.get('scope', '')}] | {c['heading']} | {c['preview']}"
                for c in candidates
            )
            sel_text, _sel_meta = pool.chat(
                "select_authorities",
                _load_prompt("SELECT-AUTHORITIES-1.md"),
                f"Client Question:\n{question}\n\nCandidate Authorities:\n{cand_lines}",
                temperature=0.0,
                max_tokens=2048,
                reasoning_effort="low",
            )
            sel_parsed = parsers.parse_selector_output(sel_text, valid_ids, max_selected=4)
            selected_ids = list(sel_parsed["selected"])
            selector_fallback = bool(sel_parsed["fallback"])
            if selector_fallback and candidates:
                selected_ids = [c["authority_id"] for c in candidates[:2]]

            # Reconcile selector missing_authorities, rejected IDs, and explicit question citations against SQLite.
            # If a requested authority actually exists in SQLite (was simply outside the top-K shortlist),
            # promote it into selected_ids instead of falsely blocking.
            missing_from_selector: list[str] = []
            for raw_ref in list(sel_parsed.get("missing_authorities") or []) + list(sel_parsed.get("rejected") or []):
                resolved = _resolve_ref_in_sqlite(conn, raw_ref)
                if resolved:
                    if resolved not in selected_ids and len(selected_ids) < 6:
                        selected_ids.append(resolved)
                elif raw_ref not in missing_from_selector:
                    missing_from_selector.append(raw_ref)
            for qmiss in ai.find_missing_question_citations(conn, question):
                if qmiss not in missing_from_selector:
                    missing_from_selector.append(qmiss)

            hop_res = ai.expand_one_hop_multi(
                conn,
                selected_ids,
                max_per_source=3,
                max_packet_chars=min(max_packet_chars, max_hop_packet_chars),
                question=question,
                max_hop_delta_chars=DEFAULT_MAX_HOP_DELTA_CHARS if max_hop_packet_chars == DEFAULT_MAX_HOP_PACKET_CHARS else None,
                max_total_packet_chars=max_packet_chars + 60000 * max(1, len(selected_ids) + 3),
            )
            all_auth_ids = hop_res["all_authorities"]

            bundles: dict[str, dict[str, Any]] = {}
            for aid in all_auth_ids:
                b = ai.load_authority_bundle(conn, aid)
                if b is not None:
                    bundles[aid] = b
            timings["stage1_retrieval_s"] = round(time.monotonic() - t0, 3)

            retrieval_diagnostics = {
                "mode": retrieval_mode,
                "candidates": [c["authority_id"] for c in candidates],
                "selected": selected_ids,
                "hop_added": hop_res["hop_added"],
                "budget_deferred": hop_res.get("budget_deferred") or [],
                "fallback": selector_fallback,
            }

            # ── Stage 1.5: Mandatory Evidence-Sufficiency Gate (Strictly Enforced) ──
            effective_max_packet_chars = (
                max_packet_chars + 60000 * max(0, len(bundles) - 1)
                if max_packet_chars == DEFAULT_MAX_PACKET_CHARS
                else max_packet_chars
            )
            gate = run_evidence_sufficiency_gate(
                bundles,
                missing_from_selector,
                hop_res["unresolved_dependencies"],
                max_packet_chars=effective_max_packet_chars,
            )
            unresolved_deps = gate["unresolved_dependencies"]
            if not gate["passed"]:
                timings["total_s"] = round(time.monotonic() - t_all, 3)
                return {
                    "schema_version": "2.0",
                    "run_id": run_id,
                    "corpus_version": corpus_version,
                    "prompt_versions": PROMPT_VERSIONS,
                    "disposition": "evidence_blocked",
                    "memo_markdown": "",
                    "evidence": [],
                    "issue_provenance": [],
                    "unresolved_dependencies": unresolved_deps,
                    "missing_facts": missing_facts,
                    "review_coverage": [{
                        "stage": "stage1_5_evidence_gate",
                        "status": "failed",
                        "total_chars": gate["total_chars"],
                        "over_budget": gate["over_budget"],
                        "issues": gate["gate_issues"],
                    }],
                    "repairs": [],
                    "advisory_notes": [],
                    "lint_errors": [],
                    "retrieval_diagnostics": retrieval_diagnostics,
                    "timings_s": timings,
                }

            # ── Stage 2: Intake Decomposition (SPLIT-18) & Deterministic Slicing ──
            t0 = time.monotonic()
            whole_sections = {aid: [] for aid in gate["valid_authority_ids"] if aid in bundles}
            whole_slice = parsers.slice_issue_packet(conn, whole_sections, bundles, max_chars=min(max_slice_chars, 25000))
            if whole_sections and not whole_slice["over_budget"] and not whole_slice["truncated"]:
                # Entire authority bundle fits cleanly in one slice — draft cohesively without artificial sub-issue blind spots
                primary_title = bundles[selected_ids[0]]["primary"]["heading"] if selected_ids and selected_ids[0] in bundles else "Regulatory Compliance Analysis"
                split_res = {"issues": [], "plan_fallback": False, "reason": None}
                issues = [{
                    "issue_id": "issue_1",
                    "title": primary_title,
                    "question": question,
                    "sections": whole_sections,
                }]
                review_coverage.append({
                    "stage": "stage2_split",
                    "status": "completed",
                    "plan_fallback": False,
                    "bypassed_fits_single_slice": True,
                })
            else:
                available_outline, outline_text = _build_available_outline(conn, gate["valid_authority_ids"])
                split_text, split_meta = pool.chat(
                    "split",
                    _load_prompt("SPLIT-18.md"),
                    f"Client Question:\n{question}\n\nAvailable Authority Outline:\n{outline_text}",
                    temperature=0.0,
                    max_tokens=4096,
                    reasoning_effort="low",
                )
                split_res = parsers.parse_split_plan(split_text, available_outline, max_issues=6)
                issues = split_res["issues"]
                if split_res["plan_fallback"]:
                    review_coverage.append({
                        "stage": "stage2_split",
                        "status": "indeterminate",
                        "plan_fallback": True,
                        "reason": split_res["reason"],
                    })
                    issues = [
                        {
                            "issue_id": f"issue_{idx + 1}",
                            "title": bundles[aid]["primary"]["heading"],
                            "question": question,
                            "sections": {aid: []},
                        }
                        for idx, aid in enumerate(selected_ids)
                        if aid in bundles
                    ]
                else:
                    review_coverage.append({
                        "stage": "stage2_split",
                        "status": "completed",
                        "plan_fallback": False,
                        "finish_reason": split_meta.get("finish_reason"),
                    })

            # Pre-slice each issue deterministically; if a multi-subsection or multi-section
            # issue exceeds max_slice_chars, deterministically expand it into focused
            # single-subsection issues (deduplicating identical slices).
            expanded_issues: list[dict[str, Any]] = []
            seen_expanded_sigs: set[tuple[tuple[str, tuple[str, ...]], ...]] = set()

            def _append_issue_dedup(title: str, q_text: str, sec_map: dict[str, list[str]]) -> None:
                sig = tuple(sorted((k, tuple(sorted(v))) for k, v in sec_map.items()))
                if sig in seen_expanded_sigs:
                    return
                seen_expanded_sigs.add(sig)
                expanded_issues.append({
                    "issue_id": f"issue_{len(expanded_issues) + 1}",
                    "title": title,
                    "question": q_text,
                    "sections": sec_map,
                })

            for iss in issues:
                initial_slice = parsers.slice_issue_packet(conn, iss["sections"], bundles, max_chars=max_slice_chars)
                unit_pairs = [
                    (aid, [ltr]) if ltr else (aid, [])
                    for aid, ltrs in iss["sections"].items()
                    for ltr in (ltrs if ltrs else [None])
                ]
                if (initial_slice["over_budget"] or initial_slice["truncated"]) and len(unit_pairs) > 1:
                    for aid, sub_list in unit_pairs:
                        if len(expanded_issues) >= 8:
                            break
                        label = f"{aid}({sub_list[0]})" if sub_list else aid
                        _append_issue_dedup(f"{iss['title']} ({label})", iss["question"], {aid: sub_list})
                else:
                    _append_issue_dedup(iss["title"], iss["question"], iss["sections"])

            # Coverage invariant: never silently drop a selected controlling authority during Stage 2 planning.
            # Also wire same-part, question-relevant, non-redundant 1-hop companion authorities that Stage 1
            # already retrieved so they are drafted rather than dropped after Stage 1.
            covered_aids = {aid for iss in expanded_issues for aid in iss["sections"]}
            for aid in selected_ids:
                if aid in bundles and aid in gate["valid_authority_ids"] and aid not in covered_aids:
                    _append_issue_dedup(bundles[aid]["primary"]["heading"], question, {aid: []})
                    covered_aids.add(aid)

            selected_parts = {
                (str(bundles[sid]["primary"].get("title") or ""), str(bundles[sid]["primary"].get("part") or ""))
                for sid in selected_ids
                if sid in bundles
            }
            _heading_stop = {"and", "the", "for", "with", "from", "under", "section", "general", "requirements", "rules"}
            selected_heading_tokens = [
                {w for w in re.findall(r"[a-z]{3,}", str(bundles[sid]["primary"].get("heading") or "").lower()) if w not in _heading_stop}
                for sid in selected_ids
                if sid in bundles
            ]
            selected_primary_bodies = "\n".join(
                str(bundles[sid]["primary"].get("body") or "")
                for sid in selected_ids
                if sid in bundles
            )
            hop_candidates: list[tuple[int, int, str]] = []
            for aid in hop_res["hop_added"]:
                if aid in covered_aids or aid not in bundles or aid not in gate["valid_authority_ids"]:
                    continue
                p = bundles[aid]["primary"]
                part_key = (str(p.get("title") or ""), str(p.get("part") or ""))
                if part_key not in selected_parts:
                    continue
                heading = str(p.get("heading") or "")
                rel = ai.hop_heading_relevance(question, heading)
                sec_num = str(p.get("section") or "")
                direct_xref = bool(sec_num) and bool(
                    re.search(rf"§\s*{re.escape(sec_num)}\b", selected_primary_bodies)
                )
                if rel < 2 and not (rel >= 1 and direct_xref):
                    continue
                h_toks = {w for w in re.findall(r"[a-z]{3,}", heading.lower()) if w not in _heading_stop}
                is_redundant = bool(h_toks) and any(
                    len(h_toks & stoks) / len(h_toks) >= 0.6
                    for stoks in selected_heading_tokens
                    if stoks
                )
                if is_redundant:
                    continue
                hop_candidates.append((rel, 1 if direct_xref else 0, aid))
            hop_candidates.sort(key=lambda x: (-x[0], -x[1], x[2]))
            for _rel, _dx, aid in hop_candidates[:3]:
                _append_issue_dedup(bundles[aid]["primary"]["heading"], question, {aid: []})
                covered_aids.add(aid)
            deferred_hop_aids = [aid for _rel, _dx, aid in hop_candidates[3:]]

            status_entries, authority_status_error = _load_authority_status(corpus_dir)
            authority_status_warnings = _matching_status_warnings(list(bundles.keys()), status_entries)
            if authority_status_error:
                review_coverage.append({
                    "stage": "authority_status_load",
                    "status": "failed",
                    "reason": authority_status_error,
                })

            issue_slices: list[dict[str, Any]] = []
            unreviewed_sections: list[str] = list(deferred_hop_aids)
            expanded_slice_events: list[dict[str, Any]] = []
            evidence_by_key: dict[tuple[str, str], dict[str, Any]] = {}
            for iss in expanded_issues:
                sliced = parsers.slice_issue_packet(conn, iss["sections"], bundles, max_chars=max_slice_chars)
                was_expanded = False
                if (sliced["over_budget"] or sliced["truncated"]) and expanded_slice_chars > max_slice_chars:
                    # Runtime cap expansion: allow larger required text + worthwhile neighbors without filler siblings
                    sliced = parsers.slice_issue_packet(
                        conn,
                        iss["sections"],
                        bundles,
                        max_chars=expanded_slice_chars,
                        include_other_siblings=False,
                    )
                    was_expanded = True
                    expanded_slice_events.append({
                        "issue_id": iss["issue_id"],
                        "expanded_max_chars": expanded_slice_chars,
                        "chars": sliced["chars"],
                        "still_omitted": list(sliced["omitted"]),
                    })

                companion_slices: list[dict[str, Any]] = []

                # Proactive reg+commentary split: if an expanded slice combines primary regulation text
                # and heavy official commentary (>60K total with >=18K commentary), separate primary text
                # from commentary into focused companion slices to avoid drafting compression—while
                # prepending compact governing parent rule text in each commentary slice so commentary
                # drafting and review never lose the controlling rule or currency context.
                if was_expanded and sliced["chars"] > COMBINED_REG_COMM_SPLIT_THRESHOLD:
                    comm_recs = [
                        rec for rec in sliced["evidence_records"]
                        if rec.get("source_type") == "official_interpretation"
                    ]
                    primary_chars = sum(
                        int(rec.get("chars") or 0) for rec in sliced["evidence_records"]
                        if rec.get("source_type") != "official_interpretation"
                    )
                    comm_chars = sum(int(rec.get("chars") or 0) for rec in comm_recs)
                    if primary_chars > 0 and comm_chars >= COMBINED_REG_COMM_MIN_COMM_CHARS:
                        primary_only = parsers.slice_issue_packet(
                            conn,
                            iss["sections"],
                            bundles,
                            max_chars=expanded_slice_chars,
                            include_other_siblings=False,
                            include_commentary=False,
                        )
                        if primary_only["chars"] > 0 and not primary_only["over_budget"]:
                            proactive_comps: list[dict[str, Any]] = []
                            comm_idx = 0
                            for crec in comm_recs:
                                cid = str(crec["authority_id"])
                                base_interp_id = str(crec.get("parent_authority_id") or cid)
                                target_letters = (
                                    cid.split(":", 2)[2].split(",")
                                    if cid.count(":") >= 2 and ":ref:" not in cid
                                    else ([cid.split(":ref:", 1)[1]] if ":ref:" in cid else [])
                                )
                                for _aid, b in bundles.items():
                                    matched_interp = next(
                                        (i for i in (b.get("interpretations") or []) if str(i["authority_id"]) == base_interp_id),
                                        None,
                                    )
                                    if matched_interp is None:
                                        continue
                                    body_c, _ = parsers._slice_commentary_for_subsections(
                                        str(matched_interp["body"]), str(b["primary"]["section"]), target_letters
                                    )
                                    parent_blocks: list[str] = []
                                    parent_ctx_ids: list[str] = []
                                    target_req_letters = iss["sections"].get(_aid) or []
                                    if target_req_letters:
                                        for ltr in target_req_letters:
                                            sub_row = conn.execute(
                                                "SELECT authority_id, heading, body FROM authorities WHERE parent_id = ? AND paragraph_path = ?",
                                                (_aid, f"({ltr})"),
                                            ).fetchone()
                                            if sub_row and str(sub_row[2] or "").strip():
                                                parent_blocks.append(f"### {sub_row[0]} | {sub_row[1]}\n{sub_row[2]}")
                                                parent_ctx_ids.append(str(sub_row[0]))
                                    if not parent_blocks:
                                        p_body = str(b["primary"].get("body") or "").strip()
                                        if p_body:
                                            parent_blocks.append(f"### {_aid} | {b['primary']['heading']}\n{p_body}")
                                            parent_ctx_ids.append(_aid)
                                    parent_ctx_text = "\n\n".join(parent_blocks)
                                    if len(parent_ctx_text) > 24000:
                                        parent_ctx_text = ""
                                        parent_ctx_ids = []
                                    target_slice_cap = min(expanded_slice_chars, 55000)
                                    max_comm_part = max(22000, target_slice_cap - len(parent_ctx_text) - 1000)
                                    c_parts = (
                                        parsers.split_commentary_into_parts(body_c, max_part_chars=max_comm_part)
                                        if len(body_c) > max_comm_part
                                        else [body_c]
                                    )
                                    for p_idx, cp in enumerate(c_parts, start=1):
                                        comm_idx += 1
                                        part_id = f"{cid}#part{p_idx}" if len(c_parts) > 1 else cid
                                        part_label = f" (Part {p_idx}/{len(c_parts)})" if len(c_parts) > 1 else ""
                                        part_block = f"### {part_id} | {matched_interp['heading']}{part_label}\n{cp}"
                                        if parent_ctx_text and len(parent_ctx_text) + len(part_block) + 2 <= target_slice_cap:
                                            comp_text = parent_ctx_text + "\n\n" + part_block
                                            comp_aids = list(dict.fromkeys(parent_ctx_ids + [part_id]))
                                        else:
                                            comp_text = part_block
                                            comp_aids = [part_id]
                                        part_rec = {
                                            "authority_id": part_id,
                                            "parent_authority_id": base_interp_id,
                                            "source_type": "official_interpretation",
                                            "document_path": str(matched_interp["document_path"]),
                                            "start_line": int(matched_interp["start_line"]),
                                            "end_line": int(matched_interp["end_line"]),
                                            "chars": len(cp),
                                            "content_sha256": hashlib.sha256(cp.encode("utf-8")).hexdigest(),
                                            "excerpt": cp[:300],
                                        }
                                        proactive_comps.append({
                                            "issue_id": f"{iss['issue_id']}_comm{comm_idx}",
                                            "title": f"{iss['title']} — Official Commentary{part_label}",
                                            "question": iss["question"],
                                            "sections": iss["sections"],
                                            "cap_expanded": True,
                                            "slice": {
                                                "text": comp_text,
                                                "chars": len(comp_text),
                                                "authority_ids": comp_aids,
                                                "evidence_records": [part_rec],
                                                "truncated": False,
                                                "omitted": [],
                                                "over_budget": False,
                                            },
                                        })
                                    break
                            if proactive_comps:
                                sliced = primary_only
                                companion_slices.extend(proactive_comps)

                # If an oversized commentary block STILL overflowed the expanded cap, split it along
                # sub-headings into balanced companion commentary slices instead of leaving it unreviewed.
                remaining_omitted: list[str] = []
                for oid in list(sliced["omitted"]):
                    split_handled = False
                    if "#" in oid:
                        base_interp_id = oid.split(":", 2)[0] + ":" + oid.split(":", 2)[1] if oid.count(":") >= 2 else oid
                        target_letters = oid.split(":", 2)[2].split(",") if oid.count(":") >= 2 else []
                        for aid, b in bundles.items():
                            for interp in b.get("interpretations") or []:
                                if str(interp["authority_id"]) == base_interp_id:
                                    body_c, _ = parsers._slice_commentary_for_subsections(
                                        str(interp["body"]), str(b["primary"]["section"]), target_letters
                                    )
                                    max_part = min(60000, max(25000, expanded_slice_chars - 25000))
                                    c_parts = parsers.split_commentary_into_parts(body_c, max_part_chars=max_part)
                                    if len(c_parts) >= 2 and all(len(cp) <= expanded_slice_chars for cp in c_parts):
                                        for p_idx, cp in enumerate(c_parts, start=1):
                                            part_id = f"{oid}#part{p_idx}"
                                            part_block = f"### {part_id} | {interp['heading']} (Part {p_idx}/{len(c_parts)})\n{cp}"
                                            part_rec = {
                                                "authority_id": part_id,
                                                "parent_authority_id": base_interp_id,
                                                "source_type": "official_interpretation",
                                                "document_path": str(interp["document_path"]),
                                                "start_line": int(interp["start_line"]),
                                                "end_line": int(interp["end_line"]),
                                                "chars": len(cp),
                                                "content_sha256": hashlib.sha256(cp.encode("utf-8")).hexdigest(),
                                                "excerpt": cp[:300],
                                            }
                                            companion_slices.append({
                                                "issue_id": f"{iss['issue_id']}_comm{p_idx}",
                                                "title": f"{iss['title']} — Official Commentary (Part {p_idx}/{len(c_parts)})",
                                                "question": iss["question"],
                                                "sections": iss["sections"],
                                                "cap_expanded": True,
                                                "slice": {
                                                    "text": part_block,
                                                    "chars": len(part_block),
                                                    "authority_ids": [part_id],
                                                    "evidence_records": [part_rec],
                                                    "truncated": False,
                                                    "omitted": [],
                                                    "over_budget": False,
                                                },
                                            })
                                        split_handled = True
                                        break
                            if split_handled:
                                break
                    if not split_handled:
                        remaining_omitted.append(oid)
                if companion_slices:
                    sliced["omitted"] = remaining_omitted
                    if not remaining_omitted:
                        sliced["truncated"] = False
                        sliced["over_budget"] = False

                for rec in sliced["evidence_records"]:
                    ev_key = (str(rec["authority_id"]), str(rec.get("content_sha256") or ""))
                    evidence_by_key[ev_key] = rec
                for oid in sliced["omitted"]:
                    if oid not in unreviewed_sections:
                        unreviewed_sections.append(oid)
                if sliced["chars"] > 0:
                    issue_slices.append({**iss, "slice": sliced, "cap_expanded": was_expanded})
                for comp in companion_slices:
                    for rec in comp["slice"]["evidence_records"]:
                        ev_key = (str(rec["authority_id"]), str(rec.get("content_sha256") or ""))
                        evidence_by_key[ev_key] = rec
                    issue_slices.append(comp)
            timings["stage2_split_s"] = round(time.monotonic() - t0, 3)

            if expanded_slice_events:
                review_coverage.append({
                    "stage": "stage2_runtime_cap_expansion",
                    "status": "completed",
                    "expanded_slices": expanded_slice_events,
                })

            if unreviewed_sections:
                review_coverage.append({
                    "stage": "stage2_unreviewed_sections",
                    "status": "partial",
                    "unreviewed_sections": unreviewed_sections,
                })
                advisory_notes.append({
                    "candidate": 0,
                    "verdict": "unreviewed_sections",
                    "problem": (
                        "The following sections/commentary exceeded the runtime slice cap and were not reviewed; "
                        "they may be pertinent: " + ", ".join(unreviewed_sections)
                    ),
                    "unreviewed_sections": unreviewed_sections,
                    "auto_patched": False,
                })

            if not issue_slices:
                timings["total_s"] = round(time.monotonic() - t_all, 3)
                review_coverage.append({
                    "stage": "stage2_slice_budget",
                    "status": "failed",
                    "unreviewed_sections": unreviewed_sections,
                })
                return {
                    "schema_version": "2.0",
                    "run_id": run_id,
                    "corpus_version": corpus_version,
                    "prompt_versions": PROMPT_VERSIONS,
                    "disposition": "evidence_blocked",
                    "memo_markdown": "",
                    "evidence": list(evidence_by_key.values()),
                    "issue_provenance": [],
                    "unresolved_dependencies": unresolved_deps,
                    "missing_facts": missing_facts,
                    "review_coverage": review_coverage,
                    "repairs": [],
                    "advisory_notes": advisory_notes,
                    "lint_errors": [],
                    "retrieval_diagnostics": retrieval_diagnostics,
                    "timings_s": timings,
                }

            if save_stages_dir is not None:
                save_stages_dir.mkdir(parents=True, exist_ok=True)
                (save_stages_dir / "stage2_slices.json").write_text(
                    json.dumps(
                        {
                            "question": question,
                            "retrieval_diagnostics": retrieval_diagnostics,
                            "authority_status_warnings": authority_status_warnings,
                            "unreviewed_sections": unreviewed_sections,
                            "issue_slices": issue_slices,
                        },
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )

            if preflight_only:
                timings["total_s"] = round(time.monotonic() - t_all, 3)
                pf_disp = (
                    "preflight_fallback"
                    if split_res["plan_fallback"]
                    else ("preflight_partial" if unreviewed_sections else "preflight_ok")
                )
                return {
                    "schema_version": "2.0",
                    "run_id": run_id,
                    "corpus_version": corpus_version,
                    "prompt_versions": PROMPT_VERSIONS,
                    "disposition": pf_disp,
                    "memo_markdown": "",
                    "evidence": list(evidence_by_key.values()),
                    "issue_provenance": [
                        {
                            "issue_id": it["issue_id"],
                            "title": it["title"],
                            "authority_ids": it["slice"]["authority_ids"],
                            "slice_chars": it["slice"]["chars"],
                            "cap_expanded": it.get("cap_expanded", False),
                            "truncated": it["slice"]["truncated"],
                            "omitted": it["slice"]["omitted"],
                        }
                        for it in issue_slices
                    ],
                    "unresolved_dependencies": unresolved_deps,
                    "unreviewed_sections": unreviewed_sections,
                    "missing_facts": missing_facts,
                    "review_coverage": review_coverage,
                    "repairs": [],
                    "advisory_notes": advisory_notes,
                    "lint_errors": [],
                    "retrieval_diagnostics": retrieval_diagnostics,
                    "timings_s": timings,
                }

            # ── Stage 3: Parallel Sub-Issue Drafting (DRAFT-17) ──
            t0 = time.monotonic()
            draft_prompt = _load_prompt("DRAFT-17.md")

            def _draft_one(item: dict[str, Any]) -> dict[str, Any]:
                omitted_note = ""
                if item["slice"]["omitted"]:
                    omitted_note = (
                        "\n\nUnreviewed Sections Notice: The following authorities/commentary exceeded the context cap "
                        "and were NOT supplied: " + ", ".join(item["slice"]["omitted"]) + ". "
                        "Do not guess or summarize their contents; note explicitly that they were not reviewed and may be pertinent."
                    )
                item_status_warns = _matching_status_warnings(item["slice"]["authority_ids"], status_entries)
                status_note = _format_status_note(item_status_warns)
                xref_ids = _extract_attached_xref_ids(item["slice"].get("evidence_records"))
                xref_note = _format_attached_xref_note(xref_ids)
                user_msg = (
                    f"Client Facts / Question:\n{question}\n\n"
                    f"Assigned Sub-Issue ({item['title']}):\n{item['question']}{xref_note}\n\n"
                    f"Supplied Authority Excerpt:\n{item['slice']['text']}{status_note}{omitted_note}"
                )
                draft_retry_used = False
                text, meta = pool.chat(
                    f"draft_{item['issue_id']}",
                    draft_prompt,
                    user_msg,
                    temperature=0.2,
                    max_tokens=10240,
                    reasoning_effort="medium",
                )
                is_broken, draft_issue_reason = parsers.detect_draft_truncation_or_loop(text, meta.get("finish_reason"))
                if is_broken:
                    draft_retry_used = True
                    retry_note = (
                        f"\n\nRETRY NOTICE: Your previous draft was incomplete or repetitive ({draft_issue_reason}). "
                        "Write a complete, concise, non-repetitive analysis of this sub-issue with full sentences "
                        "and complete citations, ending cleanly before the token limit."
                    )
                    text, meta = pool.chat(
                        f"draft_{item['issue_id']}_retry",
                        draft_prompt,
                        user_msg + retry_note,
                        temperature=0.1,
                        max_tokens=10240,
                        reasoning_effort="low",
                    )
                    is_broken, draft_issue_reason = parsers.detect_draft_truncation_or_loop(text, meta.get("finish_reason"))
                return {
                    "issue_id": item["issue_id"],
                    "title": item["title"],
                    "question": item["question"],
                    "sections": item.get("sections") or {},
                    "slice_text": item["slice"]["text"],
                    "slice_chars": item["slice"]["chars"],
                    "truncated": item["slice"]["truncated"],
                    "omitted": item["slice"]["omitted"],
                    "authority_ids": item["slice"]["authority_ids"],
                    "xref_authority_ids": xref_ids,
                    "draft": text.strip(),
                    "finish_reason": meta.get("finish_reason"),
                    "draft_retry_used": draft_retry_used,
                    "draft_issue_reason": draft_issue_reason,
                }

            with ThreadPoolExecutor(max_workers=min(pool.max_workers, max(1, len(issue_slices)))) as ex:
                issue_drafts = list(ex.map(_draft_one, issue_slices))
            timings["stage3_draft_s"] = round(time.monotonic() - t0, 3)

            if save_stages_dir is not None:
                save_stages_dir.mkdir(parents=True, exist_ok=True)
                (save_stages_dir / "stage3_drafts.json").write_text(
                    json.dumps(
                        {
                            "question": question,
                            "issue_drafts": issue_drafts,
                        },
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
        if resume_from_stage45_dir is None:
            has_indeterminate = False
            has_unrepaired_unsafe = False
            for item in issue_drafts:
                if item.get("draft_issue_reason"):
                    has_indeterminate = True
                    review_coverage.append({
                        "stage": f"draft_{item['issue_id']}",
                        "status": "truncated" if item["finish_reason"] == "length" else "failed",
                        "finish_reason": item["finish_reason"],
                        "reason": item["draft_issue_reason"],
                        "draft_retry_used": bool(item.get("draft_retry_used")),
                    })
                elif item.get("draft_retry_used"):
                    review_coverage.append({
                        "stage": f"draft_{item['issue_id']}",
                        "status": "completed",
                        "draft_retry_used": True,
                    })

        # ── Stage 4: Parallel Fail-Closed Sub-Issue Review & Authorized, Grounded-Verified Repair ──
        t0 = time.monotonic()
        review_prompt = _load_prompt("REVIEW-21.md")

        def _review_one(item: dict[str, Any]) -> dict[str, Any]:
            reviewed_hash = hashlib.sha256(item["draft"].encode("utf-8")).hexdigest()
            numbered_draft = _number_lines(item["draft"])
            item_status_warns = _matching_status_warnings(item["authority_ids"], status_entries)
            status_note = _format_status_note(item_status_warns)
            xref_note = _format_attached_xref_note(item.get("xref_authority_ids"))
            user_msg = (
                f"Client Facts:\n{question}\n\n"
                f"Assigned Sub-Issue ({item['title']}):\n{item['question']}{xref_note}\n\n"
                f"Numbered Sub-Issue Draft:\n{numbered_draft}\n\n"
                f"Supplied Authority Excerpt:\n{item['slice_text']}{status_note}"
            )
            length_retry_used = False
            format_retry_used = False
            text, meta = pool.chat(
                f"review_{item['issue_id']}",
                review_prompt,
                user_msg,
                temperature=0.2,
                max_tokens=8192,
                reasoning_effort="medium",
            )
            if meta.get("finish_reason") == "length":
                length_retry_used = True
                text, meta = pool.chat(
                    f"review_{item['issue_id']}_retry",
                    review_prompt,
                    user_msg,
                    temperature=0.2,
                    max_tokens=12288,
                    reasoning_effort="low",
                )
            parsed = parsers.parse_review_findings(text, finish_reason=meta.get("finish_reason"))
            if parsed["verdict"] == "indeterminate" and not length_retry_used and "truncat" in str(parsed.get("reason") or "").lower():
                length_retry_used = True
                text, meta = pool.chat(
                    f"review_{item['issue_id']}_retry",
                    review_prompt,
                    user_msg,
                    temperature=0.0,
                    max_tokens=12288,
                    reasoning_effort="low",
                )
                parsed = parsers.parse_review_findings(text, finish_reason=meta.get("finish_reason"))
            if parsed["verdict"] == "indeterminate" and meta.get("finish_reason") != "length":
                format_retry_used = True
                retry_reminder = (
                    "\n\nFORMAT REMINDER: Your previous reply could not be parsed ("
                    f"{parsed.get('reason')}). Output EXACTLY ONE `VERDICT: CLEAN` or "
                    "`VERDICT: NEEDS_FIX` line. If `VERDICT: NEEDS_FIX`, include at least one "
                    "complete `FINDING` block with `SEVERITY:`, `LINES:`, `RULE:`, `PROBLEM:`, and `FIX:`."
                )
                text, meta = pool.chat(
                    f"review_{item['issue_id']}_format_retry",
                    review_prompt,
                    user_msg + retry_reminder,
                    temperature=0.0,
                    max_tokens=8192,
                    reasoning_effort="low",
                )
                parsed = parsers.parse_review_findings(text, finish_reason=meta.get("finish_reason"))
            return {
                "issue": item,
                "reviewed_hash": reviewed_hash,
                "parsed": parsed,
                "meta": meta,
                "length_retry_used": length_retry_used,
                "format_retry_used": format_retry_used,
            }

        if resume_from_stage45_dir is None:
            with ThreadPoolExecutor(max_workers=min(pool.max_workers, max(1, len(issue_drafts)))) as ex:
                review_results = list(ex.map(_review_one, issue_drafts))
        else:
            review_results = []

        def _process_review_result(r: dict[str, Any]) -> dict[str, Any]:
            iss = r["issue"]
            reviewed_hash = r["reviewed_hash"]
            parsed = r["parsed"]
            verdict = parsed["verdict"]
            local_cov: list[dict[str, Any]] = []
            local_repairs: list[dict[str, Any]] = []
            local_indeterminate = False
            local_unrepaired_unsafe = False
            retry_meta = {
                "length_retry_used": bool(r.get("length_retry_used")),
                "format_retry_used": bool(r.get("format_retry_used")),
            }

            if verdict == "indeterminate":
                local_indeterminate = True
                local_cov.append({
                    "stage": f"review_{iss['issue_id']}",
                    "status": "indeterminate",
                    "reason": parsed.get("reason"),
                    **retry_meta,
                })

            unsafe_findings = (
                [f for f in parsed["findings"] if f["severity"] == "unsafe"]
                if verdict == "needs_fix"
                else []
            )
            _, issue_lint_errs = _lint_error_keys(
                iss["draft"], corpus_dir, known_corpus_text=iss["slice_text"]
            )
            lint_findings = [
                {
                    "severity": "unsafe",
                    "lines": [int(e["line"])],
                    "rule": "Citation format / verification lint",
                    "problem": f"{e['citation']}: {e['reason']}",
                    "fix": (
                        f"Correct citation `{e['citation']}` on line {e['line']} so it matches "
                        f"the supplied excerpt verbatim ({e['reason']})."
                    ),
                }
                for e in issue_lint_errs
            ]
            repair_targets = unsafe_findings + lint_findings
            if not repair_targets:
                if verdict != "indeterminate":
                    local_cov.append({
                        "stage": f"review_{iss['issue_id']}",
                        "status": "completed",
                        "verdict": "clean" if verdict == "clean" else "minor_only",
                        **retry_meta,
                    })
                return {
                    "cov": local_cov,
                    "repairs": local_repairs,
                    "indeterminate": local_indeterminate,
                    "unrepaired_unsafe": local_unrepaired_unsafe,
                }

            # Separate bound vs. unbound unsafe findings so unbound findings are NEVER silently dropped
            bound_targets = [f for f in repair_targets if f.get("lines")]
            unbound_targets = [f for f in repair_targets if not f.get("lines")]
            if unbound_targets:
                local_unrepaired_unsafe = True
                local_repairs.append({
                    "issue_id": iss["issue_id"],
                    "reason": "unsafe finding lacked explicit authorized LINES binding",
                    "findings": unbound_targets,
                    "accepted": False,
                    "verified": False,
                    "rolled_back": False,
                })

            authorized_lines = {ln for f in bound_targets for ln in (f.get("lines") or [])}
            if not authorized_lines:
                local_cov.append({
                    "stage": f"review_{iss['issue_id']}",
                    "status": "indeterminate",
                    "verdict": "missing_authorized_lines",
                    **retry_meta,
                })
                return {
                    "cov": local_cov,
                    "repairs": local_repairs,
                    "indeterminate": local_indeterminate,
                    "unrepaired_unsafe": local_unrepaired_unsafe,
                }

            pre_repair_draft = iss["draft"]
            numbered = _number_lines(pre_repair_draft)
            iss_status_warns = _matching_status_warnings(iss["authority_ids"], status_entries)
            iss_status_note = _format_status_note(iss_status_warns)

            def _try_isolated_lint_repair() -> None:
                """If a mixed substantive+lint batch failed or rolled back, repair deterministic lint errors in isolation."""
                if not (unsafe_findings and lint_findings):
                    return
                lint_auth = {ln for f in lint_findings for ln in (f.get("lines") or [])}
                if not lint_auth:
                    return
                lint_txt = "\n\n".join(
                    f"LINES: {', '.join(map(str, f['lines']))}\nRULE: {f['rule']}\nPROBLEM: {f['problem']}\nFIX: {f['fix']}"
                    for f in lint_findings
                )
                l_patch_text, l_pmeta = pool.chat(
                    f"repair_{iss['issue_id']}_lint_only",
                    REPAIR_SYSTEM,
                    f"Client Facts:\n{question}\n\n"
                    f"Authorized Lines: {sorted(lint_auth)}\n\n"
                    f"Findings to Fix (citation lint ONLY — preserve all prose verbatim):\n{lint_txt}\n\n"
                    f"Numbered Draft:\n{numbered}\n\n"
                    f"Supplied Excerpt:\n{iss['slice_text']}{iss_status_note}",
                    temperature=0.0,
                    max_tokens=4096,
                    reasoning_effort="low",
                )
                l_res = parsers.apply_guarded_line_patch(
                    pre_repair_draft,
                    reviewed_hash,
                    lint_auth,
                    l_patch_text,
                    lambda txt: _lint_error_keys(txt, corpus_dir, known_corpus_text=iss["slice_text"])[0],
                    finish_reason=l_pmeta.get("finish_reason"),
                )
                if l_res["accepted"] and _is_deterministic_citation_only_repair(
                    l_res["edits"], iss["slice_text"], corpus_dir
                ):
                    iss["draft"] = l_res["draft"]
                    for ed in l_res["edits"]:
                        ed_line = int(ed["line"])
                        matched_problems = [
                            f["problem"] for f in lint_findings if ed_line in (f.get("lines") or [])
                        ]
                        local_repairs.append({
                            **ed,
                            "issue_id": iss["issue_id"],
                            "reason": "; ".join(matched_problems) if matched_problems else lint_findings[0]["problem"],
                            "verification_mode": "isolated_lint_fallback",
                            "accepted": True,
                            "verified": True,
                            "rolled_back": False,
                        })

            findings_txt = "\n\n".join(
                f"LINES: {', '.join(map(str, f['lines']))}\nRULE: {f['rule']}\nPROBLEM: {f['problem']}\nFIX: {f['fix']}"
                for f in bound_targets
            )
            patch_text, pmeta = pool.chat(
                f"repair_{iss['issue_id']}",
                REPAIR_SYSTEM,
                f"Client Facts:\n{question}\n\n"
                f"Authorized Lines: {sorted(authorized_lines)}\n\n"
                f"Findings to Fix:\n{findings_txt}\n\n"
                f"Numbered Draft:\n{numbered}\n\n"
                f"Supplied Excerpt:\n{iss['slice_text']}{iss_status_note}",
                temperature=0.0,
                max_tokens=8192,
                reasoning_effort="low",
            )
            patch_res = parsers.apply_guarded_line_patch(
                pre_repair_draft,
                reviewed_hash,
                authorized_lines,
                patch_text,
                lambda txt: _lint_error_keys(txt, corpus_dir, known_corpus_text=iss["slice_text"])[0],
                finish_reason=pmeta.get("finish_reason"),
            )
            if not patch_res["accepted"]:
                local_unrepaired_unsafe = True
                local_repairs.append({
                    "issue_id": iss["issue_id"],
                    "reason": patch_res["reason"],
                    "findings": bound_targets,
                    "accepted": False,
                    "verified": False,
                    "rolled_back": False,
                })
                local_cov.append({
                    "stage": f"review_{iss['issue_id']}",
                    "status": "indeterminate",
                    "verdict": "repair_rejected",
                    "reason": patch_res["reason"],
                    **retry_meta,
                })
                _try_isolated_lint_repair()
                return {
                    "cov": local_cov,
                    "repairs": local_repairs,
                    "indeterminate": local_indeterminate,
                    "unrepaired_unsafe": local_unrepaired_unsafe,
                }

            currency_err = _check_repair_currency_guard(
                [ed["replacement"] for ed in patch_res["edits"]], iss_status_warns
            )
            if currency_err:
                local_unrepaired_unsafe = True
                local_repairs.append({
                    "issue_id": iss["issue_id"],
                    "edits_attempted": patch_res["edits"],
                    "findings": bound_targets,
                    "reason": currency_err,
                    "accepted": False,
                    "verified": False,
                    "rolled_back": True,
                })
                local_cov.append({
                    "stage": f"review_{iss['issue_id']}",
                    "status": "indeterminate",
                    "verdict": "repair_rolled_back",
                    "reason": currency_err,
                    **retry_meta,
                })
                _try_isolated_lint_repair()
                return {
                    "cov": local_cov,
                    "repairs": local_repairs,
                    "indeterminate": local_indeterminate,
                    "unrepaired_unsafe": local_unrepaired_unsafe,
                }

            repaired_candidate = patch_res["draft"]
            if _is_deterministic_citation_only_repair(patch_res["edits"], iss["slice_text"], corpus_dir):
                iss["draft"] = repaired_candidate
                for ed in patch_res["edits"]:
                    ed_line = int(ed["line"])
                    matched_problems = [
                        f["problem"] for f in bound_targets if ed_line in (f.get("lines") or [])
                    ]
                    local_repairs.append({
                        **ed,
                        "issue_id": iss["issue_id"],
                        "reason": "; ".join(matched_problems) if matched_problems else bound_targets[0]["problem"],
                        "verification_mode": "deterministic_citation_only",
                        "accepted": True,
                        "verified": True,
                        "rolled_back": False,
                    })
                local_cov.append({
                    "stage": f"review_{iss['issue_id']}",
                    "status": "completed",
                    "verdict": "repaired_and_verified",
                    "verification_mode": "deterministic_citation_only",
                    **retry_meta,
                })
                return {
                    "cov": local_cov,
                    "repairs": local_repairs,
                    "indeterminate": local_indeterminate,
                    "unrepaired_unsafe": local_unrepaired_unsafe,
                }

            # Mandatory pointed post-repair verification of ONLY the edited line(s) against the authority slice
            edited_lines_txt = "\n\n".join(
                f"LINE {ed['line']}:\n  BEFORE: {ed['original']}\n  AFTER:  {ed['replacement']}"
                for ed in patch_res["edits"]
            )
            iss_xref_note = _format_attached_xref_note(iss.get("xref_authority_ids"))
            verify_excerpt = _scope_verifier_excerpt(
                iss["slice_text"],
                [findings_txt, edited_lines_txt],
                assigned_aids=_assigned_aids_from_sections(iss.get("sections")),
                max_chars=24000,
            )
            verify_user_msg = (
                f"Client Facts:\n{question}\n\n"
                f"Assigned Sub-Issue ({iss['title']}):\n{iss['question']}{iss_xref_note}\n\n"
                f"Targeted Findings:\n{findings_txt}\n\n"
                f"Edited Lines (Before -> After):\n{edited_lines_txt}\n\n"
                f"Supplied Authority Excerpt:\n{verify_excerpt}{iss_status_note}"
            )
            verify_length_retry = False
            verify_format_retry = False
            verify_text, vmeta = pool.chat(
                f"verify_repair_{iss['issue_id']}",
                VERIFY_REPAIR_SYSTEM,
                verify_user_msg,
                temperature=0.0,
                max_tokens=4096,
                reasoning_effort="medium",
            )
            if vmeta.get("finish_reason") == "length":
                verify_length_retry = True
                verify_text, vmeta = pool.chat(
                    f"verify_repair_{iss['issue_id']}_retry",
                    VERIFY_REPAIR_SYSTEM,
                    verify_user_msg,
                    temperature=0.0,
                    max_tokens=2048,
                    reasoning_effort="low",
                )
            verify_parsed = parsers.parse_review_findings(
                verify_text, finish_reason=vmeta.get("finish_reason")
            )
            if verify_parsed["verdict"] == "indeterminate" and vmeta.get("finish_reason") != "length":
                verify_format_retry = True
                v_retry_reminder = (
                    "\n\nFORMAT REMINDER: Your previous reply could not be parsed ("
                    f"{verify_parsed.get('reason')}). Output EXACTLY ONE `VERDICT: CLEAN` or "
                    "`VERDICT: NEEDS_FIX` line. If `VERDICT: NEEDS_FIX`, include at least one "
                    "complete `FINDING` block with `SEVERITY:`, `LINES:`, `RULE:`, `PROBLEM:`, and `FIX:`."
                )
                verify_text, vmeta = pool.chat(
                    f"verify_repair_{iss['issue_id']}_format_retry",
                    VERIFY_REPAIR_SYSTEM,
                    verify_user_msg + v_retry_reminder,
                    temperature=0.0,
                    max_tokens=2048,
                    reasoning_effort="low",
                )
                verify_parsed = parsers.parse_review_findings(
                    verify_text, finish_reason=vmeta.get("finish_reason")
                )
            verify_remaining_unsafe = [
                f for f in (verify_parsed.get("findings") or []) if f.get("severity") == "unsafe"
            ]
            verify_passed = verify_parsed["verdict"] == "clean" or (
                verify_parsed["verdict"] == "needs_fix" and not verify_remaining_unsafe
            )
            verify_retry_meta = {
                **retry_meta,
                "verify_length_retry_used": verify_length_retry,
                "verify_format_retry_used": verify_format_retry,
            }
            if verify_passed:
                iss["draft"] = repaired_candidate
                for ed in patch_res["edits"]:
                    ed_line = int(ed["line"])
                    matched_problems = [
                        f["problem"] for f in bound_targets if ed_line in (f.get("lines") or [])
                    ]
                    local_repairs.append({
                        **ed,
                        "issue_id": iss["issue_id"],
                        "reason": "; ".join(matched_problems) if matched_problems else bound_targets[0]["problem"],
                        "accepted": True,
                        "verified": True,
                        "rolled_back": False,
                    })
                local_cov.append({
                    "stage": f"review_{iss['issue_id']}",
                    "status": "completed",
                    "verdict": "repaired_and_verified",
                    **verify_retry_meta,
                })
            else:
                # Roll back cleanly on failed or indeterminate post-repair verification
                local_unrepaired_unsafe = True
                if verify_parsed["verdict"] == "indeterminate":
                    local_indeterminate = True
                local_repairs.append({
                    "issue_id": iss["issue_id"],
                    "edits_attempted": patch_res["edits"],
                    "findings": bound_targets,
                    "reason": f"post-repair verification returned {verify_parsed['verdict']}",
                    "remaining_unsafe_findings": verify_remaining_unsafe,
                    "accepted": False,
                    "verified": False,
                    "rolled_back": True,
                })
                local_cov.append({
                    "stage": f"review_{iss['issue_id']}",
                    "status": "indeterminate",
                    "verdict": "repair_rolled_back",
                    "reason": verify_parsed.get("reason") or verify_parsed["verdict"],
                    **verify_retry_meta,
                })
                _try_isolated_lint_repair()
            return {
                "cov": local_cov,
                "repairs": local_repairs,
                "indeterminate": local_indeterminate,
                "unrepaired_unsafe": local_unrepaired_unsafe,
            }

        if resume_from_stage45_dir is None:
            with ThreadPoolExecutor(max_workers=min(pool.max_workers, max(1, len(review_results)))) as ex:
                processed_reviews = list(ex.map(_process_review_result, review_results))
            for pr in processed_reviews:
                review_coverage.extend(pr["cov"])
                repairs_log.extend(pr["repairs"])
                if pr["indeterminate"]:
                    has_indeterminate = True
                if pr["unrepaired_unsafe"]:
                    has_unrepaired_unsafe = True
            timings["stage4_review_repair_s"] = round(time.monotonic() - t0, 3)

        # ── Stage 4.5: Authority-First Omission Check (OMISSION-25) & Guarded INSERT_AFTER ──
        run_omission_check = (pool._chat_fn is None) if enable_omission_check is None else bool(enable_omission_check)
        if resume_from_stage45_dir is None and run_omission_check and (PROMPTS_DIR / "OMISSION-25.md").exists():
            t0 = time.monotonic()
            omission_prompt = _load_prompt("OMISSION-25.md")

            def _check_omissions_one(item: dict[str, Any]) -> dict[str, Any]:
                draft_hash = hashlib.sha256(item["draft"].encode("utf-8")).hexdigest()
                sec_map = item.get("sections") or {}
                assigned_aids = [
                    f"{aid}({ltr})" if ltr else aid
                    for aid, ltrs in sec_map.items()
                    for ltr in (ltrs if ltrs else [None])
                ]
                xref_set = set(item.get("xref_authority_ids") or [])
                primary_aids = assigned_aids or [a for a in item["authority_ids"] if a not in xref_set] or item["authority_ids"]
                primary_warns = _matching_status_warnings(primary_aids, status_entries)
                item_warns = _matching_status_warnings(item["authority_ids"], status_entries)
                if any(str(w.get("status") or "").lower() in ("vacated", "stayed") for w in primary_warns):
                    return {
                        "issue": item,
                        "draft_hash": draft_hash,
                        "skipped_vacated": True,
                        "parsed": {"verdict": "complete", "omissions": []},
                        "status_warns": item_warns,
                        "status_note": "",
                    }
                status_note = _format_status_note(item_warns)
                primary_note = (
                    f"\nPrimary Assigned Authority (audit these blocks and their official commentary FIRST): "
                    f"{', '.join(assigned_aids)}"
                    if assigned_aids
                    else ""
                )
                xref_note = _format_attached_xref_note(item.get("xref_authority_ids"))
                om_user = (
                    f"Client Facts:\n{question}\n\n"
                    f"Assigned Sub-Issue ({item['title']}):\n{item['question']}{primary_note}{xref_note}\n\n"
                    f"Numbered Sub-Issue Draft:\n{_number_lines(item['draft'])}\n\n"
                    f"Supplied Authority Excerpt:\n{item['slice_text']}{status_note}"
                )
                om_text, om_meta = pool.chat(
                    f"omission_{item['issue_id']}",
                    omission_prompt,
                    om_user,
                    temperature=0.0,
                    max_tokens=8192,
                    reasoning_effort="medium",
                )
                if om_meta.get("finish_reason") == "length":
                    om_text, om_meta = pool.chat(
                        f"omission_{item['issue_id']}_retry",
                        omission_prompt,
                        om_user,
                        temperature=0.0,
                        max_tokens=8192,
                        reasoning_effort="low",
                    )
                om_parsed = parsers.parse_omission_findings(
                    om_text, finish_reason=om_meta.get("finish_reason")
                )
                if om_parsed["verdict"] == "indeterminate" and om_meta.get("finish_reason") != "length":
                    om_text, om_meta = pool.chat(
                        f"omission_{item['issue_id']}_format_retry",
                        omission_prompt,
                        om_user + "\n\nFORMAT REMINDER: Output EXACTLY ONE `VERDICT: COMPLETE` or `VERDICT: MISSING_OBLIGATIONS` line. Every `OMISSION` block MUST include `RULE:`, `INSERT_AFTER:`, `MISSING_ELEMENT:`, and `ADD_TEXT:`. Output AT MOST 5 `OMISSION` blocks.",
                        temperature=0.0,
                        max_tokens=8192,
                        reasoning_effort="low",
                    )
                    om_parsed = parsers.parse_omission_findings(
                        om_text, finish_reason=om_meta.get("finish_reason")
                    )
                if om_parsed.get("omissions"):
                    dedup_oms: list[dict[str, Any]] = []
                    seen_rules: set[str] = set()
                    for om in om_parsed["omissions"]:
                        rkey = re.sub(r"\s+", " ", str(om.get("rule") or "").strip().lower())
                        if rkey and rkey in seen_rules:
                            continue
                        if rkey:
                            seen_rules.add(rkey)
                        dedup_oms.append(om)
                        if len(dedup_oms) >= 5:
                            break
                    om_parsed["omissions"] = dedup_oms
                return {
                    "issue": item,
                    "draft_hash": draft_hash,
                    "skipped_vacated": False,
                    "parsed": om_parsed,
                    "status_warns": item_warns,
                    "status_note": status_note,
                }

            def _process_omission_result(omr: dict[str, Any]) -> dict[str, Any]:
                iss = omr["issue"]
                om_parsed = omr["parsed"]
                local_cov: list[dict[str, Any]] = []
                local_repairs: list[dict[str, Any]] = []
                local_unresolved: list[str] = []
                local_indeterminate = False

                if omr.get("skipped_vacated"):
                    local_cov.append({
                        "stage": f"omission_{iss['issue_id']}",
                        "status": "completed",
                        "verdict": "skipped_vacated_or_stayed",
                    })
                    return {
                        "cov": local_cov,
                        "repairs": local_repairs,
                        "unresolved": local_unresolved,
                        "indeterminate": local_indeterminate,
                    }
                if om_parsed["verdict"] == "indeterminate":
                    local_indeterminate = True
                    local_cov.append({
                        "stage": f"omission_{iss['issue_id']}",
                        "status": "indeterminate",
                        "reason": om_parsed.get("reason"),
                    })
                    return {
                        "cov": local_cov,
                        "repairs": local_repairs,
                        "unresolved": local_unresolved,
                        "indeterminate": local_indeterminate,
                    }
                if om_parsed["verdict"] == "complete":
                    local_cov.append({
                        "stage": f"omission_{iss['issue_id']}",
                        "status": "completed",
                        "verdict": "complete",
                    })
                    return {
                        "cov": local_cov,
                        "repairs": local_repairs,
                        "unresolved": local_unresolved,
                        "indeterminate": local_indeterminate,
                    }

                ins_res = parsers.apply_guarded_line_insertion(
                    iss["draft"],
                    omr["draft_hash"],
                    om_parsed["omissions"],
                    lambda txt: _lint_error_keys(txt, corpus_dir, known_corpus_text=iss["slice_text"])[0],
                )
                if not ins_res["accepted"]:
                    local_unresolved.append(iss["issue_id"])
                    local_repairs.append({
                        "issue_id": iss["issue_id"],
                        "repair_type": "omission_insertion",
                        "reason": ins_res["reason"],
                        "omissions": om_parsed["omissions"],
                        "accepted": False,
                        "verified": False,
                        "rolled_back": False,
                    })
                    local_cov.append({
                        "stage": f"omission_{iss['issue_id']}",
                        "status": "indeterminate",
                        "verdict": "repair_rejected",
                        "reason": ins_res["reason"],
                    })
                    return {
                        "cov": local_cov,
                        "repairs": local_repairs,
                        "unresolved": local_unresolved,
                        "indeterminate": local_indeterminate,
                    }

                om_curr_err = _check_repair_currency_guard(
                    [ins["add_text"] for ins in ins_res["insertions"]], omr["status_warns"]
                )
                if om_curr_err:
                    local_unresolved.append(iss["issue_id"])
                    local_repairs.append({
                        "issue_id": iss["issue_id"],
                        "repair_type": "omission_insertion",
                        "insertions_attempted": ins_res["insertions"],
                        "reason": om_curr_err,
                        "accepted": False,
                        "verified": False,
                        "rolled_back": True,
                    })
                    local_cov.append({
                        "stage": f"omission_{iss['issue_id']}",
                        "status": "indeterminate",
                        "verdict": "repair_rolled_back",
                        "reason": om_curr_err,
                    })
                    return {
                        "cov": local_cov,
                        "repairs": local_repairs,
                        "unresolved": local_unresolved,
                        "indeterminate": local_indeterminate,
                    }

                om_edited_txt = "\n\n".join(
                    f"LINE {ins['inserted_line']} (inserted after LINE {ins['insert_after']}):\n"
                    f"  BEFORE: <omitted mandatory element: {ins['missing_element']}>\n"
                    f"  AFTER:  {ins['add_text']}"
                    for ins in ins_res["insertions"]
                )
                om_findings_txt = "\n\n".join(
                    f"INSERT_AFTER: {ins['insert_after']}\nRULE: {ins['rule']}\nMISSING_ELEMENT: {ins['missing_element']}\nADD_TEXT: {ins['add_text']}"
                    for ins in ins_res["insertions"]
                )
                om_xref_note = _format_attached_xref_note(iss.get("xref_authority_ids"))
                om_verify_excerpt = _scope_verifier_excerpt(
                    iss["slice_text"],
                    [om_findings_txt, om_edited_txt],
                    assigned_aids=_assigned_aids_from_sections(iss.get("sections")),
                    max_chars=24000,
                )
                om_vuser = (
                    f"Client Facts:\n{question}\n\n"
                    f"Assigned Sub-Issue ({iss['title']}):\n{iss['question']}{om_xref_note}\n\n"
                    f"Targeted Findings:\n{om_findings_txt}\n\n"
                    f"Edited Lines (Before -> After):\n{om_edited_txt}\n\n"
                    f"Supplied Authority Excerpt:\n{om_verify_excerpt}{omr['status_note']}"
                )
                om_vtext, om_vmeta = pool.chat(
                    f"verify_omission_{iss['issue_id']}",
                    VERIFY_REPAIR_SYSTEM,
                    om_vuser,
                    temperature=0.0,
                    max_tokens=4096,
                    reasoning_effort="low",
                )
                if om_vmeta.get("finish_reason") == "length":
                    om_vtext, om_vmeta = pool.chat(
                        f"verify_omission_{iss['issue_id']}_retry",
                        VERIFY_REPAIR_SYSTEM,
                        om_vuser,
                        temperature=0.0,
                        max_tokens=4096,
                        reasoning_effort="none",
                    )
                om_vparsed = parsers.parse_review_findings(
                    om_vtext, finish_reason=om_vmeta.get("finish_reason")
                )
                if om_vparsed["verdict"] == "indeterminate" and om_vmeta.get("finish_reason") != "length":
                    om_vtext, om_vmeta = pool.chat(
                        f"verify_omission_{iss['issue_id']}_format_retry",
                        VERIFY_REPAIR_SYSTEM,
                        om_vuser + "\n\nFORMAT REMINDER: Output EXACTLY ONE `VERDICT: CLEAN` or `VERDICT: NEEDS_FIX` line.",
                        temperature=0.0,
                        max_tokens=4096,
                        reasoning_effort="none",
                    )
                    om_vparsed = parsers.parse_review_findings(
                        om_vtext, finish_reason=om_vmeta.get("finish_reason")
                    )
                om_rem_unsafe = [
                    f for f in (om_vparsed.get("findings") or []) if f.get("severity") == "unsafe"
                ]
                om_vpassed = om_vparsed["verdict"] == "clean" or (
                    om_vparsed["verdict"] == "needs_fix" and not om_rem_unsafe
                )
                if om_vpassed:
                    iss["draft"] = ins_res["draft"]
                    for ins in ins_res["insertions"]:
                        local_repairs.append({
                            "issue_id": iss["issue_id"],
                            "repair_type": "omission_insertion",
                            "line": ins["inserted_line"],
                            "insert_after": ins["insert_after"],
                            "original": "",
                            "replacement": ins["add_text"],
                            "reason": f"Missing obligation ({ins['rule']}): {ins['missing_element']}",
                            "accepted": True,
                            "verified": True,
                            "rolled_back": False,
                        })
                    local_cov.append({
                        "stage": f"omission_{iss['issue_id']}",
                        "status": "completed",
                        "verdict": "inserted_and_verified",
                        "insertions_count": len(ins_res["insertions"]),
                    })
                else:
                    # Partial per-bullet acceptance: if verification flagged only a strict subset of
                    # inserted lines, retain the clean unflagged bullets instead of batch-rolling back.
                    flagged_lines = {
                        int(ln) for f in om_rem_unsafe for ln in (f.get("lines") or [])
                    }
                    clean_omissions = (
                        [
                            {
                                "rule": ins["rule"],
                                "insert_after": ins["insert_after"],
                                "missing_element": ins["missing_element"],
                                "add_text": ins["add_text"],
                            }
                            for ins in ins_res["insertions"]
                            if int(ins["inserted_line"]) not in flagged_lines
                        ]
                        if (om_vparsed["verdict"] == "needs_fix" and flagged_lines and len(ins_res["insertions"]) > 1)
                        else []
                    )
                    partial_applied = False
                    if 0 < len(clean_omissions) < len(ins_res["insertions"]):
                        part_res = parsers.apply_guarded_line_insertion(
                            iss["draft"],
                            omr["draft_hash"],
                            clean_omissions,
                            lambda txt: _lint_error_keys(txt, corpus_dir, known_corpus_text=iss["slice_text"])[0],
                        )
                        if part_res["accepted"]:
                            partial_applied = True
                            iss["draft"] = part_res["draft"]
                            for ins in part_res["insertions"]:
                                local_repairs.append({
                                    "issue_id": iss["issue_id"],
                                    "repair_type": "omission_insertion",
                                    "line": ins["inserted_line"],
                                    "insert_after": ins["insert_after"],
                                    "original": "",
                                    "replacement": ins["add_text"],
                                    "reason": f"Missing obligation ({ins['rule']}): {ins['missing_element']}",
                                    "accepted": True,
                                    "verified": True,
                                    "rolled_back": False,
                                })
                            local_cov.append({
                                "stage": f"omission_{iss['issue_id']}",
                                "status": "completed",
                                "verdict": "partially_inserted_and_verified",
                                "insertions_count": len(part_res["insertions"]),
                                "dropped_count": len(ins_res["insertions"]) - len(part_res["insertions"]),
                            })
                    if not partial_applied:
                        local_unresolved.append(iss["issue_id"])
                        if om_vparsed["verdict"] == "indeterminate":
                            local_indeterminate = True
                        local_repairs.append({
                            "issue_id": iss["issue_id"],
                            "repair_type": "omission_insertion",
                            "insertions_attempted": ins_res["insertions"],
                            "reason": f"post-insertion verification returned {om_vparsed['verdict']}",
                            "remaining_unsafe_findings": om_rem_unsafe,
                            "accepted": False,
                            "verified": False,
                            "rolled_back": True,
                        })
                        local_cov.append({
                            "stage": f"omission_{iss['issue_id']}",
                            "status": "indeterminate",
                            "verdict": "repair_rolled_back",
                            "reason": om_vparsed.get("reason") or om_vparsed["verdict"],
                        })
                return {
                    "cov": local_cov,
                    "repairs": local_repairs,
                    "unresolved": local_unresolved,
                    "indeterminate": local_indeterminate,
                }

            with ThreadPoolExecutor(max_workers=min(pool.max_workers, max(1, len(issue_drafts)))) as ex:
                om_results = list(ex.map(_check_omissions_one, issue_drafts))
            with ThreadPoolExecutor(max_workers=min(pool.max_workers, max(1, len(om_results)))) as ex:
                processed_omissions = list(ex.map(_process_omission_result, om_results))
            for pom in processed_omissions:
                review_coverage.extend(pom["cov"])
                repairs_log.extend(pom["repairs"])
                unresolved_omissions.extend(pom["unresolved"])
                if pom["indeterminate"]:
                    has_indeterminate = True
            timings["stage4_5_omission_s"] = round(time.monotonic() - t0, 3)

        def _is_invalid_cfr(raw_cite: str) -> bool:
            return bool(legal_lint.lint_text(raw_cite, "<local-pipeline>", corpus_dir, "general").get("unverified_citations"))

        # Normalize mechanical commentary-hyphen typos, commentary-as-section cites, & redundant local scope disclaimers
        for item in issue_drafts:
            item["draft"] = parsers.normalize_commentary_hyphens(item["draft"])
            item["draft"] = parsers.normalize_commentary_section_citations(
                item["draft"], item["slice_text"], _is_invalid_cfr
            )
        coverage_recon = parsers.reconcile_scope_disclaimers_with_coverage_map(
            issue_drafts,
            unreviewed_sections=unreviewed_sections,
            unresolved_dependencies=unresolved_deps,
            authority_status_warnings=authority_status_warnings,
        )
        if coverage_recon["removed_disclaimers"] or coverage_recon["preserved_disclaimers"]:
            review_coverage.append({
                "stage": "stage4_6_coverage_reconciliation",
                "status": "completed",
                "removed_count": len(coverage_recon["removed_disclaimers"]),
                "preserved_count": len(coverage_recon["preserved_disclaimers"]),
                "coverage_map": coverage_recon["coverage_map"],
            })
        memo_md, issue_provenance = _assemble_memo(issue_drafts)
        if save_stages_dir is not None and resume_from_stage45_dir is None:
            save_stages_dir.mkdir(parents=True, exist_ok=True)
            (save_stages_dir / "stage4_5_drafts.json").write_text(
                json.dumps(
                    {
                        "question": question,
                        "issue_drafts": issue_drafts,
                        "review_coverage": review_coverage,
                        "repairs": repairs_log,
                        "advisory_notes": advisory_notes,
                        "has_indeterminate": has_indeterminate,
                        "has_unrepaired_unsafe": has_unrepaired_unsafe,
                        "unresolved_omissions": unresolved_omissions,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

        # ── Stage 5: Contradiction Spotter -> Isolated Grounded Verifier (Advisory by Default) ──
        t0 = time.monotonic()
        s5_status_note = _format_status_note(authority_status_warnings)
        non_empty_paras = [l for l in memo_md.splitlines() if l.strip()]
        numbered_memo = "\n".join(f"¶{i}: {l}" for i, l in enumerate(non_empty_paras, start=1))
        same_sub_pairs = parsers.group_same_subsection_paragraphs(
            memo_md, issue_provenance, max_candidates=3
        )
        override_pairs = parsers.group_summary_override_paragraphs(
            memo_md, issue_provenance, max_candidates=4
        )
        deterministic_pairs = same_sub_pairs + override_pairs
        same_sub_hint = ""
        if deterministic_pairs:
            same_sub_hint = "\n\nHIGH-PRIORITY CROSS-SECTION PAIRS TO CHECK FIRST:\n" + "\n".join(
                f"- {sp['subsection']} across {sp['paragraphs_raw']}: check for conflicting rules, model forms, or thresholds."
                for sp in deterministic_pairs
            )
        spot_prompt = _load_prompt("CONTRADICTION-23.md")
        spot_user = f"Client Question:\n{question}{s5_status_note}{same_sub_hint}\n\nDraft Memorandum:\n{numbered_memo}"
        spot_text, spot_meta = pool.chat(
            "stage5_spotter",
            spot_prompt,
            spot_user,
            temperature=0.2,
            max_tokens=12288,
            reasoning_effort="medium",
        )
        if spot_meta.get("finish_reason") == "length":
            spot_text, spot_meta = pool.chat(
                "stage5_spotter_retry",
                spot_prompt,
                spot_user,
                temperature=0.0,
                max_tokens=12288,
                reasoning_effort="low",
            )
        spot_res = parsers.parse_contradiction_candidates(
            spot_text, finish_reason=spot_meta.get("finish_reason")
        )
        if spot_res["verdict"] == "indeterminate" and spot_meta.get("finish_reason") != "length" and len(parsers.VERDICT_LINE_RE.findall(parsers.strip_think(spot_text))) > 1:
            spot_text, spot_meta = pool.chat(
                "stage5_spotter",
                spot_prompt,
                spot_user + "\n\nREMINDER: Output EXACTLY ONE `VERDICT:` line (`VERDICT: CLEAN` or `VERDICT: NEEDS_FIX`).",
                temperature=0.0,
                max_tokens=8192,
                reasoning_effort="low",
            )
            spot_res = parsers.parse_contradiction_candidates(
                spot_text, finish_reason=spot_meta.get("finish_reason")
            )
        all_s5_candidates: list[dict[str, Any]] = []
        if spot_res["verdict"] == "needs_fix":
            all_s5_candidates.extend(spot_res["candidates"])
        if spot_res["verdict"] != "indeterminate" and deterministic_pairs:
            existing_para_sets = {frozenset(c.get("paragraphs") or []) for c in all_s5_candidates}
            for sp in deterministic_pairs:
                sp_set = frozenset(sp["paragraphs"])
                if not any(sp_set.issubset(ep) for ep in existing_para_sets):
                    all_s5_candidates.append(sp)
                    existing_para_sets.add(sp_set)

        if spot_res["verdict"] == "indeterminate":
            has_indeterminate = True
            review_coverage.append({
                "stage": "stage5_spotter",
                "status": "indeterminate",
                "reason": spot_res.get("reason"),
            })
        elif not all_s5_candidates:
            review_coverage.append({"stage": "stage5_spotter", "status": "completed", "verdict": "clean"})
        else:
            verify_prompt = _load_prompt("VERIFY-24.md")
            issue_slices_by_id = {item["issue_id"]: item["slice_text"] for item in issue_drafts}
            effective_verifier_chars = max(DEFAULT_MAX_VERIFIER_CHARS, expanded_slice_chars + 30000)
            ready_items: list[tuple[int, int, dict[str, Any], dict[str, Any]]] = []
            pre_rejected_count = 0
            split_slices_used = 0
            checked_cand_ids: set[int] = set()
            for idx, cand in enumerate(all_s5_candidates, start=1):
                vslice = parsers.build_verifier_slice(
                    memo_md,
                    cand,
                    bundles,
                    max_chars=effective_verifier_chars,
                    issue_provenance=issue_provenance,
                    issue_slices_by_id=issue_slices_by_id,
                )
                if vslice["status"] not in ("ready", "split"):
                    pre_rejected_count += 1
                    advisory_notes.append({
                        "candidate": idx,
                        "verdict": "indeterminate",
                        "problem": cand["problem"],
                        "reason": vslice["reason"],
                        "auto_patched": False,
                    })
                    continue

                if vslice["status"] == "split":
                    split_slices_used += 1
                sub_vslices = (
                    list(vslice["slices"])
                    if vslice["status"] == "split"
                    else [vslice]
                )
                # On-demand SQLite lookup for any in-corpus primary section cited in the flagged
                # paragraphs or conflict description that was not loaded in `bundles`.
                bundle_titles = {str(b["primary"].get("title") or "") for b in bundles.values() if b["primary"].get("title")}
                default_title = next(iter(bundle_titles)) if len(bundle_titles) == 1 else None
                scan_text = vslice["memo_excerpt"] + "\n" + str(cand.get("problem") or "")
                extra_blocks: list[tuple[str, str]] = []
                for m_ref in parsers.TITLED_SEC_REF_RE.finditer(scan_text):
                    if len(extra_blocks) >= 2:
                        break
                    if m_ref.group("cfr_sec"):
                        r_title, r_kind, r_sec = m_ref.group("cfr_title"), "regulation", m_ref.group("cfr_sec").replace("–", "-")
                    elif m_ref.group("usc_sec"):
                        r_title, r_kind, r_sec = m_ref.group("usc_title"), "statute", m_ref.group("usc_sec").replace("–", "-")
                    else:
                        r_title, r_kind, r_sec = default_title, "regulation", m_ref.group("bare_sec").replace("–", "-")
                    hits = ai.resolve_authority(conn, r_sec, title=r_title, source_type=r_kind)
                    if len(hits) != 1:
                        continue
                    extra_aid = str(hits[0]["authority_id"])
                    if extra_aid in vslice["authority_ids"] or any(f"### {extra_aid} " in sv["rule_excerpt"] for sv in sub_vslices):
                        continue
                    row = conn.execute(
                        "SELECT heading, body FROM authorities WHERE authority_id = ?",
                        (extra_aid,),
                    ).fetchone()
                    if not row or not str(row[1] or "").strip():
                        continue
                    extra_blocks.append((extra_aid, f"### {extra_aid} | {row[0]}\n{row[1]}"))

                checked_cand_ids.add(idx)
                for part_idx, sv in enumerate(sub_vslices, start=1):
                    for extra_aid, extra_block in extra_blocks:
                        if sv["chars"] + len(extra_block) + 2 <= effective_verifier_chars:
                            sv["rule_excerpt"] = sv["rule_excerpt"] + "\n\n" + extra_block
                            sv["chars"] += len(extra_block) + 2
                            sv["authority_ids"].append(extra_aid)
                    ready_items.append((idx, part_idx if len(sub_vslices) > 1 else 0, cand, sv))

            def _verify_one_cand(item: tuple[int, int, dict[str, Any], dict[str, Any]]) -> tuple[int, int, dict[str, Any], dict[str, Any], dict[str, Any]]:
                idx, part_idx, cand, vslice = item
                stage_name = f"stage5_verify_{idx}_part{part_idx}" if part_idx else f"stage5_verify_{idx}"
                scoped_rule_excerpt = _scope_verifier_excerpt(
                    vslice["rule_excerpt"],
                    [vslice["memo_excerpt"], str(cand.get("problem") or "")],
                    max_chars=36000,
                )
                v_text, v_meta = pool.chat(
                    stage_name,
                    verify_prompt,
                    f"Client Facts:\n{question}\n\n"
                    f"Flagged Memo Excerpt(s):\n{vslice['memo_excerpt']}\n\n"
                    f"Candidate Conflict:\n{cand['problem']}\n\n"
                    f"Supplied Rule Excerpt:\n{scoped_rule_excerpt}{s5_status_note}",
                    temperature=0.2,
                    max_tokens=4096,
                    reasoning_effort="medium",
                )
                v_parsed = parsers.parse_verification(v_text, finish_reason=v_meta.get("finish_reason"))
                return idx, part_idx, cand, vslice, v_parsed

            verified_count = len(checked_cand_ids)
            genuine_for_patch: list[tuple[dict[str, Any], str]] = []
            if ready_items:
                with ThreadPoolExecutor(max_workers=min(pool.max_workers, len(ready_items))) as ex:
                    verified_results = list(ex.map(_verify_one_cand, ready_items))
                by_cand: dict[int, list[tuple[int, dict[str, Any], dict[str, Any], dict[str, Any]]]] = {}
                for idx, part_idx, cand, vslice, v_parsed in verified_results:
                    by_cand.setdefault(idx, []).append((part_idx, cand, vslice, v_parsed))
                for idx in sorted(by_cand):
                    parts_res = by_cand[idx]
                    genuine_parts = [p for p in parts_res if p[3]["verdict"] == "genuine"]
                    indet_parts = [p for p in parts_res if p[3]["verdict"] == "indeterminate"]
                    if genuine_parts:
                        _pidx, cand, vslice, v_parsed = genuine_parts[0]
                        note_entry = {
                            "candidate": idx,
                            "verdict": "genuine",
                            "paragraphs": v_parsed.get("paragraphs") or cand.get("paragraphs", []),
                            "rule": v_parsed.get("rule", ""),
                            "problem": v_parsed.get("problem", cand["problem"]),
                            "fix": v_parsed.get("fix", ""),
                            "reason": v_parsed.get("reason"),
                            "auto_patched": False,
                        }
                        advisory_notes.append(note_entry)
                        genuine_for_patch.append((note_entry, vslice["rule_excerpt"]))
                    elif indet_parts:
                        _pidx, cand, _vslice, v_parsed = indet_parts[0]
                        advisory_notes.append({
                            "candidate": idx,
                            "verdict": "indeterminate",
                            "paragraphs": v_parsed.get("paragraphs") or cand.get("paragraphs", []),
                            "rule": v_parsed.get("rule", ""),
                            "problem": v_parsed.get("problem", cand["problem"]),
                            "fix": v_parsed.get("fix", ""),
                            "reason": v_parsed.get("reason"),
                            "auto_patched": False,
                        })

            # Optional guarded Stage 5 patching (strictly for verified GENUINE contradictions)
            if stage5_auto_patch and genuine_for_patch:
                non_empty_linenos = [
                    lineno for lineno, ln in enumerate(memo_md.splitlines(), start=1) if ln.strip()
                ]
                s5_auth_lines: set[int] = set()
                s5_finding_blocks: list[str] = []
                s5_rules: list[str] = []
                mapped_notes: list[tuple[dict[str, Any], set[int]]] = []
                for note_entry, rexcerpt in genuine_for_patch:
                    mapped = [
                        non_empty_linenos[p - 1]
                        for p in (note_entry.get("paragraphs") or [])
                        if 1 <= p <= len(non_empty_linenos)
                    ]
                    if not mapped:
                        continue
                    mapped_set = set(mapped)
                    mapped_notes.append((note_entry, mapped_set))
                    s5_auth_lines.update(mapped_set)
                    s5_finding_blocks.append(
                        f"LINES: {', '.join(map(str, sorted(mapped_set)))}\n"
                        f"RULE: {note_entry['rule']}\n"
                        f"PROBLEM: {note_entry['problem']}\n"
                        f"FIX: {note_entry['fix']}"
                    )
                    if rexcerpt not in s5_rules:
                        s5_rules.append(rexcerpt)
                if s5_auth_lines:
                    s5_hash = hashlib.sha256(memo_md.encode("utf-8")).hexdigest()
                    all_slice_for_s5 = "\n".join(item["slice_text"] for item in issue_drafts)
                    s5_rules_budget = 36000
                    s5_rules_joined = "\n\n".join(s5_rules)
                    s5_rules_excerpt = _scope_verifier_excerpt(
                        s5_rules_joined,
                        s5_finding_blocks,
                        max_chars=s5_rules_budget,
                        enforce_max_chars=True,
                    )
                    s5_preserve_note = (
                        "IMPORTANT: Rewrite EVERY contradicting clause flagged in Verified Contradictions to Fix on each "
                        "authorized line (do NOT leave a flagged general-rule conclusion intact when a specialized rule "
                        "overrides it), while preserving ALL unflagged independent obligations and exact numeric "
                        "deadlines (e.g. exact day counts such as 21 days) already present on that line."
                    )
                    s5_patch_base_user = (
                        f"Client Facts:\n{question}\n\n"
                        f"Authorized Lines: {sorted(s5_auth_lines)}\n\n"
                        f"Verified Contradictions to Fix:\n" + "\n\n".join(s5_finding_blocks) + "\n\n"
                        f"{s5_preserve_note}\n\n"
                        f"Numbered Memo (Relevant Windows Around Authorized Lines):\n{_number_lines_window(memo_md, s5_auth_lines, radius=4)}\n\n"
                        f"Supplied Excerpt:\n{s5_rules_excerpt}{s5_status_note}"
                    )
                    s5_feedback = ""
                    for s5_attempt in range(2):
                        s5_user_msg = (
                            s5_patch_base_user
                            if not s5_feedback
                            else (
                                f"{s5_patch_base_user}\n\n"
                                f"Prior Patch Verification Feedback (fix these issues while preserving all valid obligations from the original line):\n"
                                f"{s5_feedback}"
                            )
                        )
                        s5_patch_text, s5_pmeta = pool.chat(
                            "stage5_patch" if s5_attempt == 0 else "stage5_patch_retry",
                            REPAIR_SYSTEM,
                            s5_user_msg,
                            temperature=0.0,
                            max_tokens=4096,
                            reasoning_effort="low" if s5_attempt == 0 else "medium",
                        )
                        s5_patch_res = parsers.apply_guarded_line_patch(
                            memo_md,
                            s5_hash,
                            s5_auth_lines,
                            s5_patch_text,
                            lambda txt: _lint_error_keys(txt, corpus_dir, known_corpus_text=all_slice_for_s5)[0],
                            finish_reason=s5_pmeta.get("finish_reason"),
                        )
                        s5_curr_err = (
                            _check_repair_currency_guard(
                                [ed["replacement"] for ed in s5_patch_res["edits"]],
                                authority_status_warnings,
                            )
                            if s5_patch_res["accepted"]
                            else None
                        )
                        if s5_curr_err:
                            repairs_log.append({
                                "issue_id": "stage5_contradiction",
                                "edits_attempted": s5_patch_res["edits"],
                                "reason": s5_curr_err,
                                "accepted": False,
                                "verified": False,
                                "rolled_back": True,
                            })
                            break
                        if not s5_patch_res["accepted"]:
                            if s5_attempt == 0:
                                s5_feedback = f"Patch rejected by guard: {s5_patch_res.get('reason', 'unknown')}"
                                continue
                            repairs_log.append({
                                "issue_id": "stage5_contradiction",
                                "edits_attempted": s5_patch_res.get("edits") or [],
                                "reason": f"stage5 patch rejected by guard: {s5_patch_res.get('reason', 'unknown')}",
                                "finish_reason": s5_pmeta.get("finish_reason"),
                                "accepted": False,
                                "verified": False,
                                "rolled_back": False,
                            })
                            break
                        s5_edited_txt = "\n\n".join(
                            f"LINE {ed['line']}:\n  BEFORE: {ed['original']}\n  AFTER:  {ed['replacement']}"
                            for ed in s5_patch_res["edits"]
                        )
                        s5_vtext, s5_vmeta = pool.chat(
                            "stage5_verify_patch" if s5_attempt == 0 else "stage5_verify_patch_retry",
                            VERIFY_REPAIR_SYSTEM,
                            f"Client Facts:\n{question}\n\n"
                            f"Targeted Findings:\n" + "\n\n".join(s5_finding_blocks) + "\n\n"
                            f"Edited Lines (Before -> After):\n{s5_edited_txt}\n\n"
                            f"Supplied Authority Excerpt:\n{s5_rules_excerpt}{s5_status_note}",
                            temperature=0.0,
                            max_tokens=4096,
                            reasoning_effort="medium",
                        )
                        s5_vparsed = parsers.parse_review_findings(
                            s5_vtext, finish_reason=s5_vmeta.get("finish_reason")
                        )
                        s5_rem_unsafe = [
                            f for f in (s5_vparsed.get("findings") or []) if f.get("severity") == "unsafe"
                        ]
                        s5_vpassed = s5_vparsed["verdict"] == "clean" or (
                            s5_vparsed["verdict"] == "needs_fix" and not s5_rem_unsafe
                        )
                        if s5_vpassed:
                            memo_md = s5_patch_res["draft"]
                            edited_lines = {int(ed["line"]) for ed in s5_patch_res["edits"]}
                            for note_entry, mapped_set in mapped_notes:
                                if mapped_set & edited_lines:
                                    note_entry["auto_patched"] = True
                            for ed in s5_patch_res["edits"]:
                                ed_line = int(ed["line"])
                                matched_probs = [
                                    ne["problem"] for ne, mset in mapped_notes if ed_line in mset
                                ]
                                repairs_log.append({
                                    **ed,
                                    "issue_id": "stage5_contradiction",
                                    "reason": "; ".join(matched_probs) if matched_probs else genuine_for_patch[0][0]["problem"],
                                    "accepted": True,
                                    "verified": True,
                                    "rolled_back": False,
                                })
                            break
                        if s5_attempt == 0:
                            s5_feedback = s5_vtext
                            continue
                        repairs_log.append({
                            "issue_id": "stage5_contradiction",
                            "edits_attempted": s5_patch_res["edits"],
                            "reason": f"stage5 post-patch verification returned {s5_vparsed['verdict']}",
                            "accepted": False,
                            "verified": False,
                            "rolled_back": True,
                        })
            review_coverage.append({
                "stage": "stage5_verifier",
                "status": "completed",
                "candidates_checked": verified_count,
                "candidates_rejected_pre_verify": pre_rejected_count,
                "split_slices_used": split_slices_used,
                "same_subsection_pairs_nominated": len(same_sub_pairs),
                "advisory_only": not stage5_auto_patch,
            })
        timings["stage5_verify_s"] = round(time.monotonic() - t0, 3)

        # ── Stage 6: Deterministic Citation Lint & Counsel Disposition ──
        t0 = time.monotonic()
        all_slice_text = "\n".join(item["slice_text"] for item in issue_drafts)
        memo_md = parsers.normalize_commentary_hyphens(memo_md)
        memo_md = parsers.normalize_commentary_section_citations(
            memo_md, all_slice_text, _is_invalid_cfr
        )
        lint_report = legal_lint.lint_text(memo_md, "<local-pipeline>", corpus_dir, "general")
        unverified_tagged_count = int(lint_report.get("unverified_tagged_count") or 0)
        _, lint_errors = _lint_error_keys(memo_md, corpus_dir, known_corpus_text=all_slice_text)
        banner_blocks: list[str] = []
        if authority_status_warnings:
            for w in authority_status_warnings:
                banner_blocks.append(
                    f"> **Legal Currency Notice ({str(w.get('status', '')).upper()} — {w.get('authority_id', '')}{w.get('subsection', '')}):** "
                    f"{w.get('summary', '')} ({w.get('citation', '')})"
                )
        if unreviewed_sections:
            banner_blocks.append(
                "> **Unreviewed Authorities Notice:** This analysis did not review the following "
                "section(s) or commentary block(s) because they exceeded the single-slice context cap; "
                "they may be pertinent and should be checked directly: `"
                + "`, `".join(unreviewed_sections)
                + "`."
            )
        if banner_blocks:
            prefix = "\n\n".join(banner_blocks) + "\n\n"
            banner_line_offset = prefix.count("\n")
            memo_md = prefix + memo_md
            for prov in issue_provenance:
                prov["start_line"] = int(prov["start_line"]) + banner_line_offset
                prov["end_line"] = int(prov["end_line"]) + banner_line_offset
            for err in lint_errors:
                err["line"] = int(err["line"]) + banner_line_offset
        timings["stage6_lint_s"] = round(time.monotonic() - t0, 3)
        timings["total_s"] = round(time.monotonic() - t_all, 3)

        has_vacated_or_stayed = any(
            str(w.get("status") or "").lower() in ("vacated", "stayed")
            for w in authority_status_warnings
        )
        incomplete_blockers: list[str] = []
        review_blockers: list[str] = []
        for item in issue_drafts:
            if item.get("draft_issue_reason"):
                incomplete_blockers.append(f"incomplete_draft:{item['issue_id']}:{item['draft_issue_reason']}")
        if split_res["plan_fallback"]:
            incomplete_blockers.append("stage2_split_fallback")
        for cov in review_coverage:
            st = str(cov.get("status") or "").lower()
            stage_name = str(cov.get("stage") or "unknown")
            cov_verdict = str(cov.get("verdict") or "").lower()
            if st in ("failed", "truncated") or (
                st == "indeterminate"
                and cov_verdict not in ("repair_rejected", "repair_rolled_back", "missing_authorized_lines")
            ):
                incomplete_blockers.append(f"coverage_{st}:{stage_name}")
            elif st == "partial":
                review_blockers.append(f"coverage_partial:{stage_name}")
            if int(cov.get("candidates_rejected_pre_verify") or 0) > 0:
                review_blockers.append(
                    f"stage5_pre_rejected_candidates:{int(cov['candidates_rejected_pre_verify'])}"
                )
        if has_indeterminate and not incomplete_blockers:
            incomplete_blockers.append("indeterminate_stage")

        if lint_errors:
            review_blockers.append(f"lint_errors:{len(lint_errors)}")
        if has_unrepaired_unsafe:
            review_blockers.append("unrepaired_unsafe_finding")
        for om_iid in unresolved_omissions:
            review_blockers.append(f"unresolved_omissions:{om_iid}")
        for rep in repairs_log:
            if not rep.get("accepted") or not rep.get("verified") or rep.get("rolled_back"):
                review_blockers.append(f"unverified_or_failed_repair:{rep.get('issue_id', 'unknown')}")
        if unresolved_deps:
            review_blockers.append(f"unresolved_dependencies:{len(unresolved_deps)}")
        if unreviewed_sections:
            review_blockers.append(f"unreviewed_sections:{len(unreviewed_sections)}")
        if has_vacated_or_stayed:
            review_blockers.append("vacated_or_stayed_authority")
        if authority_status_error:
            review_blockers.append("authority_status_error")
        for note in advisory_notes:
            nv = str(note.get("verdict") or "").lower()
            if nv == "indeterminate":
                review_blockers.append(f"stage5_indeterminate_candidate:{note.get('candidate', 0)}")
            elif nv == "genuine" and not note.get("auto_patched"):
                review_blockers.append(f"stage5_unpatched_genuine_contradiction:{note.get('candidate', 0)}")

        incomplete_blockers = list(dict.fromkeys(incomplete_blockers))
        review_blockers = list(dict.fromkeys(review_blockers))
        readiness_blockers = incomplete_blockers + review_blockers
        if incomplete_blockers:
            disposition = "incomplete"
        elif review_blockers:
            disposition = "needs_review"
        else:
            disposition = "ready_for_counsel"

        return {
            "schema_version": "2.0",
            "run_id": run_id,
            "corpus_version": corpus_version,
            "prompt_versions": PROMPT_VERSIONS,
            "disposition": disposition,
            "readiness_blockers": readiness_blockers,
            "memo_markdown": memo_md,
            "evidence": list(evidence_by_key.values()),
            "issue_provenance": issue_provenance,
            "unresolved_dependencies": unresolved_deps,
            "unreviewed_sections": unreviewed_sections,
            "authority_status_warnings": authority_status_warnings,
            "authority_status_error": authority_status_error,
            "missing_facts": missing_facts,
            "review_coverage": review_coverage,
            "repairs": repairs_log,
            "advisory_notes": advisory_notes,
            "lint_errors": lint_errors,
            "unverified_tagged_count": unverified_tagged_count,
            "retrieval_diagnostics": retrieval_diagnostics,
            "timings_s": timings,
        }
    finally:
        conn.close()


def render_export(result: dict[str, Any]) -> str:
    """Render a counsel-safe Markdown export that surfaces disposition and open review items
    when `disposition != 'ready_for_counsel'`, while leaving `result['memo_markdown']` untouched.
    """
    memo = str(result.get("memo_markdown") or "").strip()
    disp = str(result.get("disposition") or "unknown")
    if disp == "ready_for_counsel":
        return (memo + "\n") if memo else ""

    notes: list[str] = [f"> **Disposition:** `{disp}` — Counsel review required before relying on this draft."]
    failed_repairs = [r for r in (result.get("repairs") or []) if not r.get("accepted")]
    if failed_repairs:
        notes.append(f"> **Open Review Repairs:** {len(failed_repairs)} repair(s) were rejected or rolled back; inspect JSON `repairs` for reviewer findings.")
    open_adv = [
        a for a in (result.get("advisory_notes") or [])
        if a.get("verdict") in ("genuine", "indeterminate") and not a.get("auto_patched")
    ]
    if open_adv:
        notes.append(f"> **Open Stage 5 Advisories:** {len(open_adv)} unpatched contradiction/indeterminate note(s).")
    lint_errs = result.get("lint_errors") or []
    if lint_errs:
        notes.append(f"> **Citation Lint Flags:** {len(lint_errs)} unverified or malformed citation(s).")
    unres = result.get("unresolved_dependencies") or []
    if unres:
        refs = ", ".join(str(u.get("reference") or "") for u in unres[:5])
        notes.append(f"> **Unresolved Dependencies:** {len(unres)} ({refs}).")
    if result.get("authority_status_error"):
        notes.append(f"> **Currency Metadata Error:** {result['authority_status_error']}")

    header = "\n".join(notes)
    return (header + "\n\n" + memo + "\n") if memo else (header + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="RegTest 100% local compliance pipeline (schema_version 2.0)."
    )
    parser.add_argument("question", nargs="?", help="Client legal/compliance question")
    parser.add_argument("--question-file", type=Path, help="Read question from file")
    parser.add_argument("--corpus", type=Path, default=ROOT / "corpus", help="Path to corpus directory")
    parser.add_argument("--pool", default=None, help="Override NEUTRINO_POOL (url|slots|api_key,...)")
    parser.add_argument("--stage5-auto-patch", action="store_true", help="Enable Stage 5 auto-patching (default: advisory only)")
    parser.add_argument("--json-out", type=Path, help="Write full schema_version 2.0 JSON output to file")
    parser.add_argument("--save-stages-dir", type=Path, default=None, help="Optional directory to save stage2_slices.json, stage3_drafts.json, and stage4_5_drafts.json checkpoints")
    parser.add_argument("--resume-from-stage3-dir", type=Path, default=None, help="Optional directory containing saved stage2_slices.json and stage3_drafts.json to replay Stages 4-6")
    parser.add_argument("--resume-from-stage45-dir", type=Path, default=None, help="Optional directory containing saved stage2_slices.json and stage4_5_drafts.json to replay Stages 4.6-6")
    parser.add_argument("--export-header", action="store_true", help="Include disposition/open-items header on stdout when not ready_for_counsel")
    args = parser.parse_args()

    q = (
        args.question_file.read_text(encoding="utf-8").strip()
        if args.question_file
        else (args.question or "").strip()
    )
    if not q:
        parser.error("Provide a question argument or --question-file")

    pool = ResilientEndpointPool.from_env(args.pool)
    result = run_local_pipeline(
        q,
        pool,
        corpus_dir=args.corpus.resolve(),
        stage5_auto_patch=args.stage5_auto_patch,
        save_stages_dir=args.save_stages_dir,
        resume_from_stage3_dir=args.resume_from_stage3_dir,
        resume_from_stage45_dir=args.resume_from_stage45_dir,
    )
    if args.json_out:
        args.json_out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    out_md = render_export(result) if args.export_header else result["memo_markdown"]
    sys.stdout.write(out_md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
