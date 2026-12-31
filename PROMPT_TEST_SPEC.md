# Prompt Test — Specification

- **Status:** DRAFT for review (2026-12-30). Implementation not started.
- **Audience:** implementer + reviewer. Pseudo-code is normative where marked; prose is explanatory.
- **Decisions locked in by the owner:**
  1. React via CDN, no build step.
  2. Endpoint + API key entered in the browser, submitted to a server script that performs all upstream calls. Keys never go to the browser after submission.
  3. Model-driven function calling for repo tools.
  4. Stop-and-ask via a structured `need_input` sentinel plus stage gates (`go_next` / `redo` / `skip`).
  5. Live model discovery (`/models`) + per-endpoint capability profile for effort/temperature/max-tokens/tool support.
  6. SSE streaming + sessions persisted under `drafts/prompt_test/`.

## 1. Overview

`prompt_test` is a standalone, local-only page for testing prompts against arbitrary LLM providers that expose either an OpenAI-compatible `POST /chat/completions` API or an Anthropic `POST /v1/messages` API. The initial prompt lives in a top pane; all model output and follow-up chat live in a bottom pane; all settings live in a right pane. The model may call repo tools (corpus search, authority bundles, citation lint) and may stop mid-conversation to ask for input or wait at a stage gate; the user answers in the bottom pane and the same conversation continues.

### Non-goals

- No changes to `scripts/local_pipeline.py`, `scripts/regtest_ui.py`, `ui/index.html`, or any frozen policy/spec.
- No multi-user auth, no cloud hosting, no key storage in the browser.
- No automatic capability probing (trial inference against models). Discovery is read-only `GET /models` only.
- No vector-embedding control surface in v1 (search uses `search_corpus` defaults).

## 2. Repo facts this spec relies on (verified 2026-12-30)

| Fact | Source |
|---|---|
| Existing UI is one vanilla-JS `ui/index.html` served by a zero-dependency `ThreadingHTTPServer` (`scripts/regtest_ui.py`, port 8787, job-polling via `/api/jobs/{id}`). | `scripts/regtest_ui.py:23, 221-330` |
| All current inference is OpenAI-compatible: `_chat()` POSTs `{base}/chat/completions` with `temperature`, `max_tokens`, optional `reasoning_effort`, `top_p`, `presence_penalty`, `repeat_penalty`; returns `(content, meta)`. | `scripts/run_speedy_prompt.py:237-300` |
| Stage-gated pause precedent: `_run_stage_with_pause()` accepts `""`/`next`/`n`, `q`, `s`/`skip`, `redo <fix>`, re-runs on feedback. | `scripts/run_speedy_prompt.py:385-446` |
| Endpoint seeding: `ResilientEndpointPool.from_models_yaml()` hand-parses `evals/models.yaml` by indentation (0=section, 2=endpoint, 4=field), resolves keys via `_resolve_endpoint_api_key()` (`<NAME>_API_KEY`, `FERMION_<NAME>_API_KEY`, shared `FERMION_API_KEY` for `q`/`m`), yields `{name, base_url, slots, api_key, timeout}`. | `scripts/local_pipeline.py:173-316` |
| `search_corpus.hybrid_search(conn, query, bucket=None, doc=None, top=6, embed_url=None, embed_model="nomic-embed-text", query_vector=None, no_expand=True)` returns `{"mode", "expansions", "hits": [{id, bucket, doc, path, heading, start_line, end_line, snippet, bm25_rank, vec_rank, rrf_score}]}`. | `scripts/search_corpus.py:382-493` |
| `authority_index.load_authority_bundle(conn, authority_id)` returns `{"primary", "interpretations", "has_commentary", "part_has_commentary", "commentary_expected", "local_definitions", "prerequisite_scopes"}` or `None`. | `scripts/authority_index.py:668-766` |
| `legal_lint.lint_text(text, target_label, corpus_dir, mode)` returns a compact dict with `status` (`PASS`/`FAIL`), verified/unverified citations, placeholders, `missing_sections`. It calls `load_corpus_data()` internally on every invocation (expensive — see §8.3). | `scripts/legal_lint.py:417-465` |
| No Anthropic code, no React, no `package.json` anywhere in the repo. | repo-wide search, 2026-12-30 |
| `.env` currently holds `SPEEDY_URL`, `Q_API_KEY`, `M_API_KEY` (names only; values never read into this spec). | `.env` key scan |
| Anthropic: `GET /v1/models` (header `anthropic-version`) returns `data[].id`, optional `capabilities.effort` / `max_tokens` / `max_input_tokens`. Streaming uses named SSE events: `message_start`, `content_block_start`, `content_block_delta` (`text_delta` / `input_json_delta`), `content_block_stop`, `message_delta` (carries `stop_reason`, cumulative `usage`), `message_stop`. Run tools only when `stop_reason == "tool_use"`. | Anthropic Platform docs (streaming, models list), fetched 2026-12-30 |

## 3. Architecture

