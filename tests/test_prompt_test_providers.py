from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import prompt_test_providers as pp  # noqa: E402


def make_endpoint(
    style="openai",
    base_url="http://example.test/v1",
    api_key="secret-key",
    profile=None,
):
    if profile is None:
        profile = pp.default_profile(style)
    return {
        "id": "test:1",
        "name": "test",
        "style": style,
        "base_url": base_url,
        "api_key": api_key,
        "profile": profile,
        "models": [],
        "discovered_at": None,
        "source": "test",
        "timeout": 15,
    }


def make_settings(**overrides):
    settings = {
        "model": "test-model",
        "temperature": 0.5,
        "effort": "medium",
        "top_p": None,
        "presence_penalty": None,
        "repeat_penalty": None,
        "max_tokens": 8192,
        "system_prompt": "",
        "gate_protocol": True,
        "tools_enabled": [],
        "stream": False,
    }
    settings.update(overrides)
    return settings


class FakeResponse:
    def __init__(self, body, status=200):
        self._body = (
            body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        )
        self.status = status

    def read(self):
        return self._body

    def getcode(self):
        return self.status


class FakeStreamResponse:
    def __init__(self, lines):
        self._lines = list(lines)
        self.status = 200
        self.closed = False

    def __iter__(self):
        return iter(self._lines)

    def getcode(self):
        return self.status

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append((request, timeout))
        return self.handler(request, timeout)


def json_handler(body, status=200):
    def handler(request, timeout=None):
        return FakeResponse(body, status=status)

    return handler


def raising_handler(exc):
    def handler(request, timeout=None):
        raise exc

    return handler


def http_error_handler(status=401, body=b"unauthorized"):
    def handler(request, timeout=None):
        raise urllib.error.HTTPError("http://x", status, "err", {}, io.BytesIO(body))

    return handler


class TestHeadersAndProfiles(unittest.TestCase):
    def test_auth_headers_openai(self):
        self.assertEqual(
            pp.auth_headers(make_endpoint("openai")),
            {"Content-Type": "application/json", "Authorization": "Bearer secret-key"},
        )

    def test_auth_headers_openai_no_key(self):
        headers = pp.auth_headers(make_endpoint("openai", api_key=""))
        self.assertNotIn("Authorization", headers)

    def test_auth_headers_anthropic(self):
        self.assertEqual(
            pp.auth_headers(
                make_endpoint("anthropic", base_url="https://api.anthropic.com")
            ),
            {
                "Content-Type": "application/json",
                "anthropic-version": "2023-06-01",
                "x-api-key": "secret-key",
            },
        )

    def test_normalize_base_url(self):
        self.assertEqual(
            pp.normalize_base_url("openai", "http://h/v1///"), "http://h/v1"
        )
        self.assertEqual(
            pp.normalize_base_url("anthropic", "https://api.anthropic.com/v1/"),
            "https://api.anthropic.com",
        )
        self.assertEqual(
            pp.normalize_base_url("anthropic", "https://api.anthropic.com"),
            "https://api.anthropic.com",
        )
        self.assertEqual(
            pp.normalize_base_url("anthropic", "https://api.anthropic.com/v1"),
            "https://api.anthropic.com",
        )

    def test_default_and_local_profiles(self):
        openai = pp.default_profile("openai")
        self.assertEqual(openai["effort_style"], "reasoning_effort")
        self.assertEqual(openai["temperature_default"], 0.7)
        self.assertEqual(openai["max_tokens_default"], 8192)
        self.assertTrue(openai["supports_tools"])
        anthropic = pp.default_profile("anthropic")
        self.assertEqual(anthropic["effort_style"], "output_config")
        local = pp.local_profile()
        self.assertEqual(local["temperature_min"], 0.0)
        self.assertEqual(local["temperature_max"], 2.0)
        self.assertEqual(local["temperature_default"], 0.0)
        self.assertEqual(
            local["effort_levels"], ["none", "off", "low", "medium", "high", "xhigh"]
        )
        self.assertEqual(local["effort_default"], "medium")
        self.assertEqual(local["max_tokens_default"], 8192)
        self.assertEqual(
            local["extra_params_allowed"],
            ["top_p", "presence_penalty", "repeat_penalty"],
        )


