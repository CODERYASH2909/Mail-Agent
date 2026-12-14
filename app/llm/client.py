"""Provider-agnostic LLM client with retries and a shared, thread-safe rate limiter."""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

import httpx

from app.llm.providers import PROVIDERS, ProviderSpec

RETRY_STATUSES = {429, 500, 502, 503, 504, 529}


class LLMError(Exception):
    def __init__(self, provider: str, message: str, status: Optional[int] = None) -> None:
        super().__init__(f"AI API error ({provider}): {message}")
        self.provider = provider
        self.status = status


class RateLimiter:
    """Spaces call *starts* at least ``60 / rpm`` seconds apart across all threads."""

    def __init__(self, rpm: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.interval = 60.0 / max(1, rpm)
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def acquire(self) -> float:
        """Block until a slot is free. Returns the number of seconds waited."""
        with self._lock:
            now = self._clock()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.interval
        wait = slot - now
        if wait > 0:
            self._sleep(wait)
        return max(0.0, wait)


class LLMClient:
    """Calls the configured provider. Safe to share between worker threads."""

    def __init__(
        self,
        provider: str,
        api_key: str,
        model: Optional[str] = None,
        *,
        http: Optional[httpx.Client] = None,
        rpm: Optional[int] = None,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 90.0,
    ) -> None:
        if provider not in PROVIDERS:
            raise ValueError(f"Unknown AI provider: {provider!r}. Choose one of: {', '.join(PROVIDERS)}")
        if not api_key:
            raise ValueError(f"No API key available for provider {provider!r}")
        self.spec: ProviderSpec = PROVIDERS[provider]
        self.provider = provider
        self.model = model or self.spec.default_model
        self._api_key = api_key
        self._http = http or httpx.Client(timeout=timeout)
        self._owns_http = http is None
        self._sleep = sleep
        self._limiter = RateLimiter(rpm or self.spec.default_rpm, sleep=sleep)
        self._calls = 0
        self._lock = threading.Lock()

    @property
    def calls(self) -> int:
        return self._calls

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def _redact(self, text: str) -> str:
        return text.replace(self._api_key, "***") if self._api_key else text

    def complete(self, prompt: str, *, system: str = "", max_tokens: int = 1024,
                 temperature: float = 0.3, json_mode: bool = False) -> str:
        url, headers, payload = self.spec.build(
            self.model, self._api_key, prompt, system, max_tokens, temperature, json_mode
        )
        delays = self.spec.retry_delays
        last_error: Optional[LLMError] = None
        for attempt in range(len(delays) + 1):
            self._limiter.acquire()
            with self._lock:
                self._calls += 1
            retry_after: Optional[float] = None
            try:
                resp = self._http.post(url, headers=headers, json=payload)
            except httpx.TransportError as exc:
                last_error = LLMError(self.provider, f"network error: {self._redact(str(exc))}")
            else:
                if resp.status_code == 200:
                    return self._parse(resp)
                body = self._redact(resp.text[:200])
                last_error = LLMError(self.provider, f"HTTP {resp.status_code} - {body}", resp.status_code)
                if resp.status_code not in RETRY_STATUSES:
                    raise last_error
                header = resp.headers.get("retry-after")
                if header and header.replace(".", "", 1).isdigit():
                    retry_after = min(float(header), 90.0)
            if attempt < len(delays):
                self._sleep(retry_after if retry_after is not None else delays[attempt])
        assert last_error is not None
        raise last_error

    def _parse(self, resp: httpx.Response) -> str:
        try:
            return self.spec.extract(resp.json())
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMError(self.provider, f"unexpected response shape ({type(exc).__name__})") from exc