```
Browser (ui/prompt_test.html, React 18 + Babel standalone, no build)
  │  fetch() / ReadableStream  — localhost only, no API keys after submission
  ▼
scripts/prompt_test.py        ThreadingHTTPServer :8788 (bind 127.0.0.1)
  ├─ EndpointRegistry         seeded endpoints + browser-added endpoints (keys server-side)
  ├─ SessionStore             drafts/prompt_test/<id>.json, atomic writes, one lock
  └─ ChatRunner               appends user turn → provider loop → tool loop → SSE events
       ├─ scripts/prompt_test_providers.py   OpenAI + Anthropic adapters, discovery, profiles
       └─ scripts/prompt_test_tools.py       registry + executors over corpus/.corpus_index.sqlite
```

Design rules:

- Zero new third-party dependencies. Stdlib only on the server (`urllib.request`, `http.server`, `json`, `sqlite3`, `threading`). React/Babel via CDN in the single HTML file.
- Server is the authority for conversation state. The client sends a *turn descriptor* plus settings; the server loads the session, appends, runs the loop, persists, and streams events. The client never re-sends history (except that the top-pane initial prompt is re-sent verbatim on the first turn).
- All upstream HTTP goes through one injectable `opener` callable (default: `urllib.request.urlopen`) so tests can stub it. **No live inference in tests** (repo `AGENTS.md`).

## 4. Data model

### 4.1 Endpoint

```json
{
  "id": "seed:speedy",
  "name": "speedy",
  "style": "openai",
  "base_url": "http://100.102.244.85:8080/v1",
  "api_key": "••••1234",
  "api_key_set": true,
  "source": "models.yaml",
  "profile": { "...see 4.2..." },
  "discovered_at": null,
  "models": []
}
```

- `id`: `"seed:<name>"` for seeded endpoints, `uuid4().hex[:12]` for browser-added.
- `api_key` is **masked on the wire, always**. The registry holds the real value internally. `PATCH` with `api_key: ""` (or absent) keeps the existing key; a non-empty value replaces it.
- `base_url` normalization (normative): trim trailing `/`. OpenAI-style URLs are expected to already end in `/v1` (as in `evals/models.yaml`); requests append `/models` and `/chat/completions`. Anthropic URLs may end in `/v1` or not; normalize by stripping a trailing `/v1` for storage, then always append `/v1/...` when calling.

### 4.2 CapabilityProfile

```json
{
  "style": "openai",
  "temperature_min": 0.0,
  "temperature_max": 2.0,
  "temperature_default": 0.7,
  "effort_levels": ["none", "low", "medium", "high"],
  "effort_default": "medium",
  "effort_style": "reasoning_effort",
  "max_tokens_default": 8192,
  "max_tokens_max": 32768,
  "supports_tools": true,
  "supports_streaming": true,
  "supports_system": true,
  "extra_params_allowed": ["top_p", "presence_penalty", "repeat_penalty"]
}
```

- `effort_style` ∈ `reasoning_effort` (OpenAI field) | `output_config` (Anthropic `output_config: {effort: …}`) | `thinking_budget` (Anthropic legacy `thinking: {type: "enabled", budget_tokens: …}`) | `none`. v1 defaults: OpenAI-compatible → `reasoning_effort`; Anthropic → `output_config`.
- Seeded local endpoints (`seed:speedy`, `seed:q`, `seed:m`, `seed:slowpoke`) get the local profile: temperature 0–2, default `0.0`, effort default `medium`, `max_tokens_default: 8192`, all three `extra_params_allowed` set. This mirrors `run_speedy_prompt.py:459-484` defaults.
- Discovery may *narrow* a profile (e.g. Anthropic `capabilities.effort` present → intersect `effort_levels` with reported levels, preserving profile order). Discovery never widens a profile and never invents limits. `max_tokens` from discovery, when > 0, becomes the profile's `max_tokens_max` only if the current value is `null`.

### 4.3 Session

```json
{
  "id": "9f3ac21d",
  "created_at": "2026-12-30T14:00:00Z",
  "updated_at": "2026-12-30T14:05:12Z",
  "initial_prompt": "…",
  "messages": [
    {"role": "user", "content": "…"},
    {"role": "assistant", "content": "…"},
    {"role": "assistant", "content": "…", "tool_calls": [{"id": "call_1", "name": "search_corpus", "arguments": {"query": "…"}}]},
    {"role": "tool", "tool_call_id": "call_1", "name": "search_corpus", "content": "{…result json…}"}
  ],
  "settings": { "endpoint_id": "seed:speedy", "model": "…", "temperature": 0.0, "effort": "medium",
                "top_p": null, "presence_penalty": null, "repeat_penalty": null,
                "max_tokens": 8192, "system_prompt": "", "gate_protocol": true,
                "tools_enabled": ["search_corpus", "load_authority_bundle", "lint_text"] },
  "gates": [ { "gate_id": "g1", "status": "open|answered", "type": "need_input|stage_gate",
               "stage": "…", "questions": ["…"], "options": ["go_next", "redo", "skip"],
               "reply": null | {"action": "go_next|redo|skip|answer", "text": "…"} } ],
  "usage": { "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0 }
}
```