class TestMergeProfile(unittest.TestCase):
    def test_anthropic_narrows_effort_preserving_order(self):
        profile = pp.default_profile("anthropic")
        profile["effort_levels"] = ["none", "low", "medium", "high", "xhigh", "max"]
        merged = pp.merge_discovered_profile(
            profile, [{"id": "m", "capabilities": {"effort": ["high", "low", "max"]}}]
        )
        self.assertEqual(merged["effort_levels"], ["low", "high", "max"])
        self.assertEqual(
            profile["effort_levels"], ["none", "low", "medium", "high", "xhigh", "max"]
        )
        self.assertEqual(merged["temperature_max"], profile["temperature_max"])

    def test_max_tokens_max_only_when_none(self):
        profile = pp.default_profile("anthropic")
        profile["max_tokens_max"] = None
        merged = pp.merge_discovered_profile(
            profile, [{"id": "m", "max_tokens": 200000}]
        )
        self.assertEqual(merged["max_tokens_max"], 200000)
        profile["max_tokens_max"] = 32768
        merged = pp.merge_discovered_profile(
            profile, [{"id": "m", "max_tokens": 200000}]
        )
        self.assertEqual(merged["max_tokens_max"], 32768)

    def test_openai_profile_never_narrowed(self):
        profile = pp.default_profile("openai")
        merged = pp.merge_discovered_profile(
            profile,
            [{"id": "m", "max_tokens": 123, "capabilities": {"effort": ["low"]}}],
        )
        self.assertEqual(merged, profile)


