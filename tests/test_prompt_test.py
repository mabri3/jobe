from __future__ import annotations

import copy
import importlib.util
import json
import os
import stat
import sys
import tempfile
import threading
import types
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def _make_providers_stub():
    mod = types.ModuleType("prompt_test_providers")

    class ProviderError(Exception):
        def __init__(self, code, status, message):
            super().__init__(message)
            self.code = code
            self.status = status
            self.message = message

    mod.ProviderError = ProviderError
    mod._chat_responses = []
    mod._chat_calls = []
    mod._raise_provider_error = False

    def default_profile(style):
        return {
            "style": style,
            "temperature_min": 0.0,
            "temperature_max": 2.0,
            "temperature_default": 0.7,
            "effort_levels": ["none", "low", "medium", "high"],
            "effort_default": "medium",
            "effort_style": "reasoning_effort"
            if style != "anthropic"
            else "output_config",
            "max_tokens_default": 8192,
            "max_tokens_max": 32768,
            "supports_tools": True,
            "supports_streaming": True,
            "supports_system": True,
            "extra_params_allowed": ["top_p", "presence_penalty", "repeat_penalty"],
        }

    def local_profile():
        profile = default_profile("openai")
        profile["temperature_default"] = 0.0
        return profile

    def normalize_base_url(style, url):
        cleaned = str(url).strip().rstrip("/")
        if style == "anthropic" and cleaned.endswith("/v1"):
            cleaned = cleaned[:-3].rstrip("/")
        return cleaned

    def auth_headers(endpoint):
        if endpoint.get("style") == "anthropic":
            headers = {
                "Content-Type": "application/json",
                "anthropic-version": "2023-06-01",
            }
            if endpoint.get("api_key"):
                headers["x-api-key"] = endpoint["api_key"]
            return headers
        headers = {"Content-Type": "application/json"}
        if endpoint.get("api_key"):
            headers["Authorization"] = "Bearer %s" % endpoint["api_key"]
        return headers

    def discover(endpoint, *, force=False, opener=None, timeout=15):
        endpoint["models"] = [{"id": "fake-model"}]
        endpoint["discovered_at"] = "2026-12-30T00:00:00Z"
        return {
            "models": endpoint["models"],
            "profile": endpoint.get("profile") or {},
            "discovered_at": endpoint["discovered_at"],
            "stale": False,
        }

    def chat_stream(endpoint, settings, messages, tools, *, opener=None, timeout=300):
        mod._chat_calls.append(
            {
                "endpoint": endpoint,
                "settings": copy.deepcopy(settings),
                "messages": copy.deepcopy(messages),
                "tools": copy.deepcopy(tools),
                "timeout": timeout,
            }
        )
        if mod._raise_provider_error:
            raise ProviderError("upstream_http", 500, "boom")
        if mod._chat_responses:
            result = mod._chat_responses.pop(0)
        else:
            result = {
                "text": "Hello",
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                },
            }
        text = result.get("text") or ""
        if text:
            yield {"type": "text_delta", "text": text}
        yield {"type": "result", "result": result}

    mod.default_profile = default_profile
    mod.local_profile = local_profile
    mod.normalize_base_url = normalize_base_url
    mod.auth_headers = auth_headers
    mod.discover = discover
    mod.chat_stream = chat_stream
    mod.EFFORT_BUDGETS = {
        "low": 1024,
        "medium": 4096,
        "high": 16384,
        "xhigh": 32000,
        "max": 64000,
    }
    return mod


def _make_tools_stub():
    mod = types.ModuleType("prompt_test_tools")
    mod._execute_calls = []

    def _executor(arguments, ctx):
        return {"hits": []}

    mod.TOOL_REGISTRY = {
        "search_corpus": {
            "name": "search_corpus",
            "description": "Search corpus",
            "input_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            "executor": _executor,
        },
        "load_authority_bundle": {
            "name": "load_authority_bundle",
            "description": "Load authority",
            "input_schema": {
                "type": "object",
                "properties": {"authority_id": {"type": "string"}},
                "required": ["authority_id"],
            },
            "executor": _executor,
        },
        "lint_text": {
            "name": "lint_text",
            "description": "Lint text",
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            "executor": _executor,
        },
    }

    def get_tool_definitions(names):
        return [
            {
                "name": mod.TOOL_REGISTRY[name]["name"],
                "description": mod.TOOL_REGISTRY[name]["description"],
                "input_schema": mod.TOOL_REGISTRY[name]["input_schema"],
            }
            for name in names
            if name in mod.TOOL_REGISTRY
        ]

    def execute_tool(name, arguments, ctx):
        mod._execute_calls.append(
            {"name": name, "arguments": copy.deepcopy(arguments), "ctx": ctx}
        )
        return {
            "status": "ok",
            "payload": '{"hits": []}',
            "elapsed_ms": 1.5,
            "truncated": False,
        }

    mod.get_tool_definitions = get_tool_definitions
    mod.execute_tool = execute_tool
    return mod