Canonical message roles: `system` (derived from settings at call time, never stored as a turn), `user`, `assistant`, `tool`. Assistant `tool_calls[].arguments` is stored as a JSON **object** internally; adapters serialize to string form for OpenAI.

## 5. Endpoint registry

### 5.1 Seeding (normative)

```python
def seed_registry(state, models_yaml=ROOT/"evals"/"models.yaml"):
    registry = EndpointRegistry()
    pool = ResilientEndpointPool.from_env(None, models_yaml=models_yaml if models_yaml.exists() else None)
    # from_env falls back to a localhost default if models.yaml is absent — keep that endpoint too.
    for ep in pool.endpoints:
        registry.add_seeded(
            id=f"seed:{ep['name']}", name=ep["name"], style="openai",
            base_url=ep["base_url"], api_key=ep.get("api_key"),
            timeout=ep.get("timeout", 900),
            profile=local_profile(), source="models.yaml",
        )
    registry.load_persisted()   # ~/.config/regtest/prompt_test_endpoints.json, if present
    return registry
```

Rationale: reuse the existing hand-rolled YAML parse and key-resolution priority (`local_pipeline.py:237-316`) instead of duplicating them. Do **not** call `pool.probe_endpoints()` at startup — discovery is lazy, on user action (a dead GPU endpoint must not kill the page; §6 handles errors per endpoint).

### 5.2 Browser CRUD

- `GET /api/endpoints` → `{"endpoints": [Endpoint …]}` (masked).
- `POST /api/endpoints` `{name, base_url, style, api_key, persist?}` → `201` with masked endpoint. `api_key` may be `""` for keyless local servers. Reject duplicate `name` (409) and non-http(s) `base_url` (400). Profile = style default (§4.2). If `persist` is true, write the registry's persisted file with mode `0600` (see §5.3).
- `PATCH /api/endpoints/{id}` `{base_url?, api_key?, profile?}` → masked endpoint. Partial profile merge; unknown profile keys rejected (400).
- `DELETE /api/endpoints/{id}` → `204`. Seeded endpoints may be deleted from the registry for the session only (they reappear on restart); persisted ones are removed from the file.

### 5.3 Persistence of endpoints

Only user-added endpoints with `persist: true` are written, to `~/.config/regtest/prompt_test_endpoints.json` (mode `0600`, parent dirs created). Seeded endpoints are never written. File format: `{"endpoints": [{id, name, style, base_url, api_key, profile}]}`. On load, malformed entries are skipped with a server-side log line; a malformed file never prevents startup.

## 6. Discovery

```python
def discover(endpoint, *, force=False, opener=urllib.request.urlopen, timeout=15):
    if not force and endpoint.discovered_at and age(endpoint.discovered_at) < 300s:
        return endpoint.models, endpoint.profile
    headers = auth_headers(endpoint)
    if endpoint.style == "openai":
        payload = http_get_json(f"{endpoint.base_url}/models", headers, opener, timeout)
        models = [{"id": m["id"]} for m in payload.get("data", []) if m.get("id")]
    else:  # anthropic
        payload = http_get_json(f"{endpoint.base_url}/v1/models?limit=1000", headers, opener, timeout)
        models = [{"id": m["id"], "display_name": m.get("display_name"),
                   "max_tokens": m.get("max_tokens") or None,
                   "max_input_tokens": m.get("max_input_tokens") or None,
                   "capabilities": m.get("capabilities")} for m in payload.get("data", []) if m.get("id")]
    endpoint.models, endpoint.discovered_at = models, now()
    return models, merge_discovered_profile(endpoint.profile, models)
```

- Errors (non-200, timeout, malformed JSON) → HTTP 502 with `{"error": "discovery_failed", "message": …}`; previous cached models, if any, are still returned with `"stale": true`.
- `GET /api/endpoints/{id}/discover?force=1` → `{"endpoint_id", "models", "profile", "discovered_at", "stale": bool}`.
- `merge_discovered_profile` implements §4.2 narrowing only (effort intersection; `max_tokens` ceiling when currently `null`). It never changes temperature bounds, tool/streaming support, or effort defaults.

## 7. Provider adapters

### 7.1 Shared helpers

```python
def auth_headers(endpoint) -> dict:                       # normative
    if endpoint.style == "openai":
        h = {"Content-Type": "application/json"}
        if endpoint.api_key: h["Authorization"] = f"Bearer {endpoint.api_key}"
        return h
    h = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
    if endpoint.api_key: h["x-api-key"] = endpoint.api_key
    return h

def http_get_json(url, headers, opener, timeout) -> dict:  # raises ProviderError(status, body)
def post_stream(url, payload, headers, opener, timeout) -> Iterator[str]  # raw SSE lines
```

`ProviderError` normalizes every upstream failure into `{code: "upstream_http"|"upstream_timeout"|"upstream_malformed", status, message}`. Upstream response bodies are truncated to 500 chars in errors; **keys are never interpolated into error strings**.