class TestOpenAIPayload(unittest.TestCase):
    def test_temperature_and_max_tokens_bounds(self):
        ep = make_endpoint()
        payload = pp.build_openai_payload(
            ep, make_settings(temperature=9.0, max_tokens=1024), [], []
        )
        self.assertNotIn("temperature", payload)
        # Values below the profile default are still sent (only the cap binds).
        self.assertEqual(payload["max_tokens"], 1024)
        payload = pp.build_openai_payload(
            ep, make_settings(temperature=0.5, max_tokens=8192), [], []
        )
        self.assertEqual(payload["temperature"], 0.5)
        self.assertEqual(payload["max_tokens"], 8192)
        payload = pp.build_openai_payload(ep, make_settings(max_tokens=999999), [], [])
        self.assertNotIn("max_tokens", payload)

    def test_max_tokens_blank_means_provider_max(self):
        ep = make_endpoint()
        # OpenAI-compatible: blank omits the field entirely.
        payload = pp.build_openai_payload(ep, make_settings(max_tokens=None), [], [])
        self.assertNotIn("max_tokens", payload)
        # Anthropic requires max_tokens: blank falls back to the profile
        # cap when known, else the profile default.
        ep_a = make_endpoint("anthropic", base_url="https://api.anthropic.com")
        ep_a["profile"] = dict(ep_a["profile"], max_tokens_max=64000)
        payload = pp.build_anthropic_payload(
            ep_a, make_settings(max_tokens=None), [], []
        )
        self.assertEqual(payload["max_tokens"], 64000)
        ep_a["profile"] = dict(ep_a["profile"], max_tokens_max=None)
        payload = pp.build_anthropic_payload(
            ep_a, make_settings(max_tokens=None), [], []
        )
        self.assertEqual(payload["max_tokens"], 8192)
        # An explicit Anthropic value passes through untouched.
        payload = pp.build_anthropic_payload(
            ep_a, make_settings(max_tokens=4096), [], []
        )
        self.assertEqual(payload["max_tokens"], 4096)

    def test_effort_reasoning_and_none(self):
        ep = make_endpoint()
        self.assertEqual(
            pp.build_openai_payload(ep, make_settings(effort="high"), [], [])[
                "reasoning_effort"
            ],
            "high",
        )
        self.assertNotIn(
            "reasoning_effort",
            pp.build_openai_payload(ep, make_settings(effort="none"), [], []),
        )

    def test_extra_params_only_when_allowed(self):
        ep = make_endpoint()
        payload = pp.build_openai_payload(
            ep,
            make_settings(top_p=0.9, presence_penalty=0.1, repeat_penalty=1.05),
            [],
            [],
        )
        self.assertEqual(payload["top_p"], 0.9)
        self.assertEqual(payload["presence_penalty"], 0.1)
        self.assertEqual(payload["repeat_penalty"], 1.05)
        ep["profile"] = dict(ep["profile"], extra_params_allowed=[])
        payload = pp.build_openai_payload(ep, make_settings(top_p=0.9), [], [])
        self.assertNotIn("top_p", payload)

    def test_tools_and_messages(self):
        ep = make_endpoint()
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "c1", "name": "search_corpus", "arguments": {"query": "x"}}
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "c1",
                "name": "search_corpus",
                "content": "{}",
            },
        ]
        tools = [
            {
                "name": "search_corpus",
                "description": "d",
                "input_schema": {"type": "object"},
            }
        ]
        payload = pp.build_openai_payload(ep, make_settings(), messages, tools)
        self.assertEqual(payload["messages"][0], {"role": "system", "content": "sys"})
        assistant = payload["messages"][2]
        self.assertIsNone(assistant["content"])
        self.assertEqual(assistant["tool_calls"][0]["type"], "function")
        self.assertEqual(
            json.loads(assistant["tool_calls"][0]["function"]["arguments"]),
            {"query": "x"},
        )
        self.assertEqual(
            payload["messages"][3],
            {"role": "tool", "tool_call_id": "c1", "content": "{}"},
        )
        self.assertEqual(payload["tool_choice"], "auto")
        self.assertEqual(
            payload["tools"],
            [
                {
                    "type": "function",
                    "function": {
                        "name": "search_corpus",
                        "description": "d",
                        "parameters": {"type": "object"},
                    },
                }
            ],
        )
        ep["profile"] = dict(ep["profile"], supports_tools=False)
        self.assertNotIn(
            "tools", pp.build_openai_payload(ep, make_settings(), messages, tools)
        )