def _make_local_pipeline_stub():
    mod = types.ModuleType("local_pipeline")

    class FakePool:
        probed = False

        def __init__(self, endpoints):
            self.endpoints = endpoints

        @classmethod
        def from_env(cls, spec, *, models_yaml=None, **kwargs):
            return cls(
                [
                    {
                        "name": "speedy",
                        "base_url": "http://100.102.244.85:8080/v1",
                        "slots": 4,
                        "api_key": "secret1234",
                        "timeout": 900,
                    },
                    {
                        "name": "q",
                        "base_url": "http://100.90.250.29:8080/v1",
                        "slots": 3,
                        "api_key": None,
                        "timeout": 900,
                    },
                ]
            )

        def probe_endpoints(self, **kwargs):
            FakePool.probed = True
            return {}

    mod.ResilientEndpointPool = FakePool
    return mod


providers_stub = _make_providers_stub()
tools_stub = _make_tools_stub()
local_pipeline_stub = _make_local_pipeline_stub()
sys.modules["prompt_test_providers"] = providers_stub
sys.modules["prompt_test_tools"] = tools_stub
sys.modules["local_pipeline"] = local_pipeline_stub

_spec = importlib.util.spec_from_file_location(
    "prompt_test", ROOT / "scripts" / "prompt_test.py"
)
prompt_test = importlib.util.module_from_spec(_spec)
sys.modules["prompt_test"] = prompt_test
_spec.loader.exec_module(prompt_test)