### 7.2 Canonical → provider translation

```python
def build_openai_payload(endpoint, profile, settings, messages, tools) -> dict:
    payload = {"model": settings.model,
               "messages": [to_openai_message(m) for m in messages],
               "stream": settings.stream}
    if profile.temperature_min <= settings.temperature <= profile.temperature_max:
        payload["temperature"] = settings.temperature
    if profile.max_tokens_default <= settings.max_tokens <= (profile.max_tokens_max or INF):
        payload["max_tokens"] = settings.max_tokens
    if profile.effort_style == "reasoning_effort" and settings.effort != "none":
        payload["reasoning_effort"] = settings.effort
    for k in ("top_p", "presence_penalty", "repeat_penalty"):
        if k in profile.extra_params_allowed and getattr(settings, k) is not None:
            payload[k] = getattr(settings, k)
    if tools and profile.supports_tools:
        payload["tools"] = [to_openai_tool(t) for t in tools]
        payload["tool_choice"] = "auto"
    return payload
```

`to_openai_message`: `system`/`user` → `{"role", "content"}`; `assistant` → `{"role": "assistant", "content": content or None}` plus `"tool_calls": [{"id", "type": "function", "function": {"name", "arguments": json.dumps(arguments)}}]` when present; `tool` → `{"role": "tool", "tool_call_id", "content"}`.

```python
def build_anthropic_payload(endpoint, profile, settings, messages, tools) -> dict:
    system_parts = [m.content for m in messages if m.role == "system" and m.content]
    payload = {"model": settings.model, "max_tokens": settings.max_tokens,
               "messages": [to_anthropic_message(m) for m in messages if m.role != "system"],
               "stream": settings.stream}
    if system_parts: payload["system"] = system_parts  # array form, joined server-side already
    if profile.temperature_min <= settings.temperature <= profile.temperature_max:
        payload["temperature"] = settings.temperature
    if profile.effort_style == "output_config" and settings.effort:
        payload["output_config"] = {"effort": settings.effort}
    elif profile.effort_style == "thinking_budget" and settings.effort != "none":
        payload["thinking"] = {"type": "enabled", "budget_tokens": EFFORT_BUDGETS[settings.effort]}
    if tools and profile.supports_tools:
        payload["tools"] = [{"name": t.name, "description": t.description,
                             "input_schema": t.input_schema} for t in tools]
    return payload
```

`to_anthropic_message`: `user` → `{"role": "user", "content": [{"type": "text", "text": …}]}`; `assistant` → content blocks: optional `{"type": "text", "text"}` then `{"type": "tool_use", "id", "name", "input": arguments}` per tool call; `tool` → `{"role": "user", "content": [{"type": "tool_result", "tool_use_id", "content": …}]}`. Consecutive `tool` messages are merged into one `user` message by the translator (Anthropic rejects adjacent user turns).

`EFFORT_BUDGETS = {"low": 1024, "medium": 4096, "high": 16384, "xhigh": 32000, "max": 64000}` (thinking_budget style only).

### 7.3 Streaming parsers (normative state machines)

**OpenAI** — accumulate by `choices[0].delta`; `tool_calls` fragments are keyed by `delta.tool_calls[].index`:

```python
def parse_openai_stream(lines) -> TurnResult:
    text, tool_acc, finish, usage = "", {}, None, {}
    for line in lines:
        if not line.startswith("data:"): continue
        data = line[5:].strip()
        if data == "[DONE]": break
        chunk = json.loads(data); choice = (chunk.get("choices") or [{}])[0]
        delta = choice.get("delta") or {}
        if delta.get("content"): text += delta["content"]; yield TextDelta(delta["content"])
        for tc in delta.get("tool_calls") or []:
            acc = tool_acc.setdefault(tc["index"], {"id": "", "name": "", "arguments": ""})
            acc["id"] |= tc.get("id") or ""; acc["name"] |= tc.get("function", {}).get("name") or ""
            acc["arguments"] |= tc.get("function", {}).get("arguments") or ""
        if choice.get("finish_reason"): finish = choice["finish_reason"]
        if chunk.get("usage"): usage = chunk["usage"]
    tool_calls = [{"id": a["id"], "name": a["name"], "arguments": safe_json(a["arguments"])}
                  for _, a in sorted(tool_acc.items())] if finish == "tool_calls" else []
    return TurnResult(text=text, tool_calls=tool_calls, finish_reason=finish, usage=usage)
```

**Anthropic** — index-keyed content-block state machine; run tools only on `stop_reason == "tool_use"`:

```python
def parse_anthropic_stream(lines) -> TurnResult:
    text_parts, blocks, stop_reason, usage = [], {}, None, {"input_tokens": 0, "output_tokens": 0}
    for line in lines:
        if not line.startswith("data:"): continue
        ev = json.loads(line[5:].strip())
        t = ev.get("type")
        if t == "content_block_start":
            blocks[ev["index"]] = {"kind": ev["content_block"]["type"],
                                   "id": ev["content_block"].get("id"),
                                   "name": ev["content_block"].get("name"),
                                   "json": "" if ev["content_block"]["type"] == "tool_use" else None}
        elif t == "content_block_delta":
            d = ev["delta"]; blk = blocks.get(ev["index"], {})
            if d["type"] == "text_delta": text_parts.append(d["text"]); yield TextDelta(d["text"])
            elif d["type"] == "input_json_delta": blk["json"] = blk.get("json", "") + d["partial_json"]
        elif t == "content_block_stop":
            pass  # inputs parsed at turn end from accumulated json
        elif t == "message_delta":
            stop_reason = ev.get("delta", {}).get("stop_reason", stop_reason)
            usage.update(ev.get("usage") or {})
        elif t == "message_start":
            usage.update(ev.get("message", {}).get("usage") or {})
        elif t == "message_stop": break
        elif t in ("ping",): continue
        else: continue  # unknown events: ignore (forward-compat)
    tool_calls = [{"id": b["id"], "name": b["name"], "arguments": safe_json(b.get("json") or "{}")}
                  for b in blocks.values() if b["kind"] == "tool_use"] if stop_reason == "tool_use" else []
    return TurnResult(text="".join(text_parts), tool_calls=tool_calls, finish_reason=stop_reason, usage=usage)
```

`sse_lines(resp)` splits the upstream body on `\n` and skips blank/comment lines. Non-streaming requests (`settings.stream == False`) use `http_post_json` and parse the JSON body into the same `TurnResult` shape (OpenAI: `choices[0].message`; Anthropic: `content` blocks + `stop_reason` + `usage`). The ChatRunner is identical for both paths.

## 8. Tools

### 8.1 Registry

```python
ToolDef = {name, description, input_schema (JSON Schema, type "object"), executor}

search_corpus:
  description: "BM25 + vector (RRF) search of the RegTest corpus index (corpus/.corpus_index.sqlite)."
  input_schema: {query: {type: string, minLength: 1},
                 bucket: {type: string}, doc: {type: string},
                 top: {type: integer, minimum: 1, maximum: 20, default: 6}}
  required: [query]

load_authority_bundle:
  description: "Load one authority row plus linked official interpretations, applicable definitions, and prerequisite scope."
  input_schema: {authority_id: {type: string, minLength: 1}}  required: [authority_id]

lint_text:
  description: "Verify CFR/U.S.C. citations in draft text against the corpus. Returns PASS/FAIL."
  input_schema: {text: {type: string, minLength: 1}, target_label: {type: string, default: "prompt_test"},
                 mode: {type: string, default: "default"}}  required: [text]
```

Only tools listed in `settings.tools_enabled` are advertised, and only if the endpoint profile `supports_tools` is true.

### 8.2 Executors (normative)

```python
def exec_search_corpus(args, ctx) -> dict:
    conn = sqlite3.connect(ctx.db_path)            # corpus/.corpus_index.sqlite
    try:
        r = search_corpus.hybrid_search(conn, args["query"], bucket=args.get("bucket"),
                                        doc=args.get("doc"), top=int(args.get("top", 6)),
                                        embed_url=None, embed_model="nomic-embed-text", no_expand=True)
        return {"mode": r["mode"], "hits": r["hits"]}
    finally: conn.close()

def exec_load_authority_bundle(args, ctx) -> dict:
    conn = sqlite3.connect(ctx.db_path)
    try:
        bundle = authority_index.load_authority_bundle(conn, args["authority_id"])
        if bundle is None: return {"error": f"authority_id not found: {args['authority_id']}"}
        return truncate_bundle(bundle)             # primary.body ≤ 4000 chars; each interpretation body ≤ 2000
    finally: conn.close()

def exec_lint_text(args, ctx) -> dict:
    return legal_lint.lint_text(args["text"], args.get("target_label", "prompt_test"),
                                ctx.corpus_dir, args.get("mode", "default"))
```

`ToolContext` = `{corpus_dir: ROOT/"corpus", db_path: ROOT/"corpus"/".corpus_index.sqlite"}`. If `db_path` does not exist, `search_corpus`/`load_authority_bundle` return `{"error": "corpus index not built: corpus/.corpus_index.sqlite missing"}` instead of raising.

### 8.3 Execution rules

```python
def execute_tool(name, arguments, ctx) -> ToolResult:        # never raises
    t0 = monotonic()
    try:
        result = TOOL_REGISTRY[name].executor(arguments, ctx)
        payload = json.dumps(result, ensure_ascii=False)
        if len(payload) > 8000: payload = payload[:8000] + '\n…[truncated]'
        return ToolResult(status="ok", payload=payload, elapsed_ms=…, truncated=…)
    except Exception as exc:
        return ToolResult(status="error", payload=json.dumps({"error": f"{type(exc).__name__}: {exc}"}), …)
```

An executor error is fed back to the model as a normal tool result (status `error`) so it can recover; it never aborts the turn. `lint_text` is synchronous and reloads the corpus on every call (§2) — accepted for v1; a future cache keyed on corpus mtime is out of scope.

