import json

import httpx
import pytest

from app.llm.client import LLMClient, LLMError, RateLimiter
from app.llm.providers import PROVIDERS, default_model


def client_with(handler, provider="claude", **kw):
    sleeps: list[float] = []
    c = _RecordingClient(provider, "sk-secret-123", http=httpx.Client(transport=httpx.MockTransport(handler)),
                  rpm=100000, sleep=sleeps.append, **kw)
    c._raw_sleeps = sleeps
    return c


class _RecordingClient(LLMClient):
    """LLMClient that exposes the back-off sleeps (>= 1 s), ignoring rate-limiter micro-waits."""

    _raw_sleeps: list

    @property
    def sleeps(self):
        return [s for s in self._raw_sleeps if s >= 1]


def ok(payload):
    return httpx.Response(200, json=payload)


def test_default_models_match_original_project():
    assert [default_model(p) for p in ("claude", "openai", "gemini", "grok")] == [
        "claude-haiku-4-5", "gpt-4o", "gemini-2.5-flash", "grok-3"]


def test_claude_request_and_response():
    seen = {}

    def handler(req):
        seen["url"], seen["headers"], seen["body"] = str(req.url), req.headers, json.loads(req.content)
        return ok({"content": [{"type": "text", "text": "Hello "}, {"type": "text", "text": "world"}]})

    out = client_with(handler).complete("hi", system="sys", max_tokens=50, temperature=0.2)
    assert out == "Hello world"
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-secret-123" and seen["headers"]["anthropic-version"] == "2023-06-01"
    assert seen["body"]["system"] == "sys" and seen["body"]["temperature"] == 0.2 and seen["body"]["max_tokens"] == 50


def test_claude_models_without_sampling_params_omit_temperature():
    seen = {}
    client_with(lambda r: (seen.update(json.loads(r.content)) or ok({"content": [{"type": "text", "text": "x"}]})),
                model="claude-sonnet-5").complete("p")
    assert "temperature" not in seen


def test_openai_request_shapes():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        seen["auth"] = req.headers["authorization"]
        return ok({"choices": [{"message": {"content": "done"}}]})

    c = client_with(handler, "openai")
    assert c.complete("p", system="s", json_mode=True) == "done"
    assert seen["auth"] == "Bearer sk-secret-123" and seen["max_tokens"] == 1024
    assert seen["response_format"] == {"type": "json_object"}
    assert [m["role"] for m in seen["messages"]] == ["system", "user"]
    seen.clear()
    client_with(handler, "openai", model="gpt-5-mini").complete("p")
    assert "max_completion_tokens" in seen and "max_tokens" not in seen and "temperature" not in seen


def test_grok_endpoint():
    seen = {}
    client_with(lambda r: (seen.update(url=str(r.url)) or ok({"choices": [{"message": {"content": "g"}}]})), "grok").complete("p")
    assert seen["url"] == "https://api.x.ai/v1/chat/completions"


def test_gemini_key_is_sent_in_header_not_url():
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), key=req.headers.get("x-goog-api-key"), body=json.loads(req.content))
        return ok({"candidates": [{"content": {"parts": [{"text": "{\"a\":1}"}]}}]})

    out = client_with(handler, "gemini").complete("p", system="s", json_mode=True)
    assert out == '{"a":1}'
    assert "sk-secret-123" not in seen["url"] and seen["key"] == "sk-secret-123"
    assert seen["url"].endswith("/models/gemini-2.5-flash:generateContent")
    cfg = seen["body"]["generationConfig"]
    assert cfg["responseMimeType"] == "application/json" and cfg["thinkingConfig"] == {"thinkingBudget": 0}
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "s"


def test_retries_on_429_then_succeeds_with_backoff():
    attempts = []

    def handler(req):
        attempts.append(1)
        if len(attempts) < 3:
            return httpx.Response(429, text="slow down")
        return ok({"content": [{"type": "text", "text": "finally"}]})

    c = client_with(handler)
    assert c.complete("p") == "finally"
    assert len(attempts) == 3 and c.sleeps == [2, 6] and c.calls == 3


def test_gemini_uses_original_backoff_schedule():
    def handler(req):
        return httpx.Response(503, text="overloaded")

    c = client_with(handler, "gemini")
    with pytest.raises(LLMError):
        c.complete("p")
    assert c.sleeps == [15, 30, 60]


def test_retry_after_header_is_respected():
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(429, headers={"retry-after": "7"}) if len(n) == 1 else ok(
            {"content": [{"type": "text", "text": "x"}]})

    c = client_with(handler)
    c.complete("p")
    assert c.sleeps == [7.0]


def test_client_errors_are_not_retried_and_never_leak_the_key():
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(401, text="invalid key sk-secret-123")

    c = client_with(handler)
    with pytest.raises(LLMError) as exc:
        c.complete("p")
    assert len(n) == 1 and exc.value.status == 401
    assert "sk-secret-123" not in str(exc.value) and "***" in str(exc.value)


def test_network_error_is_retried_then_reported():
    def handler(req):
        raise httpx.ConnectError("boom", request=req)

    c = client_with(handler)
    with pytest.raises(LLMError, match="network error"):
        c.complete("p")
    assert len(c.sleeps) == 3


def test_unexpected_response_shape():
    with pytest.raises(LLMError, match="unexpected response shape"):
        client_with(lambda r: ok({"nope": 1})).complete("p")


def test_construction_validation():
    with pytest.raises(ValueError):
        LLMClient("bard", "k")
    with pytest.raises(ValueError):
        LLMClient("claude", "")


def test_rate_limiter_spaces_calls():
    t = [0.0]
    slept: list[float] = []

    def sleep(s):
        slept.append(s)
        t[0] += s

    rl = RateLimiter(rpm=6, clock=lambda: t[0], sleep=sleep)  # one call every 10 s
    waits = [rl.acquire() for _ in range(3)]
    assert waits == [0.0, 10.0, 10.0] and slept == [10.0, 10.0]


def test_all_providers_registered():
    assert set(PROVIDERS) == {"claude", "openai", "gemini", "grok"}