def make_result(text="", tool_calls=None, usage=None, finish_reason="stop"):
    return {
        "text": text,
        "tool_calls": tool_calls or [],
        "finish_reason": finish_reason,
        "usage": usage
        or {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
    }


def default_settings(**overrides):
    settings = {
        "model": "fake-model",
        "temperature": 0.0,
        "effort": "medium",
        "top_p": None,
        "presence_penalty": None,
        "repeat_penalty": None,
        "max_tokens": 8192,
        "system_prompt": "",
        "gate_protocol": False,
        "tools_enabled": [],
        "timeout": 300,
    }
    settings.update(overrides)
    return settings


class PromptTestCase(unittest.TestCase):
    def setUp(self):
        providers_stub._chat_responses = []
        providers_stub._chat_calls = []
        providers_stub._raise_provider_error = False
        tools_stub._execute_calls = []
        local_pipeline_stub.ResilientEndpointPool.probed = False
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.persisted = self.tmp / "persisted.json"
        self.sessions_dir = self.tmp / "sessions"

    def tearDown(self):
        self._tmp.cleanup()

    def make_registry(self):
        registry = prompt_test.EndpointRegistry(persisted_path=self.persisted)
        registry.add_seeded(
            id="seed:speedy",
            name="speedy",
            style="openai",
            base_url="http://100.102.244.85:8080/v1",
            api_key="secret1234",
            timeout=900,
            profile=providers_stub.local_profile(),
            source="models.yaml",
        )
        return registry

    def make_state(self):
        registry = self.make_registry()
        sessions = prompt_test.SessionStore(self.sessions_dir)
        state = prompt_test.PromptTestState(
            registry,
            sessions,
            tool_ctx={
                "corpus_dir": self.tmp / "corpus",
                "db_path": self.tmp / "corpus" / ".corpus_index.sqlite",
            },
        )
        return state

    def collect(self, state, req):
        return list(prompt_test.run_chat(state, req))

    def initial_req(self, state, **settings_overrides):
        return {
            "session_id": None,
            "endpoint_id": "seed:speedy",
            "model": "fake-model",
            "settings": default_settings(**settings_overrides),
            "turn": {"kind": "initial", "prompt": "Hello prompt"},
        }


class TestRegistry(PromptTestCase):
    def test_seed_registry_and_masking(self):
        registry = prompt_test.seed_registry(
            models_yaml=self.tmp / "models.yaml", persisted_path=self.persisted
        )
        speedy = registry.get("seed:speedy")
        self.assertIsNotNone(speedy)
        self.assertEqual(speedy["api_key"], "secret1234")
        self.assertEqual(speedy["source"], "models.yaml")
        self.assertEqual(speedy["style"], "openai")
        self.assertEqual(speedy["profile"]["temperature_default"], 0.0)
        self.assertFalse(local_pipeline_stub.ResilientEndpointPool.probed)
        masked = {e["id"]: e for e in registry.list_masked()}
        self.assertEqual(masked["seed:speedy"]["api_key"], "••••1234")
        self.assertTrue(masked["seed:speedy"]["api_key_set"])
        self.assertEqual(masked["seed:q"]["api_key"], "")
        self.assertFalse(masked["seed:q"]["api_key_set"])

    def test_duplicate_name(self):
        registry = self.make_registry()
        with self.assertRaises(ValueError):
            registry.add(
                name="speedy",
                base_url="http://127.0.0.1:9999/v1",
                style="openai",
                api_key="",
            )

    def test_persisted_round_trip_and_mode(self):
        registry = prompt_test.EndpointRegistry(persisted_path=self.persisted)
        added = registry.add(
            name="custom",
            base_url="https://example.com/v1",
            style="openai",
            api_key="abcdef1234",
            persist=True,
        )
        registry.save_persisted()
        self.assertTrue(self.persisted.exists())
        self.assertEqual(stat.S_IMODE(self.persisted.stat().st_mode), 0o600)
        fresh = prompt_test.EndpointRegistry(persisted_path=self.persisted)
        self.assertEqual(fresh.load_persisted(), 1)
        loaded = fresh.get(added["id"])
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["api_key"], "abcdef1234")
        self.assertEqual(loaded["name"], "custom")

    def test_load_persisted_malformed_never_crashes(self):
        self.persisted.write_text("{not json", encoding="utf-8")
        self.assertEqual(
            prompt_test.EndpointRegistry(
                persisted_path=self.persisted
            ).load_persisted(),
            0,
        )
        self.persisted.write_text(
            json.dumps(
                {
                    "endpoints": [
                        {"name": "good", "base_url": "http://x/v1", "style": "openai"},
                        {"bad": True},
                        "nope",
                    ]
                }
            ),
            encoding="utf-8",
        )
        registry = prompt_test.EndpointRegistry(persisted_path=self.persisted)
        self.assertEqual(registry.load_persisted(), 1)
        self.assertIsNotNone(registry.get(next(iter(registry._endpoints))))

    def test_update_api_key_and_profile_validation(self):
        registry = self.make_registry()
        updated = registry.update("seed:speedy", api_key="")
        self.assertEqual(updated["api_key"], "secret1234")
        updated = registry.update("seed:speedy", api_key="newkey9999")
        self.assertEqual(updated["api_key"], "newkey9999")
        with self.assertRaises(ValueError):
            registry.update("seed:speedy", profile={"bogus_key": 1})
        updated = registry.update("seed:speedy", profile={"temperature_default": 0.5})
        self.assertEqual(updated["profile"]["temperature_default"], 0.5)


