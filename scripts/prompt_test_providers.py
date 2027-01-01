from __future__ import annotations

import inspect
import json
import socket
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Dict, Iterator, List, Optional

EFFORT_BUDGETS = {
    "low": 1024,
    "medium": 4096,
    "high": 16384,
    "xhigh": 32000,
    "max": 64000,
}

_CACHE_TTL_SECONDS = 300
_INF = float("inf")


class ProviderError(Exception):
    """Normalized upstream failure. Never includes API keys."""

    def __init__(
        self, code: str, status: Optional[int] = None, message: str = ""
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(value) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _is_fresh(discovered_at) -> bool:
    parsed = _parse_iso(discovered_at)
    if parsed is None:
        return False
    age = (datetime.now(timezone.utc) - parsed).total_seconds()
    return 0 <= age < _CACHE_TTL_SECONDS


def _safe_json(text) -> dict:
    if isinstance(text, dict):
        return text
    if not isinstance(text, str) or not text.strip():
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _openai_usage(usage) -> dict:
    if not isinstance(usage, dict):
        return {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    return {
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "total_tokens": usage.get("total_tokens"),
    }


def _anthropic_usage(usage) -> dict:
    if not isinstance(usage, dict):
        return {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    prompt = usage.get("input_tokens")
    completion = usage.get("output_tokens")
    present = [v for v in (prompt, completion) if isinstance(v, (int, float))]
    total = sum(present) if present else None
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }


def _truncate_body(text: str, limit: int = 500) -> str:
    if not isinstance(text, str):
        text = str(text)
    return text[:limit]


def _is_timeout_reason(reason) -> bool:
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return True
    return "timed out" in str(reason).lower() or "timeout" in str(reason).lower()


def _invoke_opener(opener, request, timeout):
    # urllib.request.urlopen accepts timeout=; simple test doubles may not.
    # Inspect once so a double with only (request) is called correctly, while
    # a double that accepts timeout receives it.
    try:
        params = inspect.signature(opener).parameters
        accepts_timeout = "timeout" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts_timeout = True
    if accepts_timeout:
        return opener(request, timeout=timeout)
    return opener(request)


def _error_from_http_error(exc: urllib.error.HTTPError) -> ProviderError:
    body = ""
    try:
        raw = exc.read()
        if isinstance(raw, bytes):
            body = raw.decode("utf-8", errors="replace")
        elif isinstance(raw, str):
            body = raw
    except Exception:
        body = ""
    message = _truncate_body(body) or ("HTTP %s" % getattr(exc, "code", "error"))
    return ProviderError("upstream_http", getattr(exc, "code", None), message)


def _error_from_url_error(exc: urllib.error.URLError) -> ProviderError:
    reason = getattr(exc, "reason", exc)
    if _is_timeout_reason(reason):
        return ProviderError("upstream_timeout", None, "upstream request timed out")
    return ProviderError("upstream_http", None, _truncate_body(str(reason)))


def _open_request(request, opener, timeout):
    try:
        response = _invoke_opener(opener, request, timeout)
    except urllib.error.HTTPError as exc:
        raise _error_from_http_error(exc)
    except (socket.timeout, TimeoutError):
        raise ProviderError("upstream_timeout", None, "upstream request timed out")
    except urllib.error.URLError as exc:
        raise _error_from_url_error(exc)
    except OSError as exc:
        if _is_timeout_reason(exc):
            raise ProviderError("upstream_timeout", None, "upstream request timed out")
        raise ProviderError("upstream_http", None, _truncate_body(str(exc)))
    status = None
    getcode = getattr(response, "getcode", None)
    if callable(getcode):
        try:
            status = getcode()
        except Exception:
            status = None
    if status is None:
        status = getattr(response, "status", None)
    if isinstance(status, int) and not (200 <= status < 300):
        body = ""
        try:
            raw = response.read()
            if isinstance(raw, bytes):
                body = raw.decode("utf-8", errors="replace")
            elif isinstance(raw, str):
                body = raw
        except Exception:
            body = ""
        raise ProviderError(
            "upstream_http", status, _truncate_body(body) or ("HTTP %s" % status)
        )
    return response


def _read_body_text(response) -> str:
    read = getattr(response, "read", None)
    if callable(read):
        raw = read()
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace")
        if isinstance(raw, str):
            return raw
        if raw is None:
            return ""
        return str(raw)
    parts: List[str] = []
    for item in response:
        if isinstance(item, bytes):
            parts.append(item.decode("utf-8", errors="replace"))
        else:
            parts.append(str(item))
    return "".join(parts)


def _parse_json_body(text: str, status: Optional[int] = None) -> dict:
    try:
        parsed = json.loads(text)
    except ValueError:
        raise ProviderError("upstream_malformed", status, "malformed JSON response")
    if not isinstance(parsed, dict):
        raise ProviderError("upstream_malformed", status, "malformed JSON response")
    return parsed


def http_get_json(url, headers, opener=None, timeout=15) -> dict:
    if opener is None:
        opener = urllib.request.urlopen
    request = urllib.request.Request(url, headers=dict(headers or {}), method="GET")
    response = _open_request(request, opener, timeout)
    return _parse_json_body(
        _read_body_text(response), getattr(response, "status", None)
    )


def http_post_json(url, payload, headers, opener=None, timeout=300) -> dict:
    if opener is None:
        opener = urllib.request.urlopen
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers=dict(headers or {}), method="POST"
    )
    response = _open_request(request, opener, timeout)
    return _parse_json_body(
        _read_body_text(response), getattr(response, "status", None)
    )


def auth_headers(endpoint) -> dict:
    style = (endpoint or {}).get("style") or "openai"
    api_key = (endpoint or {}).get("api_key")
    if style == "anthropic":
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if api_key:
            headers["x-api-key"] = api_key
        return headers
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer %s" % api_key
    return headers


def normalize_base_url(style, base_url) -> str:
    if not isinstance(base_url, str):
        return ""
    cleaned = base_url.strip().rstrip("/")
    if style == "anthropic":
        if cleaned == "/v1":
            return ""
        if cleaned.endswith("/v1"):
            cleaned = cleaned[:-3].rstrip("/")
    return cleaned


def default_profile(style) -> dict:
    if style == "anthropic":
        effort_style = "output_config"
    else:
        effort_style = "reasoning_effort"
    return {
        "style": style or "openai",
        "temperature_min": 0.0,
        "temperature_max": 2.0,
        "temperature_default": 0.7,
        "effort_levels": ["none", "off", "low", "medium", "high", "xhigh"],
        "effort_default": "medium",
        "effort_style": effort_style,
        "max_tokens_default": 8192,
        "max_tokens_max": 65536,
        "supports_tools": True,
        "supports_streaming": True,
        "supports_system": True,
        "extra_params_allowed": ["top_p", "presence_penalty", "repeat_penalty"],
    }


def local_profile() -> dict:
    profile = default_profile("openai")
    profile["temperature_default"] = 0.0
    return profile


def _is_anthropic_profile(profile) -> bool:
    if not isinstance(profile, dict):
        return False
    if profile.get("style") == "anthropic":
        return True
    return profile.get("effort_style") in ("output_config", "thinking_budget")


def merge_discovered_profile(profile, models) -> dict:
    if not isinstance(profile, dict):
        return profile
    result = dict(profile)
    if isinstance(result.get("effort_levels"), list):
        result["effort_levels"] = list(result["effort_levels"])
    if not _is_anthropic_profile(result):
        return result
    reported: List[str] = []
    for model in models or []:
        if not isinstance(model, dict):
            continue
        capabilities = model.get("capabilities")
        if not isinstance(capabilities, dict):
            continue
        effort = capabilities.get("effort")
        if isinstance(effort, (list, tuple)):
            for level in effort:
                if isinstance(level, str) and level and level not in reported:
                    reported.append(level)
        elif isinstance(effort, str) and effort and effort not in reported:
            reported.append(effort)
    if reported and isinstance(result.get("effort_levels"), list):
        result["effort_levels"] = [e for e in result["effort_levels"] if e in reported]
        # Provider-reported levels become the source of truth for the
        # default too: prefer "medium", else the first reported level.
        if result["effort_levels"]:
            result["effort_default"] = (
                "medium"
                if "medium" in result["effort_levels"]
                else result["effort_levels"][0]
            )
    if result.get("max_tokens_max") is None:
        for model in models or []:
            if not isinstance(model, dict):
                continue
            max_tokens = model.get("max_tokens")
            if (
                isinstance(max_tokens, (int, float))
                and not isinstance(max_tokens, bool)
                and max_tokens > 0
            ):
                result["max_tokens_max"] = max_tokens
                break
    return result


def discover(endpoint, *, force=False, opener=None, timeout=15) -> dict:
    if opener is None:
        opener = urllib.request.urlopen
    style = endpoint.get("style") or "openai"
    discovered_at = endpoint.get("discovered_at")
    if (
        not force
        and discovered_at
        and _is_fresh(discovered_at)
        and endpoint.get("models")
    ):
        return {
            "models": endpoint.get("models"),
            "profile": endpoint.get("profile"),
            "discovered_at": discovered_at,
            "stale": False,
        }
    base = normalize_base_url(style, endpoint.get("base_url") or "")
    try:
        if style == "anthropic":
            url = "%s/v1/models?limit=1000" % base
            payload = http_get_json(url, auth_headers(endpoint), opener, timeout)
            models = []
            for item in payload.get("data") or []:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                models.append(
                    {
                        "id": item["id"],
                        "display_name": item.get("display_name"),
                        "max_tokens": item.get("max_tokens") or None,
                        "max_input_tokens": item.get("max_input_tokens") or None,
                        "capabilities": item.get("capabilities"),
                    }
                )
        else:
            url = "%s/models" % base
            payload = http_get_json(url, auth_headers(endpoint), opener, timeout)
            models = [
                {"id": item["id"]}
                for item in (payload.get("data") or [])
                if isinstance(item, dict) and item.get("id")
            ]
    except ProviderError:
        if endpoint.get("models"):
            return {
                "models": endpoint.get("models"),
                "profile": endpoint.get("profile"),
                "discovered_at": endpoint.get("discovered_at"),
                "stale": True,
            }
        raise
    except Exception as exc:
        if endpoint.get("models"):
            return {
                "models": endpoint.get("models"),
                "profile": endpoint.get("profile"),
                "discovered_at": endpoint.get("discovered_at"),
                "stale": True,
            }
        raise ProviderError("upstream_http", None, _truncate_body(str(exc)))
    endpoint["models"] = models
    endpoint["discovered_at"] = _now_iso()
    profile = endpoint.get("profile") or default_profile(style)
    merged = merge_discovered_profile(profile, models)
    endpoint["profile"] = merged
    return {
        "models": models,
        "profile": merged,
        "discovered_at": endpoint["discovered_at"],
        "stale": False,
    }


def _profile_for(endpoint) -> dict:
    profile = (endpoint or {}).get("profile")
    if isinstance(profile, dict) and profile:
        return profile
    return default_profile((endpoint or {}).get("style") or "openai")


def _within(value, low, high) -> bool:
    if value is None or not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    if low is not None and value < low:
        return False
    if high is not None and value > high:
        return False
    return True


def _to_openai_tool(tool) -> dict:
    return {
        "type": "function",
        "function": {
            "name": tool.get("name"),
            "description": tool.get("description", ""),
            "parameters": tool.get("input_schema"),
        },
    }


def _to_openai_message(message) -> dict:
    role = message.get("role")
    content = message.get("content")
    if role == "assistant":
        out = {"role": "assistant", "content": content or None}
        tool_calls = message.get("tool_calls") or []
        if tool_calls:
            out["tool_calls"] = [
                {
                    "id": tc.get("id"),
                    "type": "function",
                    "function": {
                        "name": tc.get("name"),
                        "arguments": json.dumps(tc.get("arguments") or {})
                        if isinstance(tc.get("arguments"), dict)
                        else (tc.get("arguments") or ""),
                    },
                }
                for tc in tool_calls
                if isinstance(tc, dict)
            ]
        return out
    if role == "tool":
        return {
            "role": "tool",
            "tool_call_id": message.get("tool_call_id"),
            "content": content,
        }
    return {"role": role, "content": content}


def build_openai_payload(endpoint, settings, messages, tools) -> dict:
    profile = _profile_for(endpoint)
    settings = settings or {}
    payload = {
        "model": settings.get("model"),
        "messages": [
            _to_openai_message(m) for m in (messages or []) if isinstance(m, dict)
        ],
        "stream": settings.get("stream", False),
    }
    temperature = settings.get("temperature")
    if _within(
        temperature, profile.get("temperature_min"), profile.get("temperature_max")
    ):
        payload["temperature"] = temperature
    max_tokens = settings.get("max_tokens")
    # None means "blank / provider max": omit the field entirely.
    # Any explicit value in [1, profile cap] is sent, including values
    # below the profile default.
    if max_tokens is not None and _within(max_tokens, 1, profile.get("max_tokens_max")):
        payload["max_tokens"] = max_tokens
    effort = settings.get("effort")
    if (
        profile.get("effort_style") == "reasoning_effort"
        and effort
        and effort != "none"
    ):
        payload["reasoning_effort"] = effort
    allowed = profile.get("extra_params_allowed") or []
    for key in ("top_p", "presence_penalty", "repeat_penalty"):
        if key in allowed and settings.get(key) is not None:
            payload[key] = settings.get(key)
    if tools and profile.get("supports_tools"):
        payload["tools"] = [_to_openai_tool(t) for t in tools if isinstance(t, dict)]
        payload["tool_choice"] = "auto"
    return payload


def _to_anthropic_user_block(message) -> dict:
    return {
        "role": "user",
        "content": [{"type": "text", "text": message.get("content") or ""}],
    }


def _to_anthropic_assistant_block(message) -> dict:
    blocks: List[dict] = []
    if message.get("content"):
        blocks.append({"type": "text", "text": message["content"]})
    for tc in message.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        blocks.append(
            {
                "type": "tool_use",
                "id": tc.get("id"),
                "name": tc.get("name"),
                "input": tc.get("arguments")
                if isinstance(tc.get("arguments"), dict)
                else _safe_json(tc.get("arguments")),
            }
        )
    return {"role": "assistant", "content": blocks}


def _anthropic_messages(messages) -> List[dict]:
    out: List[dict] = []
    pending_tool_blocks: List[dict] = []
    for message in messages or []:
        if not isinstance(message, dict) or message.get("role") == "system":
            continue
        role = message.get("role")
        if role == "tool":
            pending_tool_blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": message.get("tool_call_id"),
                    "content": message.get("content") or "",
                }
            )
            continue
        if pending_tool_blocks:
            out.append({"role": "user", "content": pending_tool_blocks})
            pending_tool_blocks = []
        if role == "user":
            out.append(_to_anthropic_user_block(message))
        elif role == "assistant":
            out.append(_to_anthropic_assistant_block(message))
        else:
            out.append(_to_anthropic_user_block(message))
    if pending_tool_blocks:
        out.append({"role": "user", "content": pending_tool_blocks})
    return out