class TestAnthropicPayload(unittest.TestCase):
    def test_system_extraction_and_output_config(self):
        ep = make_endpoint("anthropic", base_url="https://api.anthropic.com")
        messages = [
            {"role": "system", "content": "be helpful"},
            {"role": "system", "content": ""},
            {"role": "user", "content": "hi"},
        ]
        payload = pp.build_anthropic_payload(
            ep, make_settings(effort="high"), messages, []
        )
        self.assertEqual(payload["system"], ["be helpful"])
        self.assertEqual(
            payload["messages"],
            [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
        )
        self.assertEqual(payload["output_config"], {"effort": "high"})
        self.assertEqual(payload["max_tokens"], 8192)

    def test_thinking_budget(self):
        ep = make_endpoint("anthropic", base_url="https://api.anthropic.com")
        ep["profile"] = dict(ep["profile"], effort_style="thinking_budget")
        payload = pp.build_anthropic_payload(ep, make_settings(effort="high"), [], [])
        self.assertEqual(
            payload["thinking"], {"type": "enabled", "budget_tokens": 16384}
        )
        payload = pp.build_anthropic_payload(ep, make_settings(effort="none"), [], [])
        self.assertNotIn("thinking", payload)

    def test_consecutive_tool_merge_and_assistant_tool_use(self):
        ep = make_endpoint("anthropic", base_url="https://api.anthropic.com")
        messages = [
            {
                "role": "assistant",
                "content": "looking",
                "tool_calls": [
                    {"id": "1", "name": "search_corpus", "arguments": {"query": "a"}},
                    {"id": "2", "name": "lint_text", "arguments": {"text": "b"}},
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "1",
                "name": "search_corpus",
                "content": "r1",
            },
            {"role": "tool", "tool_call_id": "2", "name": "lint_text", "content": "r2"},
            {"role": "user", "content": "next"},
        ]
        tools = [
            {
                "name": "search_corpus",
                "description": "d",
                "input_schema": {"type": "object"},
            }
        ]
        payload = pp.build_anthropic_payload(ep, make_settings(), messages, tools)
        self.assertEqual(len(payload["messages"]), 3)
        self.assertEqual(
            payload["messages"][0]["content"][0], {"type": "text", "text": "looking"}
        )
        self.assertEqual(
            payload["messages"][0]["content"][1],
            {
                "type": "tool_use",
                "id": "1",
                "name": "search_corpus",
                "input": {"query": "a"},
            },
        )
        self.assertEqual(payload["messages"][1]["role"], "user")
        self.assertEqual(
            payload["messages"][1]["content"],
            [
                {"type": "tool_result", "tool_use_id": "1", "content": "r1"},
                {"type": "tool_result", "tool_use_id": "2", "content": "r2"},
            ],
        )
        self.assertEqual(
            payload["tools"],
            [
                {
                    "name": "search_corpus",
                    "description": "d",
                    "input_schema": {"type": "object"},
                }
            ],
        )


class TestStreamParsers(unittest.TestCase):
    def test_openai_text_and_tool_fragments(self):
        def data(payload):
            return "data: " + json.dumps(payload)

        lines = [
            data({"choices": [{"delta": {"content": "Hel"}, "finish_reason": None}]}),
            data(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "c1",
                                        "function": {
                                            "name": "search_corpus",
                                            "arguments": json.dumps({"query": "Reg E"})[
                                                :-1
                                            ],
                                        },
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                }
            ),
            data(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {"arguments": ', "top": 2}'},
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                }
            ),
            data(
                {
                    "choices": [{"delta": {}, "finish_reason": "tool_calls"}],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                    },
                }
            ),
            "data: [DONE]",
        ]
        events = list(pp.parse_openai_stream(lines))
        self.assertEqual(events[0], {"type": "text_delta", "text": "Hel"})
        self.assertEqual(events[-1]["type"], "result")
        result = events[-1]["result"]
        self.assertEqual(result["text"], "Hel")
        self.assertEqual(result["finish_reason"], "tool_calls")
        self.assertEqual(
            result["tool_calls"],
            [
                {
                    "id": "c1",
                    "name": "search_corpus",
                    "arguments": {"query": "Reg E", "top": 2},
                }
            ],
        )
        self.assertEqual(
            result["usage"],
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )

    def test_openai_tool_calls_only_on_tool_calls_finish(self):
        lines = [
            'data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "x", "arguments": "{}"}}]}, "finish_reason": "stop"}]}',
            "data: [DONE]",
        ]
        result = list(pp.parse_openai_stream(lines))[-1]["result"]
        self.assertEqual(result["tool_calls"], [])

    def test_anthropic_tool_use(self):
        lines = [
            'data: {"type": "message_start", "message": {"usage": {"input_tokens": 7, "output_tokens": 1}}}',
            'data: {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}',
            'data: {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi "}}',
            'data: {"type": "content_block_stop", "index": 0}',
            'data: {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1", "name": "search_corpus"}}',
            'data: {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{\\"query\\": "}}',
            'data: {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "\\"Reg E\\"}"}}',
            'data: {"type": "content_block_stop", "index": 1}',
            'data: {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 9}}',
            'data: {"type": "message_stop"}',
        ]
        events = list(pp.parse_anthropic_stream(lines))
        self.assertEqual(events[0], {"type": "text_delta", "text": "Hi "})
        result = events[-1]["result"]
        self.assertEqual(result["text"], "Hi ")
        self.assertEqual(result["finish_reason"], "tool_use")
        self.assertEqual(
            result["tool_calls"],
            [{"id": "t1", "name": "search_corpus", "arguments": {"query": "Reg E"}}],
        )
        self.assertEqual(
            result["usage"],
            {"prompt_tokens": 7, "completion_tokens": 9, "total_tokens": 16},
        )

    def test_anthropic_end_turn_no_tools(self):
        lines = [
            'data: {"type": "message_start", "message": {"usage": {"input_tokens": 1, "output_tokens": 1}}}',
            'data: {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}',
            'data: {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}}',
            'data: {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}',
            'data: {"type": "message_stop"}',
        ]
        result = list(pp.parse_anthropic_stream(lines))[-1]["result"]
        self.assertEqual(result["tool_calls"], [])
        self.assertEqual(result["usage"]["total_tokens"], 4)