class TestSessionsAndGates(PromptTestCase):
    def test_session_store_save_load_list_delete(self):
        store = prompt_test.SessionStore(self.sessions_dir)
        session = store.create()
        self.assertEqual(len(session["id"]), 8)
        session["initial_prompt"] = "x" * 200
        session["messages"] = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "yo"},
        ]
        session["settings"] = {"endpoint_id": "seed:speedy", "model": "fake-model"}
        store.save(session)
        loaded = store.load(session["id"])
        self.assertEqual(loaded["initial_prompt"], "x" * 200)
        summaries = store.list_summaries()
        self.assertEqual(len(summaries), 1)
        self.assertEqual(len(summaries[0]["initial_prompt"]), 160)
        self.assertEqual(summaries[0]["message_count"], 2)
        self.assertEqual(summaries[0]["endpoint_id"], "seed:speedy")
        self.assertTrue(store.delete(session["id"]))
        self.assertIsNone(store.load(session["id"]))
        self.assertFalse(store.delete(session["id"]))
        self.assertFalse(store.delete("unknown"))

    def test_extract_and_strip_gate(self):
        text = 'Before\n```need_input\n{"type": "need_input", "stage": "Stage 2", "questions": ["Which?"]}\n```\nAfter'
        gate = prompt_test.extract_gate(text)
        self.assertEqual(gate["type"], "need_input")
        self.assertEqual(gate["stage"], "Stage 2")
        self.assertEqual(gate["options"], ["go_next", "redo", "skip"])
        self.assertEqual(prompt_test.strip_gate_block(text), "Before\n\nAfter")
        self.assertIsNone(prompt_test.extract_gate("```need_input\n{bad json}\n```"))
        self.assertIsNone(
            prompt_test.extract_gate(
                '```need_input\n{"type": "need_input", "questions": []}\n```'
            )
        )
        self.assertIsNone(prompt_test.extract_gate("plain prose only"))
        stage = prompt_test.extract_gate(
            '```need_input\n{"type": "stage_gate", "questions": ["Done?"], "options": ["go_next"]}\n```'
        )
        self.assertEqual(stage["options"], ["go_next"])

    def test_extract_gate_single_line_form(self):
        # Regression: endpoint m emits the sentinel on one line
        # (```need_input { ... }```); the old regex required a newline
        # after the fence and missed it live.
        text = (
            '```need_input { "type": "stage_gate", '
            '"stage": "Stage 1: classify the product class", '
            '"questions": ["Product class classified as wallet. Proceed?"], '
            '"options": ["go_next", "redo", "skip"] }```'
        )
        gate = prompt_test.extract_gate(text)
        self.assertEqual(gate["type"], "stage_gate")
        self.assertEqual(gate["stage"], "Stage 1: classify the product class")
        self.assertEqual(
            gate["questions"], ["Product class classified as wallet. Proceed?"]
        )
        self.assertEqual(prompt_test.strip_gate_block(text), "")
        # Trailing prose after a single-line block is preserved.
        self.assertEqual(
            prompt_test.strip_gate_block(text + "\nProceeding."), "Proceeding."
        )

    def test_append_user_turn_initial_and_followup(self):
        session = {"messages": [], "gates": []}
        msg = prompt_test.append_user_turn(
            session, {"kind": "initial", "prompt": "First"}
        )
        self.assertEqual(msg, {"role": "user", "content": "First"})
        self.assertEqual(session["initial_prompt"], "First")
        msg = prompt_test.append_user_turn(
            session, {"kind": "followup", "text": "Next"}
        )
        self.assertEqual(msg["content"], "Next")

    def _gate_session(self, gate):
        return {"messages": [], "gates": [gate], "initial_prompt": ""}

    def test_gate_reply_formatting_all_actions(self):
        cases = [
            (
                {
                    "gate_id": "g1",
                    "status": "open",
                    "type": "stage_gate",
                    "stage": "Stage 2",
                    "questions": ["?"],
                },
                {
                    "kind": "gate_reply",
                    "gate_id": "g1",
                    "action": "go_next",
                    "text": "",
                },
                "[Gate reply: go_next (stage: Stage 2)] Advance to the next stage.",
            ),
            (
                {
                    "gate_id": "g1",
                    "status": "open",
                    "type": "stage_gate",
                    "stage": None,
                    "questions": ["?"],
                },
                {"kind": "gate_reply", "gate_id": "g1", "action": "skip"},
                "[Gate reply: skip] Skip to the next stage.",
            ),
            (
                {
                    "gate_id": "g1",
                    "status": "open",
                    "type": "stage_gate",
                    "stage": "Stage 1",
                    "questions": ["?"],
                },
                {
                    "kind": "gate_reply",
                    "gate_id": "g1",
                    "action": "redo",
                    "text": "fix citations",
                },
                "[Gate reply: redo (stage: Stage 1)] Revise the previous stage more carefully. fix citations",
            ),
            (
                {
                    "gate_id": "g1",
                    "status": "open",
                    "type": "need_input",
                    "stage": None,
                    "questions": ["?"],
                },
                {
                    "kind": "gate_reply",
                    "gate_id": "g1",
                    "action": "answer",
                    "text": "Use Reg E",
                },
                "[Gate reply: answer] Use Reg E",
            ),
        ]
        for gate, turn, expected in cases:
            session = self._gate_session(copy.deepcopy(gate))
            msg = prompt_test.append_user_turn(session, turn)
            self.assertEqual(msg["content"], expected)
            self.assertEqual(session["gates"][0]["status"], "answered")
            self.assertEqual(session["gates"][0]["reply"]["action"], turn["action"])
        session = self._gate_session(
            {
                "gate_id": "g1",
                "status": "answered",
                "type": "need_input",
                "questions": ["?"],
            }
        )
        self.assertIsNone(
            prompt_test.append_user_turn(
                session, {"kind": "gate_reply", "gate_id": "g1", "action": "go_next"}
            )
        )
        self.assertEqual(session["messages"], [])