def build_anthropic_payload(endpoint, settings, messages, tools) -> dict:
    profile = _profile_for(endpoint)
    settings = settings or {}
    system_parts = [
        m.get("content")
        for m in (messages or [])
        if isinstance(m, dict) and m.get("role") == "system" and m.get("content")
    ]
    # Anthropic requires max_tokens. Blank (None) means "provider max":
    # use the profile cap when known, else the profile default.
    max_tokens = settings.get("max_tokens")
    if max_tokens is None:
        max_tokens = profile.get("max_tokens_max") or profile.get("max_tokens_default")
    payload = {
        "model": settings.get("model"),
        "messages": _anthropic_messages(messages),
        "stream": settings.get("stream", False),
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if system_parts:
        payload["system"] = system_parts
    temperature = settings.get("temperature")
    if _within(
        temperature, profile.get("temperature_min"), profile.get("temperature_max")
    ):
        payload["temperature"] = temperature
    effort = settings.get("effort")
    if profile.get("effort_style") == "output_config" and effort and effort != "none":
        payload["output_config"] = {"effort": effort}
    elif (
        profile.get("effort_style") == "thinking_budget" and effort and effort != "none"
    ):
        if effort in EFFORT_BUDGETS:
            payload["thinking"] = {
                "type": "enabled",
                "budget_tokens": EFFORT_BUDGETS[effort],
            }
    if tools and profile.get("supports_tools"):
        payload["tools"] = [
            {
                "name": t.get("name"),
                "description": t.get("description", ""),
                "input_schema": t.get("input_schema"),
            }
            for t in tools
            if isinstance(t, dict)
        ]
    return payload


def _loads_sse_data(data: str) -> dict:
    try:
        parsed = json.loads(data)
    except ValueError:
        raise ProviderError("upstream_malformed", None, "malformed JSON in stream")
    if not isinstance(parsed, dict):
        raise ProviderError("upstream_malformed", None, "malformed JSON in stream")
    return parsed


def _sse_data_lines(lines):
    for line in lines or []:
        if isinstance(line, bytes):
            line = line.decode("utf-8", errors="replace")
        if not isinstance(line, str):
            line = str(line)
        stripped = line.strip()
        if not stripped or stripped.startswith(":"):
            continue
        if not stripped.startswith("data:"):
            continue
        yield stripped[5:].strip()


def parse_openai_stream(lines) -> Iterator[dict]:
    text = ""
    tool_acc: Dict[int, dict] = {}
    finish = None
    usage = {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    for data in _sse_data_lines(lines):
        if data == "[DONE]":
            break
        chunk = _loads_sse_data(data)
        choices = chunk.get("choices") or []
        choice = choices[0] if choices and isinstance(choices[0], dict) else {}
        delta = choice.get("delta") or {}
        if isinstance(delta, dict) and delta.get("content"):
            text += delta["content"]
            yield {"type": "text_delta", "text": delta["content"]}
        if isinstance(delta, dict):
            for tc in delta.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                index = tc.get("index", 0)
                try:
                    index = int(index)
                except (TypeError, ValueError):
                    index = 0
                acc = tool_acc.setdefault(
                    index, {"id": "", "name": "", "arguments": ""}
                )
                if tc.get("id"):
                    acc["id"] += tc["id"]
                function = tc.get("function") or {}
                if isinstance(function, dict):
                    if function.get("name"):
                        acc["name"] += function["name"]
                    if function.get("arguments"):
                        acc["arguments"] += function["arguments"]
        if choice.get("finish_reason"):
            finish = choice["finish_reason"]
        if chunk.get("usage"):
            usage = _openai_usage(chunk["usage"])
    tool_calls = []
    if finish == "tool_calls":
        for _index, acc in sorted(tool_acc.items()):
            tool_calls.append(
                {
                    "id": acc["id"],
                    "name": acc["name"],
                    "arguments": _safe_json(acc["arguments"]),
                }
            )
    yield {
        "type": "result",
        "result": {
            "text": text,
            "tool_calls": tool_calls,
            "finish_reason": finish,
            "usage": usage,
        },
    }


def parse_anthropic_stream(lines) -> Iterator[dict]:
    text_parts: List[str] = []
    blocks: Dict[int, dict] = {}
    stop_reason = None
    raw_usage: dict = {}
    for data in _sse_data_lines(lines):
        if not data:
            continue
        ev = _loads_sse_data(data)
        event_type = ev.get("type")
        if event_type == "message_start":
            message = ev.get("message") or {}
            if isinstance(message, dict) and isinstance(message.get("usage"), dict):
                raw_usage.update(message["usage"])
        elif event_type == "content_block_start":
            content_block = ev.get("content_block") or {}
            if not isinstance(content_block, dict):
                content_block = {}
            kind = content_block.get("type")
            blocks[ev.get("index", 0)] = {
                "kind": kind,
                "id": content_block.get("id"),
                "name": content_block.get("name"),
                "json": "" if kind == "tool_use" else None,
            }
        elif event_type == "content_block_delta":
            delta = ev.get("delta") or {}
            if not isinstance(delta, dict):
                continue
            if delta.get("type") == "text_delta" and delta.get("text"):
                text_parts.append(delta["text"])
                yield {"type": "text_delta", "text": delta["text"]}
            elif delta.get("type") == "input_json_delta":
                blk = blocks.setdefault(
                    ev.get("index", 0),
                    {"kind": None, "id": None, "name": None, "json": ""},
                )
                blk["json"] = (blk.get("json") or "") + (
                    delta.get("partial_json") or ""
                )
        elif event_type == "content_block_stop":
            continue
        elif event_type == "message_delta":
            delta = ev.get("delta") or {}
            if isinstance(delta, dict) and delta.get("stop_reason"):
                stop_reason = delta["stop_reason"]
            if isinstance(ev.get("usage"), dict):
                raw_usage.update(ev["usage"])
        elif event_type == "message_stop":
            break
        else:
            continue
    tool_calls = []
    if stop_reason == "tool_use":
        for _index, blk in sorted(blocks.items()):
            if blk.get("kind") == "tool_use":
                tool_calls.append(
                    {
                        "id": blk.get("id"),
                        "name": blk.get("name"),
                        "arguments": _safe_json(blk.get("json") or ""),
                    }
                )
    yield {
        "type": "result",
        "result": {
            "text": "".join(text_parts),
            "tool_calls": tool_calls,
            "finish_reason": stop_reason,
            "usage": _anthropic_usage(raw_usage),
        },
    }


def _iter_response_lines(response) -> Iterator[str]:
    readline = getattr(response, "readline", None)
    try:
        if callable(readline):
            while True:
                line = readline()
                if not line:
                    break
                if isinstance(line, bytes):
                    line = line.decode("utf-8", errors="replace")
                for part in str(line).splitlines():
                    yield part
            return
        for item in response:
            if isinstance(item, bytes):
                item = item.decode("utf-8", errors="replace")
            for part in str(item).splitlines():
                yield part
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


def _parse_openai_response(data) -> dict:
    if not isinstance(data, dict):
        raise ProviderError("upstream_malformed", None, "malformed OpenAI response")
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        raise ProviderError(
            "upstream_malformed", None, "malformed OpenAI response: missing choices"
        )
    choice = choices[0]
    message = choice.get("message") or {}
    if not isinstance(message, dict):
        message = {}
    content = message.get("content")
    if isinstance(content, list):
        text = "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    elif isinstance(content, str):
        text = content
    else:
        text = ""
    finish = choice.get("finish_reason")
    tool_calls = []
    if finish == "tool_calls":
        for tc in message.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            function = tc.get("function") or {}
            if not isinstance(function, dict):
                function = {}
            arguments = function.get("arguments")
            if not isinstance(arguments, dict):
                arguments = _safe_json(arguments)
            tool_calls.append(
                {
                    "id": tc.get("id"),
                    "name": function.get("name"),
                    "arguments": arguments,
                }
            )
    return {
        "text": text,
        "tool_calls": tool_calls,
        "finish_reason": finish,
        "usage": _openai_usage(data.get("usage")),
    }


def _parse_anthropic_response(data) -> dict:
    if not isinstance(data, dict):
        raise ProviderError("upstream_malformed", None, "malformed Anthropic response")
    text_parts: List[str] = []
    raw_tool_calls: List[dict] = []
    for block in data.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            text_parts.append(block.get("text") or "")
        elif block.get("type") == "tool_use":
            raw_tool_calls.append(block)
    finish = data.get("stop_reason")
    tool_calls = []
    if finish == "tool_use":
        for block in raw_tool_calls:
            arguments = block.get("input")
            if not isinstance(arguments, dict):
                arguments = _safe_json(arguments)
            tool_calls.append(
                {
                    "id": block.get("id"),
                    "name": block.get("name"),
                    "arguments": arguments,
                }
            )
    return {
        "text": "".join(text_parts),
        "tool_calls": tool_calls,
        "finish_reason": finish,
        "usage": _anthropic_usage(data.get("usage")),
    }


def chat_stream(
    endpoint, settings, messages, tools, *, opener=None, timeout=300
) -> Iterator[dict]:
    if opener is None:
        opener = urllib.request.urlopen
    settings = settings or {}
    style = endpoint.get("style") or "openai"
    base = normalize_base_url(style, endpoint.get("base_url") or "")
    if style == "anthropic":
        url = "%s/v1/messages" % base
        payload = build_anthropic_payload(endpoint, settings, messages, tools)
    else:
        url = "%s/chat/completions" % base
        payload = build_openai_payload(endpoint, settings, messages, tools)
    headers = auth_headers(endpoint)
    if not settings.get("stream"):
        data = http_post_json(url, payload, headers, opener, timeout)
        if style == "anthropic":
            result = _parse_anthropic_response(data)
        else:
            result = _parse_openai_response(data)
        yield {"type": "result", "result": result}
        return
    data_bytes = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data_bytes, headers=headers, method="POST"
    )
    response = _open_request(request, opener, timeout)
    if style == "anthropic":
        yield from parse_anthropic_stream(_iter_response_lines(response))
    else:
        yield from parse_openai_stream(_iter_response_lines(response))