class TestDiscover(unittest.TestCase):
    def test_openai_discover(self):
        opener = FakeOpener(
            json_handler({"data": [{"id": "m1"}, {"id": "m2"}, {"no_id": 1}]})
        )
        ep = make_endpoint()
        out = pp.discover(ep, opener=opener)
        self.assertEqual(out["models"], [{"id": "m1"}, {"id": "m2"}])
        self.assertFalse(out["stale"])
        self.assertEqual(ep["models"], out["models"])
        self.assertTrue(ep["discovered_at"])
        request, _ = opener.requests[0]
        self.assertTrue(request.full_url.endswith("/models"))
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-key")

    def test_anthropic_discover_narrows(self):
        opener = FakeOpener(
            json_handler(
                {
                    "data": [
                        {
                            "id": "claude-1",
                            "display_name": "Claude 1",
                            "max_tokens": 64000,
                            "max_input_tokens": 200000,
                            "capabilities": {"effort": ["low", "high"]},
                        }
                    ]
                }
            )
        )
        ep = make_endpoint("anthropic", base_url="https://api.anthropic.com/v1")
        ep["profile"]["max_tokens_max"] = None
        out = pp.discover(ep, opener=opener)
        self.assertEqual(out["models"][0]["display_name"], "Claude 1")
        self.assertEqual(out["profile"]["effort_levels"], ["low", "high"])
        self.assertEqual(out["profile"]["max_tokens_max"], 64000)
        # Provider-reported levels become the default source too: no
        # "medium" reported, so the first reported level wins.
        self.assertEqual(out["profile"]["effort_default"], "low")

    def test_anthropic_discover_effort_default_prefers_medium(self):
        opener = FakeOpener(
            json_handler(
                {
                    "data": [
                        {
                            "id": "claude-2",
                            "capabilities": {
                                "effort": ["low", "medium", "high", "xhigh", "max"]
                            },
                        }
                    ]
                }
            )
        )
        ep = make_endpoint("anthropic", base_url="https://api.anthropic.com/v1")
        out = pp.discover(ep, opener=opener)
        self.assertEqual(out["profile"]["effort_default"], "medium")
        request, _ = opener.requests[0]
        self.assertIn("/v1/models?limit=1000", request.full_url)
        self.assertEqual(request.get_header("X-api-key"), "secret-key")

    def test_cache_hit_no_http(self):
        ep = make_endpoint()
        ep["models"] = [{"id": "cached"}]
        ep["discovered_at"] = (
            datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        )
        opener = FakeOpener(raising_handler(AssertionError("should not call")))
        out = pp.discover(ep, opener=opener)
        self.assertEqual(out["models"], [{"id": "cached"}])
        self.assertFalse(out["stale"])
        self.assertEqual(opener.requests, [])

    def test_stale_on_failure_with_cache(self):
        ep = make_endpoint()
        ep["models"] = [{"id": "cached"}]
        ep["discovered_at"] = (
            (datetime.now(timezone.utc) - timedelta(hours=1))
            .isoformat()
            .replace("+00:00", "Z")
        )
        opener = FakeOpener(raising_handler(urllib.error.URLError("down")))
        out = pp.discover(ep, opener=opener)
        self.assertTrue(out["stale"])
        self.assertEqual(out["models"], [{"id": "cached"}])

    def test_no_cache_failure_raises(self):
        opener = FakeOpener(http_error_handler(401))
        with self.assertRaises(pp.ProviderError) as ctx:
            pp.discover(make_endpoint(), opener=opener)
        self.assertEqual(ctx.exception.code, "upstream_http")
        self.assertEqual(ctx.exception.status, 401)