class TestRunChat(PromptTestCase):
    def test_run_chat_initial_text_turn(self):
        state = self.make_state()
        providers_stub._chat_responses = [make_result(text="Hello world")]
        events = self.collect(state, self.initial_req(state))
        self.assertEqual(
            [e["event"] for e in events], ["start", "text_delta", "usage", "done"]
        )
        self.assertEqual(events[0]["data"]["model"], "fake-model")
        self.assertEqual(events[1]["data"]["text"], "Hello world")
        session = state.sessions.load(events[0]["data"]["session_id"])
        self.assertEqual(session["initial_prompt"], "Hello prompt")
        self.assertEqual(
            [m["role"] for m in session["messages"]], ["user", "assistant"]
        )
        self.assertEqual(session["usage"]["total_tokens"], 7)

    def test_run_chat_tool_round(self):
        state = self.make_state()
        providers_stub._chat_responses = [
            make_result(
                text="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "search_corpus",
                        "arguments": {"query": "reg e"},
                    }
                ],
                finish_reason="tool_calls",
            ),
            make_result(text="Done"),
        ]
        events = self.collect(
            state, self.initial_req(state, tools_enabled=["search_corpus"])
        )
        self.assertEqual(
            [e["event"] for e in events],
            ["start", "tool_call", "tool_result", "text_delta", "usage", "done"],
        )
        self.assertEqual(events[2]["data"]["preview"], '{"hits": []}')
        self.assertEqual(len(providers_stub._chat_calls), 2)
        second_messages = providers_stub._chat_calls[1]["messages"]
        tool_messages = [m for m in second_messages if m["role"] == "tool"]
        self.assertEqual(len(tool_messages), 1)
        self.assertEqual(tool_messages[0]["tool_call_id"], "call_1")
        self.assertEqual(tool_messages[0]["content"], '{"hits": []}')
        session = state.sessions.load(events[0]["data"]["session_id"])
        self.assertTrue(
            any(
                m.get("tool_calls")
                for m in session["messages"]
                if m["role"] == "assistant"
            )
        )

    def test_run_chat_gate_stops_loop(self):
        state = self.make_state()
        gate_text = 'Ready?\n```need_input\n{"type": "stage_gate", "stage": "Stage 2", "questions": ["Continue?"]}\n```'
        providers_stub._chat_responses = [make_result(text=gate_text)]
        events = self.collect(state, self.initial_req(state))
        self.assertEqual(
            [e["event"] for e in events], ["start", "text_delta", "gate", "done"]
        )
        self.assertEqual(events[2]["data"]["gate_id"], "g1")
        self.assertEqual(events[2]["data"]["stage"], "Stage 2")
        self.assertEqual(len(providers_stub._chat_calls), 1)
        session = state.sessions.load(events[0]["data"]["session_id"])
        self.assertEqual(session["gates"][0]["status"], "open")
        self.assertNotIn("need_input", session["messages"][-1]["content"])

    def test_run_chat_max_rounds(self):
        # Configurable via settings.max_rounds (default MAX_ROUNDS = 25);
        # use a small cap here so the loop trips after exactly 2 upstream calls.
        state = self.make_state()
        providers_stub._chat_responses = [
            make_result(
                text="",
                tool_calls=[
                    {
                        "id": "c%d" % i,
                        "name": "search_corpus",
                        "arguments": {"query": "x"},
                    }
                ],
                finish_reason="tool_calls",
            )
            for i in range(3)
        ]
        events = self.collect(
            state,
            self.initial_req(state, tools_enabled=["search_corpus"], max_rounds=2),
        )
        self.assertEqual(events[-2]["event"], "error")
        self.assertEqual(events[-2]["data"]["code"], "max_rounds")
        self.assertIn("2 rounds", events[-2]["data"]["message"])
        self.assertEqual(events[-1]["event"], "done")
        self.assertEqual(len(providers_stub._chat_calls), 2)
        self.assertEqual(prompt_test.MAX_ROUNDS, 25)

    def test_validate_settings_max_rounds(self):
        profile = (
            prompt_test.local_profile() if hasattr(prompt_test, "local_profile") else {}
        )
        with self.assertRaises(ValueError):
            prompt_test.validate_settings({"max_rounds": 0}, profile)
        with self.assertRaises(ValueError):
            prompt_test.validate_settings({"max_rounds": 101}, profile)
        with self.assertRaises(ValueError):
            prompt_test.validate_settings({"max_rounds": 2.5}, profile)
        prompt_test.validate_settings({"max_rounds": 1}, profile)
        prompt_test.validate_settings({"max_rounds": 100}, profile)
        prompt_test.validate_settings({}, profile)

    def test_run_chat_provider_error(self):
        state = self.make_state()
        providers_stub._raise_provider_error = True
        events = self.collect(state, self.initial_req(state))
        self.assertEqual([e["event"] for e in events], ["start", "error", "done"])
        self.assertEqual(events[1]["data"]["code"], "upstream_http")

    def test_validate_settings_bounds(self):
        profile = providers_stub.local_profile()
        prompt_test.validate_settings(default_settings(), profile)
        # Blank max_tokens (None = provider max) is valid.
        prompt_test.validate_settings(default_settings(max_tokens=None), profile)
        for bad in [
            default_settings(temperature=3.0),
            default_settings(temperature=-1.0),
            default_settings(effort="ultra"),
            default_settings(max_tokens=0),
            default_settings(max_tokens=999999),
            default_settings(tools_enabled=["nope_tool"]),
            default_settings(timeout=1),
            default_settings(timeout=1000),
        ]:
            with self.assertRaises(ValueError, msg=str(bad)):
                prompt_test.validate_settings(bad, profile)


