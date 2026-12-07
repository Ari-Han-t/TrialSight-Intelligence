"""Provider router for model calls.

One interface over OpenAI-compatible endpoints (Groq, Gemini, OpenRouter). Each *role* has an
ordered chain of (provider, model); a provider without an API key is skipped. On 429 / 5xx /
timeouts / connection errors the router falls through to the next entry and opens a short circuit
breaker for the failing provider (honouring Retry-After). Prompts and completions are never logged.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.config import Settings, get_settings
from app.core.errors import UpstreamError

log = logging.getLogger("app.llm")

ROLES = ("reasoning", "fast", "vision", "speech")
MAX_BREAKER_SECONDS = 300


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    key_attr: str  # Settings attribute holding the API key
    free_tier_data_use: bool = False  # provider may train on / review prompts on its free tier


PROVIDERS: dict[str, ProviderSpec] = {
    "groq": ProviderSpec("groq", "https://api.groq.com/openai/v1", "groq_api_key"),
    "gemini": ProviderSpec(
        "gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", "gemini_api_key", free_tier_data_use=True
    ),
    "openrouter": ProviderSpec("openrouter", "https://openrouter.ai/api/v1", "openrouter_api_key"),
}


class ProviderCallError(Exception):
    """A provider call failed. `status_code` is the HTTP status when there was one."""

    def __init__(self, message: str, *, status_code: int | None = None, retry_after: float | None = None, timeout: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.timeout = timeout

    @property
    def kind(self) -> str:
        if self.status_code == 429:
            return "rate_limited"
        if self.status_code in (401, 403):
            return "auth"
        if self.timeout:
            return "timeout"
        if self.status_code is not None and self.status_code >= 500:
            return "server_error"
        if self.status_code is None:
            return "connection"
        return "bad_request"  # other 4xx: this provider/model cannot serve the request


@dataclass
class ChatResult:
    text: str
    tool_calls: list[dict[str, Any]]
    provider: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)


@dataclass
class StreamChunk:
    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # partial: {index,id,name,arguments}
    finish_reason: str | None = None
    provider: str = ""
    model: str = ""
    usage: dict[str, int] | None = None  # set on the final chunk when the provider reports it


class Backend(Protocol):
    def chat(self, model: str, messages: list[dict], **kwargs: Any) -> ChatResult: ...

    def stream(self, model: str, messages: list[dict], **kwargs: Any) -> Iterator[StreamChunk]: ...

    def transcribe(self, model: str, filename: str, data: bytes, **kwargs: Any) -> str: ...


class OpenAICompatBackend:
    """Backend over the `openai` SDK. Retries are disabled; the router owns fallthrough."""

    def __init__(self, spec: ProviderSpec, api_key: str, *, timeout: float, app_name: str):
        from openai import OpenAI

        headers = {"HTTP-Referer": app_name, "X-Title": app_name} if spec.name == "openrouter" else None
        self.spec = spec
        self.headroom = get_settings().gemini_thinking_headroom
        self._client = OpenAI(
            base_url=spec.base_url, api_key=api_key, timeout=timeout, max_retries=0, default_headers=headers
        )

    def _adapt(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """Provider quirks. Gemini 2.5 counts hidden thinking tokens against max_tokens, so give it headroom."""
        if self.spec.name == "gemini" and kwargs.get("max_tokens"):
            return {**kwargs, "max_tokens": int(kwargs["max_tokens"]) + self.headroom}
        return kwargs

    @staticmethod
    def _convert(exc: Exception) -> ProviderCallError:
        import openai

        if isinstance(exc, openai.APITimeoutError):
            return ProviderCallError("timeout", timeout=True)
        if isinstance(exc, openai.APIStatusError):
            ra = None
            try:
                raw = exc.response.headers.get("retry-after")
                ra = float(raw) if raw else None
            except (ValueError, AttributeError):
                ra = None
            if exc.status_code == 429 and ra is None:
                try:
                    if "per-day" in exc.response.text:  # e.g. OpenRouter's free-models-per-day cap: no point retrying within the hour
                        ra = 3600.0
                except Exception:
                    pass
            return ProviderCallError(f"HTTP {exc.status_code}", status_code=exc.status_code, retry_after=ra)
        if isinstance(exc, openai.APIConnectionError):
            return ProviderCallError("connection error")
        return ProviderCallError(type(exc).__name__)

    def chat(self, model: str, messages: list[dict], **kwargs: Any) -> ChatResult:
        import openai

        kwargs = self._adapt(kwargs)
        try:
            resp = self._client.chat.completions.create(model=model, messages=messages, **kwargs)
        except openai.OpenAIError as exc:
            raise self._convert(exc) from None
        if not resp.choices:
            raise ProviderCallError("empty completion", status_code=422)
        msg = resp.choices[0].message
        calls = [
            {"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
            for tc in (msg.tool_calls or [])
        ]
        if not (msg.content or "").strip() and not calls:
            # e.g. Gemini 2.5 spends the whole max_tokens budget on hidden thinking and returns content=None.
            # No breaker (the provider is healthy); the router falls through to the next entry.
            raise ProviderCallError("empty completion", status_code=422)
        usage = {}
        if resp.usage:
            usage = {"input": resp.usage.prompt_tokens or 0, "output": resp.usage.completion_tokens or 0}
        return ChatResult(msg.content or "", calls, self.spec.name, model, usage)

    def stream(self, model: str, messages: list[dict], **kwargs: Any) -> Iterator[StreamChunk]:
        import openai

        kwargs = self._adapt(kwargs)
        try:
            stream = self._client.chat.completions.create(
                model=model, messages=messages, stream=True, stream_options={"include_usage": True}, **kwargs
            )
            for chunk in stream:
                if not chunk.choices:
                    if getattr(chunk, "usage", None):
                        yield StreamChunk(usage={"input": chunk.usage.prompt_tokens or 0, "output": chunk.usage.completion_tokens or 0},
                                          provider=self.spec.name, model=model)
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                calls = [
                    {
                        "index": tc.index,
                        "id": tc.id,
                        "name": tc.function.name if tc.function else None,
                        "arguments": tc.function.arguments if tc.function else None,
                    }
                    for tc in (delta.tool_calls or [])
                ]
                yield StreamChunk(delta.content or "", calls, choice.finish_reason, self.spec.name, model)
        except openai.OpenAIError as exc:
            raise self._convert(exc) from None

    def transcribe(self, model: str, filename: str, data: bytes, **kwargs: Any) -> str:
        import openai

        try:
            resp = self._client.audio.transcriptions.create(model=model, file=(filename, data), **kwargs)
        except openai.OpenAIError as exc:
            raise self._convert(exc) from None
        return resp.text


def parse_chain(spec: str) -> list[tuple[str, str]]:
    """'groq:openai/gpt-oss-120b,openrouter:foo/bar:free' -> [(provider, model), ...]."""
    out = []
    for entry in spec.split(","):
        entry = entry.strip()
        if not entry:
            continue
        provider, _, model = entry.partition(":")  # model ids may themselves contain ':'
        if provider not in PROVIDERS or not model:
            raise ValueError(f"invalid LLM chain entry: {entry!r}")
        out.append((provider, model))
    return out


@dataclass
class ProviderStats:
    calls: int = 0
    ok: int = 0
    errors: int = 0
    rate_limited: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    last_error: str | None = None
    breaker_until: float = 0.0


class LLMRouter:
    def __init__(
        self,
        settings: Settings | None = None,
        backends: dict[str, Backend] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.settings = settings or get_settings()
        self._clock = clock
        self._lock = threading.Lock()
        self._backends: dict[str, Backend] = dict(backends) if backends is not None else {}
        self._injected = backends is not None
        self.chains: dict[str, list[tuple[str, str]]] = {
            "reasoning": parse_chain(self.settings.reasoning_chain),
            "fast": parse_chain(self.settings.llm_fast_chain),
            "vision": parse_chain(self.settings.llm_vision_chain),
            "speech": parse_chain(self.settings.llm_speech_chain),
        }
        self.stats: dict[str, ProviderStats] = {name: ProviderStats() for name in PROVIDERS}
        self._model_breaker: dict[tuple[str, str], float] = {}

    # ---- provider availability ----------------------------------------------------
    def _key(self, provider: str) -> str | None:
        return getattr(self.settings, PROVIDERS[provider].key_attr, None) or None

    def has_provider(self, provider: str) -> bool:
        return provider in self._backends if self._injected else bool(self._key(provider))

    def _backend(self, provider: str) -> Backend:
        if provider not in self._backends:
            with self._lock:
                if provider not in self._backends:
                    key = self._key(provider)
                    assert key
                    self._backends[provider] = OpenAICompatBackend(
                        PROVIDERS[provider], key, timeout=self.settings.llm_timeout_seconds, app_name=self.settings.app_name
                    )
        return self._backends[provider]

    def _available(self, role: str) -> list[tuple[str, str]]:
        now = self._clock()
        return [
            (p, m)
            for p, m in self.chains[role]
            if self.has_provider(p) and self._breaker_until(p, m) <= now
        ]

    def _breaker_until(self, provider: str, model: str) -> float:
        return max(self.stats[provider].breaker_until, self._model_breaker.get((provider, model), 0.0))

    def cooldown_seconds(self, role: str) -> float:
        """Seconds until the first configured provider of the role leaves its circuit breaker (0 if one is usable now)."""
        now = self._clock()
        waits = [max(0.0, self._breaker_until(p, m) - now) for p, m in self.configured(role)]
        return min(waits) if waits else 0.0

    def configured(self, role: str) -> list[tuple[str, str]]:
        return [(p, m) for p, m in self.chains[role] if self.has_provider(p)]

    # ---- bookkeeping -----------------------------------------------------------------
    def _record_ok(self, provider: str, usage: dict[str, int] | None) -> None:
        with self._lock:
            st = self.stats[provider]
            st.calls += 1
            st.ok += 1
            if usage:
                st.input_tokens += usage.get("input", 0)
                st.output_tokens += usage.get("output", 0)

    def _record_error(self, provider: str, err: ProviderCallError, model: str | None = None) -> None:
        with self._lock:
            st = self.stats[provider]
            st.calls += 1
            st.errors += 1
            st.last_error = err.kind
            if err.kind == "rate_limited":
                st.rate_limited += 1
            if err.kind in ("rate_limited", "server_error", "timeout", "connection", "auth"):
                base = err.retry_after if err.retry_after else self.settings.llm_breaker_seconds
                if err.kind == "auth":
                    base = MAX_BREAKER_SECONDS
                until = self._clock() + min(float(base), MAX_BREAKER_SECONDS)
                if err.kind == "rate_limited" and model:
                    # provider rate limits are per model (e.g. Groq's gpt-oss-120b and gpt-oss-20b have separate quotas)
                    self._model_breaker[(provider, model)] = until
                else:
                    st.breaker_until = until

    def _note_tool_history_rejected(self, provider: str, model: str, err: ProviderCallError, messages: list[dict]) -> None:
        """Gemini's OpenAI-compatible endpoint answers HTTP 400 ('missing thought_signature') when the conversation contains a tool
        call it did not sign, which includes every call made by another provider and every call whose signature we dropped. That
        400 says nothing about Gemini's health, but left alone it makes Gemini look usable, so a rate-limited rest of the chain
        is not waited out (the run fails instead of pausing for a few seconds). Park this model briefly so the wait logic sees it."""
        if provider == "gemini" and err.status_code == 400 and any(m.get("role") == "assistant" and m.get("tool_calls") for m in messages):
            with self._lock:
                self._model_breaker[(provider, model)] = self._clock() + float(self.settings.llm_breaker_seconds)

    def _no_provider(self, role: str, last: ProviderCallError | None) -> UpstreamError:
        if not self.configured(role):
            return UpstreamError(f"No LLM provider is configured for role '{role}'", code="llm_unconfigured")
        detail = f" (last error: {last.kind})" if last else " (all providers are cooling down)"
        return UpstreamError(f"All LLM providers failed for role '{role}'{detail}", code="llm_unavailable")

    # ---- calls -------------------------------------------------------------------------
    def chat(self, role: str, messages: list[dict], **kwargs: Any) -> ChatResult:
        last: ProviderCallError | None = None
        for provider, model in self._available(role):
            t0 = self._clock()
            try:
                result = self._backend(provider).chat(model, messages, **kwargs)
            except ProviderCallError as err:
                self._record_error(provider, err, model)
                self._note_tool_history_rejected(provider, model, err, messages)
                log.warning("llm call failed", extra={"role": role, "provider": provider, "model": model, "kind": err.kind})
                last = err
                continue
            self._record_ok(provider, result.usage)
            log.info("llm call served", extra={"role": role, "provider": provider, "model": model,
                                               "latency_ms": int((self._clock() - t0) * 1000)})
            return result
        raise self._no_provider(role, last)

    def stream(self, role: str, messages: list[dict], **kwargs: Any) -> Iterator[StreamChunk]:
        """Stream a completion. Fallthrough happens only before the first chunk is yielded; an error
        mid-stream propagates (a partial answer cannot be silently continued by another model)."""
        last: ProviderCallError | None = None
        for provider, model in self._available(role):
            t0 = self._clock()
            started = False
            usage: dict[str, int] | None = None
            try:
                for chunk in self._backend(provider).stream(model, messages, **kwargs):
                    started = True
                    if chunk.usage:
                        usage = chunk.usage
                    yield chunk
            except ProviderCallError as err:
                self._record_error(provider, err, model)
                self._note_tool_history_rejected(provider, model, err, messages)
                log.warning("llm stream failed", extra={"role": role, "provider": provider, "model": model,
                                                        "kind": err.kind, "mid_stream": started})
                if started:
                    raise UpstreamError(f"LLM stream from {provider} was interrupted", code="llm_stream_interrupted") from None
                last = err
                continue
            self._record_ok(provider, usage)
            log.info("llm stream served", extra={"role": role, "provider": provider, "model": model,
                                                 "latency_ms": int((self._clock() - t0) * 1000)})
            return
        raise self._no_provider(role, last)

    def transcribe(self, filename: str, data: bytes) -> str:
        last: ProviderCallError | None = None
        for provider, model in self._available("speech"):
            try:
                text = self._backend(provider).transcribe(model, filename, data)
            except ProviderCallError as err:
                self._record_error(provider, err, model)
                last = err
                continue
            self._record_ok(provider, None)
            return text
        raise self._no_provider("speech", last)

    def describe_image(self, image: bytes, mime: str, prompt: str, max_tokens: int = 400) -> ChatResult:
        b64 = base64.b64encode(image).decode()
        messages = [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ]}]
        return self.chat("vision", messages, max_tokens=max_tokens)

    # ---- health ------------------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        now = self._clock()
        with self._lock:
            providers = {
                name: {
                    "configured": self.has_provider(name),
                    "calls": st.calls,
                    "ok": st.ok,
                    "errors": st.errors,
                    "rate_limited": st.rate_limited,
                    "input_tokens": st.input_tokens,
                    "output_tokens": st.output_tokens,
                    "last_error": st.last_error,
                    "cooling_down_seconds": max(0, int(st.breaker_until - now)),
                }
                for name, st in self.stats.items()
            }
        return {
            "providers": providers,
            "roles": {r: [{"provider": p, "model": m} for p, m in self.configured(r)] for r in ROLES},
            "free_tier_data_use": self.settings.llm_free_tier_data_use
            and any(PROVIDERS[p].free_tier_data_use and self.has_provider(p) for p in PROVIDERS),
        }


_router: LLMRouter | None = None
_router_lock = threading.Lock()


def get_router() -> LLMRouter:
    global _router
    if _router is None:
        with _router_lock:
            if _router is None:
                _router = LLMRouter()
    return _router


def set_router(router: LLMRouter | None) -> None:
    global _router
    _router = router