## 9. Chat runner (the loop)

### 9.1 Turn intake

`POST /api/chat/stream` body:

```json
{"session_id": null, "endpoint_id": "seed:speedy", "model": "…",
 "settings": {"temperature": 0.0, "effort": "medium", "top_p": null,
              "presence_penalty": 0.3, "repeat_penalty": 1.05, "max_tokens": 8192,
              "system_prompt": "", "gate_protocol": true,
              "tools_enabled": ["search_corpus", "load_authority_bundle", "lint_text"]},
 "turn": {"kind": "initial", "prompt": "…"}
}
```

`turn.kind` ∈ `initial` (requires `prompt`, creates session, `initial_prompt` stored), `followup` (requires `text`, appends user message), `gate_reply` (requires `gate_id`, `action` ∈ `go_next|redo|skip|answer`, `text` may be empty for `go_next`/`skip`). Settings are validated against the endpoint profile (out-of-range → 400). Unknown `session_id` → 404. Response is `text/event-stream`.

### 9.2 Runner pseudo-code (normative)

```python
def run_chat(state, req) -> Iterator[SSEEvent]:        # generator; handler streams it
    endpoint = state.registry.get(req.endpoint_id) or 400
    session  = state.sessions.load_or_create(req.session_id)
    session.settings = req.settings (snapshot)
    append_user_turn(session, req.turn)                 # gate_reply → formatted per §10.3
    state.sessions.save(session)
    emit StartEvent(session_id, endpoint.name, model)
    tools = [TOOL_REGISTRY[n] for n in req.settings.tools_enabled if n in TOOL_REGISTRY]
    if not endpoint.profile.supports_tools: tools = []
    messages = [system_message(req.settings)] + session.messages
    for round_no in range(1, max_rounds + 1):           # max_rounds from settings (1-100), default MAX_ROUNDS = 25
        if state.aborts.get(session.id).is_set(): emit Done(aborted=True); return
        result = stream_or_post(endpoint, profile, settings, messages, tools)   # yields TextDelta
        for delta in result.deltas: emit TextDelta(delta)
        assistant_msg = AssistantMessage(content=result.text, tool_calls=result.tool_calls)
        session.messages.append(assistant_msg)
        gate = extract_gate(result.text)                # §10.1
        if gate:
            assistant_msg.content = strip_gate_block(result.text)   # sentinel not shown
            session.messages[-1] = assistant_msg
            record_gate(session, gate)                              # status "open"
            state.sessions.save(session)
            emit GateEvent(gate); emit Done(gate_id=gate.gate_id); return
        if not result.tool_calls:                       # normal completion
            accumulate_usage(session, result.usage)
            state.sessions.save(session)
            emit UsageEvent(...); emit Done(); return
        for call in result.tool_calls:                  # tool round
            emit ToolCallEvent(call)
            outcome = execute_tool(call.name, call.arguments, ctx)
            session.messages.append(ToolMessage(call.id, call.name, outcome.payload))
            emit ToolResultEvent(call, outcome)
        messages = [system_message(req.settings)] + session.messages   # rebuild incl. tool results
    emit ErrorEvent(code="max_rounds", message=f"Tool loop exceeded {MAX_ROUNDS} rounds")
```

`stream_or_post` dispatches to §7.3 parsers (streaming) or the JSON-body parser (non-streaming) and returns a `TurnResult` while forwarding deltas via callback. `max_rounds` is a per-request setting (validated 1–100 in `validate_settings`), defaulting to the server constant `MAX_ROUNDS = 25`. It bounds runaway tool loops without truncating legitimate multi-stage work; the UI exposes it in the Sampling section.

### 9.3 Abort

`POST /api/chat/{session_id}/abort` sets the session's `threading.Event`. The generator checks it before each upstream call and between SSE chunks; on abort it closes the upstream response, emits `Done{aborted: true}`, persists, and returns. `urllib` has no clean mid-read cancel, so the check-on-chunk granularity is the accepted behavior.

## 10. Gate protocol

### 10.1 Sentinel format (normative)

The model must emit exactly one fenced block to stop:

````
```need_input
{"type": "need_input", "stage": "Stage 2", "questions": ["Which product class?", "…"]}
```
````