class TestHTTP(PromptTestCase):
    def test_http_smoke(self):
        state = self.make_state()
        server = ThreadingHTTPServer(("127.0.0.1", 0), prompt_test.make_handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = "http://127.0.0.1:%d" % server.server_address[1]
            with urllib.request.urlopen(base + "/api/endpoints", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                body = resp.read().decode("utf-8")
                self.assertNotIn("secret1234", body)
                self.assertIn("••••1234", body)
                self.assertEqual(len(json.loads(body)["endpoints"]), 1)
            with urllib.request.urlopen(base + "/", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn(
                    "<html", resp.read().decode("utf-8", errors="ignore").lower()
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_chat_stream_connection_closes(self):
        # Regression: SSE has no Content-Length, so an HTTP/1.1 keep-alive
        # request must be answered with Connection: close, otherwise the
        # handler waits for the next request and the client never sees EOF
        # (observed live against endpoint m: events arrived, read() hung).
        state = self.make_state()
        server = ThreadingHTTPServer(("127.0.0.1", 0), prompt_test.make_handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = "http://127.0.0.1:%d" % server.server_address[1]
            body = json.dumps(
                {
                    "session_id": None,
                    "endpoint_id": "seed:speedy",
                    "model": "fake-model",
                    "settings": default_settings(),
                    "turn": {"kind": "initial", "prompt": "Hello prompt"},
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                base + "/api/chat/stream",
                data=body,
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                self.assertEqual(resp.headers.get("Connection"), "close")
                payload = resp.read().decode("utf-8")  # EOF only if server closes
            self.assertIn("event: start", payload)
            self.assertIn("event: text_delta", payload)
            self.assertIn("event: done", payload)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
