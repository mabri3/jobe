from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import prompt_test_providers  # noqa: E402
import prompt_test_tools  # noqa: E402

UI_DIR = ROOT / "ui"
DEFAULT_MODELS_YAML = ROOT / "evals" / "models.yaml"
DEFAULT_SESSIONS_DIR = ROOT / "drafts" / "prompt_test"
DEFAULT_STAGE_PRESETS_DIR = ROOT / "prompts" / "stages"
DEFAULT_PERSISTED_PATH = (
    Path.home() / ".config" / "regtest" / "prompt_test_endpoints.json"
)


def load_stage_presets(
    presets_dir: Path = DEFAULT_STAGE_PRESETS_DIR,
) -> List[Dict[str, Any]]:
    """Load ordered stage preset JSON files for the Prompt Test UI.

    Presets configure ONLY system_prompt and tools_enabled; they never
    override endpoint, model, effort, or sampling controls.
    """
    directory = Path(presets_dir)
    if not directory.exists() or not directory.is_dir():
        return []
    presets: List[Dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(
                "prompt_test: ignoring malformed stage preset %s: %s" % (path, exc),
                file=sys.stderr,
            )
            continue
        if not isinstance(data, dict) or not data.get("id") or not data.get("label"):
            continue
        presets.append(
            {
                "id": str(data["id"]),
                "label": str(data["label"]),
                "description": str(data.get("description") or ""),
                "system_prompt": str(data.get("system_prompt") or ""),
                "tools_enabled": list(data.get("tools_enabled") or []),
                "next_stage": data.get("next_stage"),
            }
        )
    return presets

# Default cap on model/tool rounds per turn. Prevents runaway tool loops
# (a model that keeps calling tools forever) without truncating legitimate
# multi-stage work; overridable per request via settings.max_rounds (1-100).
MAX_ROUNDS = 25
MAX_ROUNDS_MIN = 1
MAX_ROUNDS_MAX = 100
MAX_BODY_BYTES = 1024 * 1024
MAX_TIMEOUT = 900
MIN_TIMEOUT = 5

GATE_SUFFIX = (
    "GATE PROTOCOL: If you need information from the user or have finished a stage and must wait, "
    'stop generating and emit exactly one fenced block: ```need_input { "type": "need_input" or "stage_gate", '
    '"stage": "<stage name>", "questions": ["<question>", ...], "options": ["go_next", "redo", "skip"] } ```. '
    "Do not continue past the block. The user will reply in the chat; for a stage_gate they may answer "
    '"go next" to advance. Never embed questions in prose instead of the block.'
)


def _find_gate_block(text):
    """Locate the first ```need_input fenced block in `text`.

    Accepts both the multi-line form and the single-line form
    (```need_input { ... }```, emitted by some models). Scans for brace
    balance so nested objects/arrays in the JSON are handled.
    Returns (start, end, json_text) or None. `end` is just past the
    closing fence.
    """
    idx = text.find("```need_input")
    if idx < 0:
        return None
    brace = text.find("{", idx + len("```need_input"))
    if brace < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(brace, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = text.find("```", i + 1)
                if end < 0 or text[i + 1 : end].strip():
                    return None
                return (idx, end + 3, text[brace : i + 1])
    return None


_DEFAULT_GATE_OPTIONS = ["go_next", "redo", "skip"]
_GATE_ACTIONS = ("go_next", "redo", "skip", "answer")


def _now_iso() -> str:
    return (
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )


def _is_http_url(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        return urlparse(value.strip()).scheme in ("http", "https")
    except Exception:
        return False


def _normalize_base_url(style: str, url: str) -> str:
    try:
        return str(prompt_test_providers.normalize_base_url(style, url))
    except Exception:
        cleaned = str(url).strip().rstrip("/")
        if style == "anthropic" and cleaned.endswith("/v1"):
            cleaned = cleaned[:-3].rstrip("/")
        return cleaned


def _default_profile(style: str) -> Dict[str, Any]:
    try:
        return copy.deepcopy(prompt_test_providers.default_profile(style))
    except Exception:
        return {
            "style": style,
            "temperature_min": 0.0,
            "temperature_max": 2.0,
            "temperature_default": 0.7,
            "effort_levels": ["none", "off", "low", "medium", "high", "xhigh"],
            "effort_default": "medium",
            "effort_style": "reasoning_effort"
            if style != "anthropic"
            else "output_config",
            "max_tokens_default": 8192,
            "max_tokens_max": 65536,
            "supports_tools": True,
            "supports_streaming": True,
            "supports_system": True,
            "extra_params_allowed": ["top_p", "presence_penalty", "repeat_penalty"],
        }


def mask_endpoint(endpoint: Dict[str, Any]) -> Dict[str, Any]:
    api_key = endpoint.get("api_key") or ""
    masked = ("••••" + str(api_key)[-4:]) if api_key else ""
    return {
        "id": endpoint.get("id"),
        "name": endpoint.get("name"),
        "style": endpoint.get("style"),
        "base_url": endpoint.get("base_url"),
        "api_key": masked,
        "api_key_set": bool(api_key),
        "profile": copy.deepcopy(endpoint.get("profile") or {}),
        "models": copy.deepcopy(endpoint.get("models") or []),
        "discovered_at": endpoint.get("discovered_at"),
        "source": endpoint.get("source"),
        "timeout": endpoint.get("timeout", 300),
        "persist": bool(endpoint.get("persist", False)),
    }


class EndpointRegistry:
    """Thread-safe registry of seeded and browser-added endpoints."""

    def __init__(self, persisted_path: Optional[Path] = None) -> None:
        self.persisted_path = (
            Path(persisted_path)
            if persisted_path is not None
            else DEFAULT_PERSISTED_PATH
        )
        self._lock = threading.Lock()
        self._endpoints: Dict[str, Dict[str, Any]] = {}

    def add_seeded(
        self,
        *,
        id: str,
        name: str,
        style: str,
        base_url: str,
        api_key: Optional[str] = None,
        timeout: int = 900,
        profile: Optional[Dict[str, Any]] = None,
        source: str = "models.yaml",
    ) -> Dict[str, Any]:
        entry: Dict[str, Any] = {
            "id": id,
            "name": name,
            "style": style,
            "base_url": _normalize_base_url(style, base_url),
            "api_key": api_key or "",
            "profile": copy.deepcopy(profile)
            if profile is not None
            else _default_profile(style),
            "models": [],
            "discovered_at": None,
            "source": source,
            "timeout": timeout,
            "persist": False,
        }
        with self._lock:
            self._endpoints[id] = entry
        return entry

    def add(
        self,
        name: str,
        base_url: str,
        style: str = "openai",
        api_key: Optional[str] = None,
        persist: bool = False,
        profile: Optional[Dict[str, Any]] = None,
        timeout: int = 300,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("endpoint name is required")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url is required")
        if "timeout" in kwargs and kwargs["timeout"] is not None:
            timeout = kwargs["timeout"]
        if "persist" in kwargs:
            persist = bool(kwargs["persist"])
        entry_id = uuid.uuid4().hex[:12]
        entry: Dict[str, Any] = {
            "id": entry_id,
            "name": name.strip(),
            "style": style,
            "base_url": _normalize_base_url(style, base_url),
            "api_key": api_key or "",
            "profile": copy.deepcopy(profile)
            if profile is not None
            else _default_profile(style),
            "models": [],
            "discovered_at": None,
            "source": kwargs.get("source", "user"),
            "timeout": timeout,
            "persist": bool(persist),
        }
        with self._lock:
            for existing in self._endpoints.values():
                if existing.get("name") == entry["name"]:
                    raise ValueError("duplicate endpoint name: %s" % entry["name"])
            while entry_id in self._endpoints:
                entry_id = uuid.uuid4().hex[:12]
                entry["id"] = entry_id
            self._endpoints[entry_id] = entry
        return entry

    def get(self, endpoint_id: Optional[str]) -> Optional[Dict[str, Any]]:
        if not endpoint_id:
            return None
        with self._lock:
            return self._endpoints.get(endpoint_id)

    def list_masked(self) -> List[Dict[str, Any]]:
        with self._lock:
            snapshot = list(self._endpoints.values())
        return [mask_endpoint(ep) for ep in snapshot]

    def update(self, endpoint_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            entry = self._endpoints.get(endpoint_id)
            if entry is None:
                return None
            if "profile" in fields and fields["profile"] is not None:
                if not isinstance(fields["profile"], dict):
                    raise ValueError("profile must be an object")
                known = set((entry.get("profile") or {}).keys())
                if not known:
                    known = set(_default_profile(entry.get("style", "openai")).keys())
                unknown = sorted(set(fields["profile"].keys()) - known)
                if unknown:
                    raise ValueError("unknown profile keys: %s" % ", ".join(unknown))
            if (
                "name" in fields
                and fields["name"]
                and fields["name"] != entry.get("name")
            ):
                for other_id, other in self._endpoints.items():
                    if other_id != endpoint_id and other.get("name") == fields["name"]:
                        raise ValueError("duplicate endpoint name: %s" % fields["name"])
            if "api_key" in fields and fields["api_key"]:
                entry["api_key"] = fields["api_key"]
            if "base_url" in fields and fields["base_url"]:
                entry["base_url"] = _normalize_base_url(
                    entry.get("style", "openai"), fields["base_url"]
                )
            if "profile" in fields and isinstance(fields["profile"], dict):
                if not isinstance(entry.get("profile"), dict):
                    entry["profile"] = {}
                entry["profile"].update(copy.deepcopy(fields["profile"]))
            for key in (
                "name",
                "style",
                "timeout",
                "source",
                "models",
                "discovered_at",
                "persist",
            ):
                if key in fields:
                    entry[key] = fields[key]
            return entry

    def delete(self, endpoint_id: str) -> bool:
        with self._lock:
            entry = self._endpoints.pop(endpoint_id, None)
        if entry is None:
            return False
        if entry.get("persist") and entry.get("source") != "models.yaml":
            try:
                self.save_persisted()
            except Exception as exc:
                print(
                    "prompt_test: failed to save persisted endpoints: %s" % exc,
                    file=sys.stderr,
                )
        return True

    def load_persisted(self) -> int:
        path = self.persisted_path
        if not path.exists():
            return 0
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(
                "prompt_test: ignoring malformed persisted endpoints file: %s" % exc,
                file=sys.stderr,
            )
            return 0
        if isinstance(raw, dict):
            entries = raw.get("endpoints")
        elif isinstance(raw, list):
            entries = raw
        else:
            entries = None
        if not isinstance(entries, list):
            print(
                "prompt_test: ignoring malformed persisted endpoints file",
                file=sys.stderr,
            )
            return 0
        loaded = 0
        for entry in entries:
            try:
                if not isinstance(entry, dict):
                    continue
                name = entry.get("name")
                base_url = entry.get("base_url")
                if not name or not base_url:
                    continue
                style = entry.get("style") or "openai"
                profile = (
                    entry.get("profile")
                    if isinstance(entry.get("profile"), dict)
                    else _default_profile(style)
                )
                try:
                    timeout = int(entry.get("timeout", 300))
                except Exception:
                    timeout = 300
                candidate: Dict[str, Any] = {
                    "id": entry.get("id") or uuid.uuid4().hex[:12],
                    "name": name,
                    "style": style,
                    "base_url": _normalize_base_url(style, base_url),
                    "api_key": entry.get("api_key") or "",
                    "profile": copy.deepcopy(profile),
                    "models": [],
                    "discovered_at": None,
                    "source": entry.get("source") or "persisted",
                    "timeout": timeout,
                    "persist": True,
                }
                with self._lock:
                    if candidate["id"] in self._endpoints:
                        continue
                    if any(ep.get("name") == name for ep in self._endpoints.values()):
                        continue
                    self._endpoints[candidate["id"]] = candidate
                loaded += 1
            except Exception as exc:
                print(
                    "prompt_test: skipping malformed persisted endpoint entry: %s"
                    % exc,
                    file=sys.stderr,
                )
                continue
        return loaded

    def save_persisted(self) -> None:
        with self._lock:
            snapshot = [
                ep
                for ep in self._endpoints.values()
                if ep.get("persist") and ep.get("source") != "models.yaml"
            ]
        payload = {
            "endpoints": [
                {
                    "id": ep.get("id"),
                    "name": ep.get("name"),
                    "style": ep.get("style"),
                    "base_url": ep.get("base_url"),
                    "api_key": ep.get("api_key") or "",
                    "profile": ep.get("profile") or {},
                    "timeout": ep.get("timeout", 300),
                }
                for ep in snapshot
            ]
        }
        path = self.persisted_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass


def seed_registry(
    models_yaml: Path = DEFAULT_MODELS_YAML,
    persisted_path: Optional[Path] = None,
) -> EndpointRegistry:
    import local_pipeline  # lazy: keeps tests fast and avoids pool import cost

    registry = EndpointRegistry(persisted_path=persisted_path)
    yaml_arg = None
    if models_yaml is not None:
        try:
            if Path(models_yaml).exists():
                yaml_arg = Path(models_yaml)
        except Exception:
            yaml_arg = None
    try:
        pool = local_pipeline.ResilientEndpointPool.from_env(None, models_yaml=yaml_arg)
    except Exception as exc:
        print(
            "prompt_test: failed to seed endpoints from models.yaml: %s" % exc,
            file=sys.stderr,
        )
        registry.load_persisted()
        return registry
    for ep in getattr(pool, "endpoints", None) or []:
        try:
            if not isinstance(ep, dict) or not ep.get("name") or not ep.get("base_url"):
                continue
            registry.add_seeded(
                id="seed:%s" % ep["name"],
                name=ep["name"],
                style="openai",
                base_url=ep["base_url"],
                api_key=ep.get("api_key"),
                timeout=ep.get("timeout", 900),
                profile=prompt_test_providers.local_profile(),
                source="models.yaml",
            )
        except Exception as exc:
            print(
                "prompt_test: skipping malformed seeded endpoint: %s" % exc,
                file=sys.stderr,
            )
            continue
    registry.load_persisted()
    return registry


class SessionStore:
    def __init__(self, sessions_dir: Path) -> None:
        self.sessions_dir = Path(sessions_dir)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path_for(self, session_id: str) -> Optional[Path]:
        if (
            not session_id
            or "/" in session_id
            or "\\" in session_id
            or ".." in session_id
        ):
            return None
        return self.sessions_dir / ("%s.json" % session_id)

    def create(self) -> Dict[str, Any]:
        session: Dict[str, Any] = {
            "id": uuid.uuid4().hex[:8],
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "initial_prompt": "",
            "messages": [],
            "settings": {},
            "gates": [],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
        self.save(session)
        return session

    def load(self, session_id: Optional[str]) -> Optional[Dict[str, Any]]:
        if not session_id:
            return None
        path = self._path_for(session_id)
        if path is None or not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(
                "prompt_test: ignoring malformed session file %s: %s" % (path, exc),
                file=sys.stderr,
            )
            return None
        return data if isinstance(data, dict) else None

    def save(self, session: Dict[str, Any]) -> bool:
        try:
            session_id = session.get("id")
            path = self._path_for(str(session_id)) if session_id else None
            if path is None:
                return False
            with self._lock:
                session["updated_at"] = _now_iso()
                self.sessions_dir.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(
                    json.dumps(session, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                os.replace(tmp, path)
            return True
        except Exception as exc:
            print("prompt_test: failed to save session: %s" % exc, file=sys.stderr)
            return False

    def list_summaries(self) -> List[Dict[str, Any]]:
        try:
            files = sorted(
                self.sessions_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except Exception:
            return []
        summaries: List[Dict[str, Any]] = []
        for path in files:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                settings = data.get("settings") or {}
                summaries.append(
                    {
                        "id": data.get("id") or path.stem,
                        "created_at": data.get("created_at"),
                        "updated_at": data.get("updated_at"),
                        "initial_prompt": str(data.get("initial_prompt") or "")[:160],
                        "message_count": len(data.get("messages") or []),
                        "endpoint_id": settings.get("endpoint_id"),
                        "model": settings.get("model"),
                    }
                )
            except Exception:
                continue
        return summaries

    def delete(self, session_id: str) -> bool:
        path = self._path_for(session_id)
        if path is None or not path.exists():
            return False
        try:
            path.unlink()
            return True
        except Exception:
            return False


def extract_gate(text: Optional[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(text, str) or not text:
        return None
    found = _find_gate_block(text)
    if not found:
        return None
    try:
        parsed = json.loads(found[2])
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    if parsed.get("type") not in ("need_input", "stage_gate"):
        return None
    questions = parsed.get("questions")
    if not isinstance(questions, list) or not questions:
        return None
    if any(not isinstance(q, str) for q in questions):
        return None
    stage = parsed.get("stage")
    if stage is not None and not isinstance(stage, str):
        return None
    options = parsed.get("options")
    if options is None:
        options = list(_DEFAULT_GATE_OPTIONS)
    elif not isinstance(options, list) or any(not isinstance(o, str) for o in options):
        return None
    return {
        "type": parsed.get("type"),
        "stage": stage,
        "questions": list(questions),
        "options": list(options),
    }


def strip_gate_block(text: Optional[str]) -> str:
    if not isinstance(text, str):
        return ""
    found = _find_gate_block(text)
    if not found:
        return text.strip()
    return (text[: found[0]] + text[found[1] :]).strip()


def append_user_turn(
    session: Dict[str, Any], turn: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    if not isinstance(session, dict) or not isinstance(turn, dict):
        return None
    kind = turn.get("kind")
    messages = session.setdefault("messages", [])
    if kind == "initial":
        prompt = turn.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            return None
        session["initial_prompt"] = prompt
        message: Dict[str, Any] = {"role": "user", "content": prompt}
        messages.append(message)
        return message
    if kind == "followup":
        text = turn.get("text")
        if not isinstance(text, str) or not text:
            return None
        message = {"role": "user", "content": text}
        messages.append(message)
        return message
    if kind == "gate_reply":
        gate_id = turn.get("gate_id")
        action = turn.get("action")
        if action not in _GATE_ACTIONS or not gate_id:
            return None
        text_value = turn.get("text") or ""
        if not isinstance(text_value, str):
            return None
        gate = None
        for candidate in session.get("gates") or []:
            if isinstance(candidate, dict) and candidate.get("gate_id") == gate_id:
                gate = candidate
                break
        if gate is None or gate.get("status") != "open":
            return None
        stage = gate.get("stage")
        prefix = "[Gate reply: %s" % action
        if stage:
            prefix += " (stage: %s)" % stage
        prefix += "]"
        if action == "go_next":
            content = "%s Advance to the next stage." % prefix
        elif action == "skip":
            content = "%s Skip to the next stage." % prefix
        elif action == "redo":
            content = "%s Revise the previous stage more carefully." % prefix
            if text_value.strip():
                content += " %s" % text_value.strip()
        else:  # answer
            content = (
                ("%s %s" % (prefix, text_value.strip()))
                if text_value.strip()
                else prefix
            )
        gate["status"] = "answered"
        gate["reply"] = {"action": action, "text": text_value}
        message = {"role": "user", "content": content}
        messages.append(message)
        return message
    return None


def validate_settings(settings: Dict[str, Any], profile: Dict[str, Any]) -> None:
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    profile = profile or {}
    temperature = settings.get("temperature")
    if temperature is not None:
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
            raise ValueError("temperature must be a number")
        low = profile.get("temperature_min")
        high = profile.get("temperature_max")
        if low is not None and temperature < low:
            raise ValueError(
                "temperature %s outside allowed range [%s, %s]"
                % (temperature, low, high)
            )
        if high is not None and temperature > high:
            raise ValueError(
                "temperature %s outside allowed range [%s, %s]"
                % (temperature, low, high)
            )
    effort = settings.get("effort")
    if effort is not None:
        levels = profile.get("effort_levels")
        if levels and effort not in levels:
            raise ValueError("effort %r not in allowed levels: %s" % (effort, levels))
    max_tokens = settings.get("max_tokens")
    if max_tokens is not None:
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, (int, float)):
            raise ValueError("max_tokens must be a number")
        if max_tokens <= 0:
            raise ValueError("max_tokens must be greater than 0")
        max_allowed = profile.get("max_tokens_max")
        if max_allowed is not None and max_tokens > max_allowed:
            raise ValueError(
                "max_tokens %s exceeds maximum %s" % (max_tokens, max_allowed)
            )
    tools_enabled = settings.get("tools_enabled")
    if tools_enabled is not None:
        if not isinstance(tools_enabled, (list, tuple)):
            raise ValueError("tools_enabled must be a list")
        registry = getattr(prompt_test_tools, "TOOL_REGISTRY", {}) or {}
        for name in tools_enabled:
            if name not in registry:
                raise ValueError("unknown tool: %s" % name)
    max_rounds = settings.get("max_rounds")
    if max_rounds is not None:
        if isinstance(max_rounds, bool) or not isinstance(max_rounds, int):
            raise ValueError("max_rounds must be an integer")
        if max_rounds < MAX_ROUNDS_MIN or max_rounds > MAX_ROUNDS_MAX:
            raise ValueError(
                "max_rounds %s outside allowed range [%s, %s]"
                % (max_rounds, MAX_ROUNDS_MIN, MAX_ROUNDS_MAX)
            )
    timeout = settings.get("timeout")
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("timeout must be a number")
        if timeout < MIN_TIMEOUT or timeout > MAX_TIMEOUT:
            raise ValueError(
                "timeout %s outside allowed range [%s, %s]"
                % (timeout, MIN_TIMEOUT, MAX_TIMEOUT)
            )


def _system_content(settings: Dict[str, Any]) -> str:
    base = str(settings.get("system_prompt") or "").strip()
    if settings.get("gate_protocol"):
        if base:
            return base + "\n\n" + GATE_SUFFIX
        return GATE_SUFFIX
    return base


def _build_messages(
    settings: Dict[str, Any], session: Dict[str, Any]
) -> List[Dict[str, Any]]:
    messages: List[Dict[str, Any]] = []
    system_content = _system_content(settings)
    if system_content:
        messages.append({"role": "system", "content": system_content})
    messages.extend(copy.deepcopy(session.get("messages") or []))
    return messages


def _error_data(exc: Any, fallback_code: str = "upstream_error") -> Dict[str, Any]:
    code = getattr(exc, "code", None) or fallback_code
    message = getattr(exc, "message", None) or str(exc)
    return {"code": code, "message": message}


class PromptTestState:
    def __init__(
        self,
        registry: EndpointRegistry,
        sessions: SessionStore,
        aborts: Optional[Dict[str, threading.Event]] = None,
        tool_ctx: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.registry = registry
        self.sessions = sessions
        self.aborts: Dict[str, threading.Event] = aborts if aborts is not None else {}
        if tool_ctx is not None:
            self.tool_ctx = tool_ctx
        else:
            self.tool_ctx = {
                "corpus_dir": ROOT / "corpus",
                "db_path": ROOT / "corpus" / ".corpus_index.sqlite",
            }

    def ensure_abort_event(self, session_id: str) -> threading.Event:
        event = self.aborts.get(session_id)
        if event is None:
            event = threading.Event()
            self.aborts[session_id] = event
        return event


def run_chat(state: PromptTestState, req: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    if not isinstance(req, dict):
        yield {
            "event": "error",
            "data": {"code": "invalid_request", "message": "request must be an object"},
        }
        yield {"event": "done", "data": {"session_id": None}}
        return
    endpoint_id = req.get("endpoint_id")
    model = req.get("model")
    settings = req.get("settings") or {}
    if not isinstance(settings, dict):
        settings = {}
    turn = req.get("turn") or {}
    if not isinstance(turn, dict):
        turn = {}
    endpoint = state.registry.get(endpoint_id) if endpoint_id else None
    if endpoint is None:
        yield {
            "event": "error",
            "data": {
                "code": "endpoint_not_found",
                "message": "unknown endpoint: %s" % endpoint_id,
            },
        }
        yield {"event": "done", "data": {"session_id": req.get("session_id")}}
        return
    session_id = req.get("session_id")
    session: Optional[Dict[str, Any]] = None
    if session_id:
        session = state.sessions.load(session_id)
        if session is None:
            yield {
                "event": "error",
                "data": {
                    "code": "session_not_found",
                    "message": "unknown session: %s" % session_id,
                },
            }
            yield {"event": "done", "data": {"session_id": session_id}}
            return
    elif turn.get("kind") != "initial":
        yield {
            "event": "error",
            "data": {"code": "session_not_found", "message": "session_id is required"},
        }
        yield {"event": "done", "data": {"session_id": None}}
        return
    else:
        session = state.sessions.create()
    try:
        validate_settings(settings, endpoint.get("profile") or {})
    except ValueError as exc:
        yield {
            "event": "error",
            "data": {"code": "invalid_settings", "message": str(exc)},
        }
        yield {"event": "done", "data": {"session_id": session["id"]}}
        return
    stored_settings = dict(settings)
    stored_settings["endpoint_id"] = endpoint_id
    stored_settings["model"] = model
    if not stored_settings.get("timeout"):
        stored_settings["timeout"] = 300
    session["settings"] = stored_settings
    if append_user_turn(session, turn) is None:
        code = "gate_not_open" if turn.get("kind") == "gate_reply" else "invalid_turn"
        yield {
            "event": "error",
            "data": {"code": code, "message": "invalid turn: %s" % turn.get("kind")},
        }
        yield {"event": "done", "data": {"session_id": session["id"]}}
        return
    abort_event: Optional[threading.Event] = None
    if isinstance(getattr(state, "aborts", None), dict):
        abort_event = state.aborts.get(session["id"])
        if abort_event is None:
            abort_event = threading.Event()
            state.aborts[session["id"]] = abort_event
        abort_event.clear()
    state.sessions.save(session)
    yield {
        "event": "start",
        "data": {
            "session_id": session["id"],
            "endpoint": endpoint.get("name"),
            "model": model,
        },
    }
    tools: List[Dict[str, Any]] = []
    profile = endpoint.get("profile") or {}
    if profile.get("supports_tools") is not False:
        tools_enabled = settings.get("tools_enabled") or []
        if tools_enabled:
            try:
                tools = list(
                    prompt_test_tools.get_tool_definitions(list(tools_enabled))
                )
            except Exception as exc:
                print(
                    "prompt_test: failed to get tool definitions: %s" % exc,
                    file=sys.stderr,
                )
                tools = []
    try:
        timeout = int(stored_settings.get("timeout", 300))
    except Exception:
        timeout = 300
    call_settings = dict(settings)
    call_settings["model"] = model
    call_settings["timeout"] = timeout
    try:
        max_rounds = int(settings.get("max_rounds") or MAX_ROUNDS)
    except (TypeError, ValueError):
        max_rounds = MAX_ROUNDS
    run_tool_ctx = dict(state.tool_ctx)
    run_tool_ctx["sent_definition_ids"] = set()
    for _round_no in range(1, max_rounds + 1):
        if abort_event is not None and abort_event.is_set():
            state.sessions.save(session)
            yield {
                "event": "done",
                "data": {"session_id": session["id"], "aborted": True},
            }
            return
        round_start = time.monotonic()
        result: Optional[Dict[str, Any]] = None
        try:
            upstream = prompt_test_providers.chat_stream(
                endpoint,
                call_settings,
                _build_messages(settings, session),
                tools,
                timeout=timeout,
            )
            for upstream_event in upstream:
                if not isinstance(upstream_event, dict):
                    continue
                if upstream_event.get("type") == "text_delta":
                    yield {
                        "event": "text_delta",
                        "data": {"text": upstream_event.get("text") or ""},
                    }
                elif upstream_event.get("type") == "result":
                    result = upstream_event.get("result") or {}
        except prompt_test_providers.ProviderError as exc:
            yield {"event": "error", "data": _error_data(exc)}
            yield {"event": "done", "data": {"session_id": session["id"]}}
            return
        except Exception as exc:
            yield {"event": "error", "data": _error_data(exc)}
            yield {"event": "done", "data": {"session_id": session["id"]}}
            return
        if result is None:
            yield {
                "event": "error",
                "data": {
                    "code": "upstream_malformed",
                    "message": "no result from provider",
                },
            }
            yield {"event": "done", "data": {"session_id": session["id"]}}
            return
        text = result.get("text") or ""
        tool_calls = result.get("tool_calls") or []
        finish_reason = result.get("finish_reason")
        usage = result.get("usage") or {}
        assistant_msg: Dict[str, Any] = {"role": "assistant", "content": text}
        if tool_calls:
            assistant_msg["tool_calls"] = tool_calls
        session.setdefault("messages", []).append(assistant_msg)
        if not tool_calls:
            gate = extract_gate(text)
            if gate is not None:
                assistant_msg["content"] = strip_gate_block(text)
                gates = session.setdefault("gates", [])
                gate_id = "g%d" % (len(gates) + 1)
                gates.append(
                    {
                        "gate_id": gate_id,
                        "status": "open",
                        "type": gate.get("type"),
                        "stage": gate.get("stage"),
                        "questions": gate.get("questions"),
                        "options": gate.get("options") or list(_DEFAULT_GATE_OPTIONS),
                        "reply": None,
                    }
                )
                state.sessions.save(session)
                yield {
                    "event": "gate",
                    "data": {
                        "gate_id": gate_id,
                        "type": gate.get("type"),
                        "stage": gate.get("stage"),
                        "questions": gate.get("questions"),
                        "options": gate.get("options") or list(_DEFAULT_GATE_OPTIONS),
                    },
                }
                yield {
                    "event": "done",
                    "data": {"session_id": session["id"], "gate_id": gate_id},
                }
                return
        if not tool_calls:
            prompt_tokens = (
                usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0
            )
            completion_tokens = (
                usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
            )
            total_tokens = usage.get("total_tokens")
            if total_tokens is None:
                total_tokens = prompt_tokens + completion_tokens
            accumulated = session.setdefault(
                "usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            )
            accumulated["prompt_tokens"] = (
                accumulated.get("prompt_tokens") or 0
            ) + prompt_tokens
            accumulated["completion_tokens"] = (
                accumulated.get("completion_tokens") or 0
            ) + completion_tokens
            accumulated["total_tokens"] = (
                accumulated.get("total_tokens") or 0
            ) + total_tokens
            state.sessions.save(session)
            yield {
                "event": "usage",
                "data": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                    "elapsed_s": round(time.monotonic() - round_start, 3),
                    "finish_reason": finish_reason,
                },
            }
            yield {"event": "done", "data": {"session_id": session["id"]}}
            return
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            call_id = call.get("id")
            name = call.get("name")
            arguments = call.get("arguments") or {}
            yield {
                "event": "tool_call",
                "data": {"id": call_id, "name": name, "arguments": arguments},
            }
            try:
                outcome = prompt_test_tools.execute_tool(
                    name, arguments, run_tool_ctx
                )
            except Exception as exc:
                outcome = {
                    "status": "error",
                    "payload": json.dumps(
                        {"error": "%s: %s" % (type(exc).__name__, exc)}
                    ),
                    "elapsed_ms": 0.0,
                    "truncated": False,
                }
            if not isinstance(outcome, dict):
                outcome = {
                    "status": "error",
                    "payload": str(outcome),
                    "elapsed_ms": 0.0,
                    "truncated": False,
                }
            payload = outcome.get("payload", "") or ""
            session.setdefault("messages", []).append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": payload,
                }
            )
            yield {
                "event": "tool_result",
                "data": {
                    "id": call_id,
                    "name": name,
                    "status": outcome.get("status", "error"),
                    "elapsed_ms": outcome.get("elapsed_ms", 0.0),
                    "truncated": bool(outcome.get("truncated", False)),
                    "preview": str(payload)[:200],
                },
            }
            state.sessions.save(session)
    state.sessions.save(session)
    yield {
        "event": "error",
        "data": {
            "code": "max_rounds",
            "message": "Tool loop exceeded %d rounds" % max_rounds,
        },
    }
    yield {"event": "done", "data": {"session_id": session["id"]}}


def make_handler(state: PromptTestState) -> type:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _send_html(self, path: Path) -> None:
            if path.exists():
                body = path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            if path.name == "prompt_test.html":
                body = (
                    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
                    "<title>Prompt Test</title></head><body><h1>Prompt Test</h1>"
                    "<p>UI file not installed yet.</p></body></html>"
                ).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            self.send_error(HTTPStatus.NOT_FOUND, "UI file not found")

        def _json_body(self) -> Tuple[Optional[Dict[str, Any]], bool]:
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                self._send_json(
                    {"error": "Invalid Content-Length"}, HTTPStatus.BAD_REQUEST
                )
                return None, False
            if length < 0:
                self._send_json(
                    {"error": "Invalid Content-Length"}, HTTPStatus.BAD_REQUEST
                )
                return None, False
            if length > MAX_BODY_BYTES:
                self._send_json(
                    {"error": "Request body too large"},
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
                return None, False
            if length == 0:
                return {}, True
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                self._send_json({"error": "Invalid JSON body"}, HTTPStatus.BAD_REQUEST)
                return None, False
            if not isinstance(payload, dict):
                self._send_json({"error": "Invalid JSON body"}, HTTPStatus.BAD_REQUEST)
                return None, False
            return payload, True

        def _send_sse(self, event_type: str, data: Dict[str, Any]) -> None:
            line = "event: %s\ndata: %s\n\n" % (
                event_type,
                json.dumps(data, ensure_ascii=False),
            )
            self.wfile.write(line.encode("utf-8"))
            self.wfile.flush()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send_html(UI_DIR / "prompt_test.html")
                return
            if path == "/api/endpoints":
                self._send_json({"endpoints": state.registry.list_masked()})
                return
            if path == "/api/stage-presets":
                self._send_json({"presets": load_stage_presets()})
                return
            if path.startswith("/api/endpoints/") and path.endswith("/discover"):
                endpoint_id = unquote(
                    path[len("/api/endpoints/") : -len("/discover")].strip("/")
                )
                endpoint = state.registry.get(endpoint_id)
                if endpoint is None:
                    self._send_json(
                        {"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND
                    )
                    return
                query = parse_qs(parsed.query)
                force = query.get("force", [""])[0] in ("1", "true", "True")
                try:
                    result = prompt_test_providers.discover(endpoint, force=force)
                except prompt_test_providers.ProviderError as exc:
                    self._send_json(
                        {
                            "error": "discovery_failed",
                            "message": getattr(exc, "message", None) or str(exc),
                        },
                        HTTPStatus.BAD_GATEWAY,
                    )
                    return
                except Exception as exc:
                    self._send_json(
                        {"error": "discovery_failed", "message": str(exc)},
                        HTTPStatus.BAD_GATEWAY,
                    )
                    return
                self._send_json(
                    {
                        "endpoint_id": endpoint_id,
                        "models": result.get("models"),
                        "profile": result.get("profile"),
                        "discovered_at": result.get("discovered_at"),
                        "stale": result.get("stale", False),
                    }
                )
                return
            if path == "/api/sessions":
                self._send_json({"sessions": state.sessions.list_summaries()})
                return
            if path.startswith("/api/sessions/"):
                session_id = unquote(path[len("/api/sessions/") :].strip("/"))
                if not session_id or "/" in session_id:
                    self._send_json(
                        {"error": "Session not found"}, HTTPStatus.NOT_FOUND
                    )
                    return
                session = state.sessions.load(session_id)
                if session is None:
                    self._send_json(
                        {"error": "Session not found"}, HTTPStatus.NOT_FOUND
                    )
                    return
                self._send_json(session)
                return
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/endpoints":
                payload, ok = self._json_body()
                if not ok or payload is None:
                    return
                name = str(payload.get("name") or "").strip()
                base_url = str(payload.get("base_url") or "").strip()
                style = payload.get("style") or "openai"
                if not name or not base_url:
                    self._send_json(
                        {"error": "name and base_url are required"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                if style not in ("openai", "anthropic"):
                    self._send_json(
                        {"error": "style must be openai or anthropic"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                if not _is_http_url(base_url):
                    self._send_json(
                        {"error": "base_url must be an http(s) URL"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    endpoint = state.registry.add(
                        name=name,
                        base_url=base_url,
                        style=style,
                        api_key=payload.get("api_key") or "",
                        persist=bool(payload.get("persist", False)),
                        profile=payload.get("profile"),
                        timeout=payload.get("timeout", 300),
                    )
                except ValueError as exc:
                    status = (
                        HTTPStatus.CONFLICT
                        if "duplicate" in str(exc).lower()
                        else HTTPStatus.BAD_REQUEST
                    )
                    self._send_json({"error": str(exc), "message": str(exc)}, status)
                    return
                if endpoint.get("persist"):
                    try:
                        state.registry.save_persisted()
                    except Exception as exc:
                        print(
                            "prompt_test: failed to save persisted endpoints: %s" % exc,
                            file=sys.stderr,
                        )
                self._send_json(mask_endpoint(endpoint), HTTPStatus.CREATED)
                return
            if path == "/api/sessions":
                _payload, ok = self._json_body()
                if not ok:
                    return
                self._send_json(state.sessions.create(), HTTPStatus.CREATED)
                return
            if path == "/api/chat/stream":
                self._handle_chat_stream()
                return
            if path.startswith("/api/chat/") and path.endswith("/abort"):
                session_id = unquote(
                    path[len("/api/chat/") : -len("/abort")].strip("/")
                )
                if session_id:
                    state.ensure_abort_event(session_id).set()
                self._send_json({"aborted": True, "session_id": session_id})
                return
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not path.startswith("/api/endpoints/"):
                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                return
            endpoint_id = unquote(path[len("/api/endpoints/") :].strip("/"))
            if (
                not endpoint_id
                or "/" in endpoint_id
                or state.registry.get(endpoint_id) is None
            ):
                self._send_json({"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
                return
            payload, ok = self._json_body()
            if not ok or payload is None:
                return
            if (
                "base_url" in payload
                and payload.get("base_url")
                and not _is_http_url(payload["base_url"])
            ):
                self._send_json(
                    {"error": "base_url must be an http(s) URL"}, HTTPStatus.BAD_REQUEST
                )
                return
            if (
                "profile" in payload
                and payload.get("profile") is not None
                and not isinstance(payload["profile"], dict)
            ):
                self._send_json(
                    {"error": "profile must be an object"}, HTTPStatus.BAD_REQUEST
                )
                return
            fields: Dict[str, Any] = {}
            for key in ("base_url", "api_key", "profile", "name", "style", "timeout"):
                if key in payload:
                    fields[key] = payload[key]
            try:
                updated = state.registry.update(endpoint_id, **fields)
            except ValueError as exc:
                self._send_json(
                    {"error": str(exc), "message": str(exc)}, HTTPStatus.BAD_REQUEST
                )
                return
            if updated is None:
                self._send_json({"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
                return
            if updated.get("persist"):
                try:
                    state.registry.save_persisted()
                except Exception as exc:
                    print(
                        "prompt_test: failed to save persisted endpoints: %s" % exc,
                        file=sys.stderr,
                    )
            self._send_json(mask_endpoint(updated))

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/endpoints/"):
                endpoint_id = unquote(path[len("/api/endpoints/") :].strip("/"))
                if (
                    endpoint_id
                    and "/" not in endpoint_id
                    and state.registry.delete(endpoint_id)
                ):
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.end_headers()
                else:
                    self._send_json(
                        {"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND
                    )
                return
            if path.startswith("/api/sessions/"):
                session_id = unquote(path[len("/api/sessions/") :].strip("/"))
                if (
                    session_id
                    and "/" not in session_id
                    and state.sessions.delete(session_id)
                ):
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.end_headers()
                else:
                    self._send_json(
                        {"error": "Session not found"}, HTTPStatus.NOT_FOUND
                    )
                return
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_PUT(self) -> None:
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def _handle_chat_stream(self) -> None:
            payload, ok = self._json_body()
            if not ok or payload is None:
                return
            endpoint_id = payload.get("endpoint_id")
            endpoint = state.registry.get(endpoint_id) if endpoint_id else None
            if endpoint is None:
                self._send_json({"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
                return
            session_id = payload.get("session_id")
            if session_id:
                if state.sessions.load(session_id) is None:
                    self._send_json(
                        {"error": "Session not found"}, HTTPStatus.NOT_FOUND
                    )
                    return
            turn = payload.get("turn") or {}
            if not isinstance(turn, dict):
                self._send_json(
                    {"error": "turn must be an object"}, HTTPStatus.BAD_REQUEST
                )
                return
            if not session_id and turn.get("kind") in ("followup", "gate_reply"):
                self._send_json(
                    {"error": "session_id is required"}, HTTPStatus.BAD_REQUEST
                )
                return
            settings = payload.get("settings") or {}
            if not isinstance(settings, dict):
                self._send_json(
                    {"error": "settings must be an object"}, HTTPStatus.BAD_REQUEST
                )
                return
            if not payload.get("model"):
                self._send_json({"error": "model is required"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                validate_settings(settings, endpoint.get("profile") or {})
            except ValueError as exc:
                self._send_json(
                    {"error": str(exc), "message": str(exc)}, HTTPStatus.BAD_REQUEST
                )
                return
            kind = turn.get("kind")
            if kind == "initial":
                if not turn.get("prompt"):
                    self._send_json(
                        {"error": "initial turn requires prompt"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
            elif kind == "followup":
                if not turn.get("text"):
                    self._send_json(
                        {"error": "followup turn requires text"}, HTTPStatus.BAD_REQUEST
                    )
                    return
            elif kind == "gate_reply":
                if not turn.get("gate_id") or turn.get("action") not in _GATE_ACTIONS:
                    self._send_json(
                        {"error": "gate_reply requires gate_id and a valid action"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                existing = state.sessions.load(session_id) if session_id else None
                gate = None
                if existing:
                    for candidate in existing.get("gates") or []:
                        if isinstance(candidate, dict) and candidate.get(
                            "gate_id"
                        ) == turn.get("gate_id"):
                            gate = candidate
                            break
                if gate is None or gate.get("status") != "open":
                    self._send_json(
                        {"error": "gate_not_open", "message": "gate is not open"},
                        HTTPStatus.CONFLICT,
                    )
                    return
            else:
                self._send_json(
                    {"error": "unknown turn kind: %s" % kind}, HTTPStatus.BAD_REQUEST
                )
                return
            # SSE has no Content-Length, so an HTTP/1.1 keep-alive request
            # would otherwise leave the handler waiting for the next request
            # and the client waiting for EOF. Force the connection to close.
            self.close_connection = True
            self.send_response(HTTPStatus.OK)
            self.send_header("Connection", "close")
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                for event in run_chat(state, payload):
                    self._send_sse(
                        event.get("event", "message"), event.get("data") or {}
                    )
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                try:
                    self._send_sse(
                        "error", {"code": "upstream_error", "message": str(exc)}
                    )
                    self._send_sse("done", {"session_id": session_id})
                except (BrokenPipeError, ConnectionResetError):
                    pass

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Prompt Test local server")
    parser.add_argument(
        "--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)"
    )
    parser.add_argument(
        "--port", type=int, default=8788, help="Bind port (default: 8788)"
    )
    parser.add_argument(
        "--models-config",
        type=Path,
        default=DEFAULT_MODELS_YAML,
        help="Path to models.yaml",
    )
    parser.add_argument(
        "--sessions-dir",
        type=Path,
        default=DEFAULT_SESSIONS_DIR,
        help="Directory for saved sessions",
    )
    args = parser.parse_args()
    registry = seed_registry(models_yaml=args.models_config)
    sessions = SessionStore(args.sessions_dir.resolve())
    state = PromptTestState(registry, sessions)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    endpoints = registry.list_masked()
    print(
        "Prompt Test running at http://%s:%d\n  Endpoints: %s"
        % (
            args.host,
            args.port,
            ", ".join(str(e.get("name")) for e in endpoints) or "none",
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Prompt Test.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