or `"type": "stage_gate"` with `"options": ["go_next", "redo", "skip"]` (default when omitted). `questions` is a non-empty array of strings; `stage` is a free-form label. `extract_gate(text)` finds the first ```` ```need_input ```` block (DOTALL), `json.loads` it, and validates: `type` ∈ {`need_input`, `stage_gate`}, `questions` non-empty list of strings. Invalid JSON or invalid shape → **not a gate**: the text renders as-is and the server logs a warning. A gate is only recognized in the *final* assistant text of a turn (never inside tool-call rounds that also produced tool calls — if both occur, tool calls win and the gate is re-detected on the next turn).

### 10.2 System suffix (sent when `gate_protocol` is true)

Appended after the user's system prompt:

> GATE PROTOCOL: If you need information from the user or have finished a stage and must wait, stop generating and emit exactly one fenced block: ```need_input { "type": "need_input" or "stage_gate", "stage": "<stage name>", "questions": ["<question>", ...], "options": ["go_next", "redo", "skip"] } ```. Do not continue past the block. The user will reply in the chat; for a stage_gate they may answer "go next" to advance. Never embed questions in prose instead of the block.

### 10.3 Gate replies → user turns

| Action | User message appended |
|---|---|
| `go_next` | `[Gate reply: go_next] Advance to the next stage.` |
| `skip` | `[Gate reply: skip] Skip to the next stage.` |
| `redo` | `[Gate reply: redo] Revise the previous stage more carefully.` + (` <text>` if text given) |
| `answer` | `[Gate reply: answer] <text>` |

Prefix includes ` (stage: <stage>)` when the gate had a stage. The gate's `status` flips to `answered` and `reply` is stored. A `gate_reply` for a non-open gate → 409.

## 11. HTTP API

| Route | Method | Request | Response |
|---|---|---|---|
| `/` | GET | — | `ui/prompt_test.html` |
| `/api/endpoints` | GET | — | `{"endpoints": […]}` masked |
| `/api/endpoints` | POST | `{name, base_url, style, api_key, persist}` | `201` masked endpoint |
| `/api/endpoints/{id}` | PATCH | `{base_url?, api_key?, profile?}` | masked endpoint |
| `/api/endpoints/{id}` | DELETE | — | `204` |
| `/api/endpoints/{id}/discover` | GET | `?force=1` | `{endpoint_id, models, profile, discovered_at, stale}` |
| `/api/sessions` | GET | — | `{"sessions": [{id, created_at, updated_at, initial_prompt[:160], message_count, endpoint_id, model}]}` newest first |
| `/api/sessions` | POST | `{}` | `201` empty session (id only; first turn creates content) |
| `/api/sessions/{id}` | GET | — | full session JSON (§4.3) |
| `/api/sessions/{id}` | DELETE | — | `204` |
| `/api/chat/stream` | POST | §9.1 body | `text/event-stream` |
| `/api/chat/{session_id}/abort` | POST | — | `{"aborted": true}` |

### SSE event schema

Every event: `event: <type>\ndata: <single-line JSON>\n\n`.

| Type | Data |
|---|---|
| `start` | `{session_id, endpoint, model}` |
| `text_delta` | `{text}` |
| `tool_call` | `{id, name, arguments}` |
| `tool_result` | `{id, name, status: "ok"\|"error", elapsed_ms, truncated, preview}` (`preview` = first 200 chars of payload) |
| `gate` | `{gate_id, type, stage, questions, options}` |
| `usage` | `{prompt_tokens, completion_tokens, total_tokens, elapsed_s, finish_reason}` |
| `done` | `{session_id, gate_id?}` |
| `error` | `{code, message}` |

HTTP errors before streaming starts use normal JSON + status (400/404/409/502). Once streaming starts, all failures are `error` events followed by `done`.

## 12. Frontend

### 12.1 Components

```
App
 ├─ Header (brand, connection status, New chat)
 ├─ LeftPane (flex column)
 │   ├─ PromptPane (textarea; initial prompt; Submit button; read-only while streaming)
 │   ├─ Splitter (drag → --split %; collapse top/bottom buttons)
 │   └─ TranscriptPane (scrollable; renders messages, ToolCallCard, GateCard; FollowUpInput at bottom)
 └─ RightPane (collapsible)
     ├─ EndpointForm (select endpoint; add/edit: name, base_url, style, api_key, persist)
     ├─ DiscoveryPanel (model select, Refresh models, discovered_at, stale badge)
     ├─ SamplingControls ("Run settings": the ONLY place run values are edited — temperature slider+number, effort select, top_p, max_tokens,
     │                     presence/repeat penalties when the profile allows them, timeout, max_rounds, system prompt, stream toggle)
     ├─ CapabilityEditor ("Endpoint limits (advanced)", collapsed <details> at the bottom: capability limits only — temperature bounds, effort levels/style, max_tokens_max, supports_* flags, extra_params_allowed. No *_default fields; defaults are server-side switch-time fallbacks only. Endpoint editing is likewise collapsed under "Edit endpoint / add new".)
     ├─ ToolToggles (checkbox per tool, disabled if !supports_tools)
     ├─ GateProtocolToggle
     └─ SessionList (load / delete)
