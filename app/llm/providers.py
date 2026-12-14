"""Provider adapters: build the HTTP request and extract text from the response.

Each adapter is a pure function pair, which keeps the transport (retries, rate limiting)
in one place (``client.py``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

RequestParts = tuple[str, dict[str, str], dict[str, Any]]  # url, headers, json payload

# Claude models that reject sampling parameters (sending `temperature` is an HTTP 400).
CLAUDE_NO_TEMPERATURE = re.compile(r"^claude-(opus-5|opus-4-7|opus-4-8|sonnet-5|fable-|mythos-)")
# OpenAI reasoning-style models use max_completion_tokens and ignore temperature.
OPENAI_NEW_STYLE = re.compile(r"^(o\d|gpt-5)")


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    default_model: str
    default_rpm: int
    retry_delays: tuple[float, ...]
    build: Callable[[str, str, str, str, int, float, bool], RequestParts]
    extract: Callable[[dict], str]


# --------------------------------------------------------------------------- Claude
def _claude_build(model, api_key, prompt, system, max_tokens, temperature, json_mode) -> RequestParts:
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if not CLAUDE_NO_TEMPERATURE.match(model):
        payload["temperature"] = temperature
    if system:
        payload["system"] = system
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    return "https://api.anthropic.com/v1/messages", headers, payload


def _claude_extract(data: dict) -> str:
    blocks = [b.get("text", "") for b in data["content"] if b.get("type") == "text"]
    if not blocks:
        raise KeyError("no text block")
    return "".join(blocks)


# --------------------------------------------------------------------------- OpenAI-compatible
def _chat_messages(prompt: str, system: str) -> list[dict[str, str]]:
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    msgs.append({"role": "user", "content": prompt})
    return msgs


def _openai_build(model, api_key, prompt, system, max_tokens, temperature, json_mode) -> RequestParts:
    payload: dict[str, Any] = {"model": model, "messages": _chat_messages(prompt, system)}
    if OPENAI_NEW_STYLE.match(model):
        payload["max_completion_tokens"] = max_tokens
    else:
        payload["max_tokens"] = max_tokens
        payload["temperature"] = temperature
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {api_key}", "content-type": "application/json"}
    return "https://api.openai.com/v1/chat/completions", headers, payload


def _grok_build(model, api_key, prompt, system, max_tokens, temperature, json_mode) -> RequestParts:
    payload = {
        "model": model,
        "messages": _chat_messages(prompt, system),
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    headers = {"Authorization": f"Bearer {api_key}", "content-type": "application/json"}
    return "https://api.x.ai/v1/chat/completions", headers, payload


def _chat_extract(data: dict) -> str:
    content = data["choices"][0]["message"]["content"]
    if content is None:
        raise KeyError("empty content")
    return content


# --------------------------------------------------------------------------- Gemini
def _gemini_build(model, api_key, prompt, system, max_tokens, temperature, json_mode) -> RequestParts:
    gen_cfg: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": temperature}
    if json_mode:
        gen_cfg["responseMimeType"] = "application/json"
    if "flash" in model:
        # Gemini 2.5 Flash "thinking" tokens count against maxOutputTokens and can truncate the JSON.
        gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
    payload: dict[str, Any] = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen_cfg}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    # The key travels in a header, never in the URL (URLs end up in logs).
    headers = {"x-goog-api-key": api_key, "content-type": "application/json"}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    return url, headers, payload


def _gemini_extract(data: dict) -> str:
    parts = data["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts)
    if not text:
        raise KeyError("no text part")
    return text


PROVIDERS: dict[str, ProviderSpec] = {
    "claude": ProviderSpec("claude", "claude-haiku-4-5", 300, (2, 6, 15), _claude_build, _claude_extract),
    "openai": ProviderSpec("openai", "gpt-4o", 300, (2, 6, 15), _openai_build, _chat_extract),
    # Gemini's free tier allows ~10 requests/minute; stay safely below it and use the original back-off.
    "gemini": ProviderSpec("gemini", "gemini-2.5-flash", 7, (15, 30, 60), _gemini_build, _gemini_extract),
    "grok": ProviderSpec("grok", "grok-3", 300, (2, 6, 15), _grok_build, _chat_extract),
}


def provider_names() -> list[str]:
    return list(PROVIDERS)


def default_model(provider: Optional[str]) -> str:
    spec = PROVIDERS.get(provider or "")
    return spec.default_model if spec else ""