class TestChatStream(unittest.TestCase):
    def test_non_stream_openai(self):
        body = {
            "choices": [
                {
                    "message": {"role": "assistant", "content": "hello"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }
        opener = FakeOpener(json_handler(body))
        events = list(
            pp.chat_stream(
                make_endpoint(),
                make_settings(stream=False),
                [{"role": "user", "content": "hi"}],
                [],
                opener=opener,
            )
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["result"]["text"], "hello")
        self.assertEqual(events[0]["result"]["usage"]["total_tokens"], 5)
        request, _ = opener.requests[0]
        self.assertTrue(request.full_url.endswith("/chat/completions"))

    def test_non_stream_anthropic_tool_use(self):
        body = {
            "content": [
                {"type": "text", "text": "searching"},
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "search_corpus",
                    "input": {"query": "x"},
                },
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 4, "output_tokens": 6},
        }
        opener = FakeOpener(json_handler(body))
        events = list(
            pp.chat_stream(
                make_endpoint("anthropic", base_url="https://api.anthropic.com"),
                make_settings(stream=False),
                [{"role": "user", "content": "hi"}],
                [],
                opener=opener,
            )
        )
        result = events[0]["result"]
        self.assertEqual(
            result["tool_calls"],
            [{"id": "t1", "name": "search_corpus", "arguments": {"query": "x"}}],
        )
        self.assertEqual(
            result["usage"],
            {"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10},
        )

    def test_stream_openai(self):
        lines = [
            'data: {"choices": [{"delta": {"content": "A"}, "finish_reason": null}]}',
            'data: {"choices": [{"delta": {"content": "B"}, "finish_reason": "stop"}]}',
            "data: [DONE]",
        ]
        opener = FakeOpener(lambda req, timeout=None: FakeStreamResponse(lines))
        events = list(
            pp.chat_stream(
                make_endpoint(), make_settings(stream=True), [], [], opener=opener
            )
        )
        self.assertEqual(
            [e for e in events if e["type"] == "text_delta"],
            [
                {"type": "text_delta", "text": "A"},
                {"type": "text_delta", "text": "B"},
            ],
        )
        self.assertEqual(events[-1]["result"]["text"], "AB")

    def test_stream_anthropic(self):
        lines = [
            'data: {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}',
            'data: {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "yo"}}',
            'data: {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"input_tokens": 1, "output_tokens": 1}}',
            'data: {"type": "message_stop"}',
        ]
        opener = FakeOpener(lambda req, timeout=None: FakeStreamResponse(lines))
        events = list(
            pp.chat_stream(
                make_endpoint("anthropic", base_url="https://api.anthropic.com"),
                make_settings(stream=True),
                [],
                [],
                opener=opener,
            )
        )
        self.assertEqual(events[-1]["result"]["text"], "yo")

    def test_http_error_no_key_leak(self):
        opener = FakeOpener(http_error_handler(401, b"nope"))
        with self.assertRaises(pp.ProviderError) as ctx:
            list(
                pp.chat_stream(
                    make_endpoint(api_key="topsecret123"),
                    make_settings(stream=False),
                    [],
                    [],
                    opener=opener,
                )
            )
        self.assertNotIn("topsecret123", str(ctx.exception))
        self.assertNotIn("topsecret123", ctx.exception.message)

    def test_malformed_json_raises(self):
        opener = FakeOpener(lambda req, timeout=None: FakeResponse(b"{not json"))
        with self.assertRaises(pp.ProviderError) as ctx:
            list(
                pp.chat_stream(
                    make_endpoint(), make_settings(stream=False), [], [], opener=opener
                )
            )
        self.assertEqual(ctx.exception.code, "upstream_malformed")


if __name__ == "__main__":
    unittest.main()