```

Layout (normative CSS): `.app { display: grid; grid-template-columns: 80fr 20fr; height: 100vh; }` (right pane collapses to 36px rail). `.left { display: flex; flex-direction: column; }` `.prompt-pane { height: var(--split, 50%); }` `.transcript { flex: 1; overflow-y: auto; }`. Colors reuse the CSS variables from `ui/index.html` (same slate/blue palette) for visual consistency.

### 12.2 Client state

One `useReducer` holding: `endpoints`, `selectedEndpointId`, `models`, `profile`, `settings`, `sessionId`, `messages` (render model), `gates`, `streaming`, `splitPct`, `panesCollapsed`. No keys in `localStorage`; UI prefs only (`splitPct`, collapsed flags, `tools_enabled`).

### 12.3 Streaming client (normative)

```js
async function sendTurn(turn) {
  const controller = new AbortController(); setAbort(controller);
  const res = await fetch("/api/chat/stream", {method: "POST", signal: controller.signal,
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({session_id, endpoint_id, model, settings, turn})});
  if (!res.ok) { showError(await res.json()); return; }
  const reader = res.body.getReader(), decoder = new TextDecoder(); let buf = "";
  while (true) {
    const {done, value} = await reader.read(); if (done) break;
    buf += decoder.decode(value, {stream: true});
    for (const chunk of buf.split("\n\n")) { buf = chunkAfterLastSeparator; parseEvent(chunk); }
  }
}
```

`parseEvent` dispatches on `event:` type: `text_delta` appends to the current assistant bubble; `tool_call`/`tool_result` render cards; `gate` renders a `GateCard` (questions, free-text input, **Go next** / **Redo** / **Skip** buttons); `done`/`error` clear `streaming`. Submit and follow-up send are disabled while `streaming`. Abort button calls `POST /api/chat/{id}/abort` and aborts the local `AbortController`.

## 13. Persistence

- Sessions: `drafts/prompt_test/<session_id>.json`, written atomically (write `<id>.json.tmp`, `os.replace`), under a single `threading.Lock`. Save points: after each appended user turn, after each completed assistant turn, on gate open, on `done`/`error`. Failed writes log server-side and do not break the stream.
- Session IDs: `uuid4().hex[:8]`. `initial_prompt` preview in the session list is truncated to 160 chars. Delete removes the file; deleting an unknown id → 404.

## 14. Security and constraints

- Bind `127.0.0.1` only (CLI `--host`/`--port`, default `8788`, mirroring `regtest_ui.py`'s flags).
- Keys exist only in server memory (and the optional `0600` file). Never logged, never echoed, never in `localStorage`.
- Request body cap 1 MiB; `timeout` default 300 s, clamp 5–900 s.
- Upstream URL trust: the operator supplies endpoints by design (same trust model as `evals/models.yaml`). No SSRF guard beyond `http(s)` scheme validation — documented limitation, acceptable for a localhost dev tool.
- No CORS headers; same-origin only.

## 15. Testing

`tests/test_prompt_test.py` (stdlib `unittest`, offline):

1. `build_openai_payload` / `build_anthropic_payload`: temperature clamping, effort styles (`reasoning_effort`, `output_config`, `thinking_budget`), tool translation, Anthropic system extraction + consecutive-`tool` merge.
2. Stream parsers: fixture SSE strings (OpenAI text + interleaved `tool_calls` fragments; Anthropic text + `input_json_delta` accumulation + `stop_reason: tool_use` vs `end_turn`) → expected `TurnResult`.
3. `discover`: OpenAI and Anthropic fixture bodies; cache hit; profile narrowing; 502 path.
4. `extract_gate` / `strip_gate_block`: valid `need_input`, valid `stage_gate`, malformed JSON, missing `questions`, prose-only → no gate.
5. Tool executors with stubbed registry functions (no real corpus DB): success, exception → `error` payload, 8000-char truncation.
6. `run_chat` with a fake `stream_or_post` and fake SSE sink: initial → assistant text; tool round → tool message → second turn; gate → `GateEvent` and no further model call; `MAX_ROUNDS` exceeded.
7. Endpoint registry: seeding from a fixture `models.yaml`, masking, duplicate-name 409, persisted-file round-trip with `0600` mode.

Manual live checklist (only with explicit owner approval): seeded `speedy` endpoint, one short prompt, streaming text; enable `search_corpus`, verify a tool card; emit a `need_input` gate from the prompt, answer it, verify the loop continues; switch to an Anthropic endpoint if credentials are available.

## 16. Implementation phases

1. **Core modules** — `prompt_test_providers.py`, `prompt_test_tools.py` + §15 tests 1–5. Exit: all offline tests pass.
2. **Server** — `prompt_test.py` (registry, sessions, SSE runner, abort) + tests 6–7. Exit: stubbed end-to-end chat against the real server via `urllib` in tests.
3. **UI** — `ui/prompt_test.html` (all §12 components). Exit: manual checklist passes against stubbed upstream responses served by a local fixture server.
4. **Live smoke** — one approved run against a local endpoint; record findings, update this spec if behavior diverges.

## 17. Open questions for review

1. Anthropic effort default `output_config` — confirm against the target API version before Phase 1; `thinking_budget` fallback is one profile-field change.
2. `lint_text` `mode` values: only `"readiness"` is special-cased in source; v1 passes `mode` through verbatim (default `"default"`). Confirm whether `"strict"` is a meaningful value.
3. Local llama.cpp models' function-calling reliability is unproven — if Phase 4 shows weak tool use, a context-injection fallback (tools run once pre-turn) may be added; v1 has none.
4. Port `8788` — confirm no conflict with other local services.