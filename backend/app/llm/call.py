"""A thin client over the LLM router for multi-call workflows (agent loop, verifier, extraction).

Adds what a workflow needs and the router deliberately does not do:
- waits out a rate-limit cool-down and retries (Groq's free tier answers 429 with Retry-After),
- cooperative cancellation (a `threading.Event` checked between waits and calls),
- token accounting across all calls of one workflow,
- JSON-mode calls validated against a Pydantic model, with one repair attempt.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.core.errors import UpstreamError
from app.llm.router import ChatResult, LLMRouter, StreamChunk, get_router

log = logging.getLogger("app.llm")
M = TypeVar("M", bound=BaseModel)


class Cancelled(Exception):
    """The caller cancelled the workflow (client disconnect or explicit cancel)."""


class DeadlineExceeded(Exception):
    """The workflow ran past its time limit."""


@dataclass
class UsageMeter:
    input: int = 0
    output: int = 0
    calls: int = 0

    def add(self, usage: dict[str, int] | None) -> None:
        self.calls += 1
        if usage:
            self.input += usage.get("input", 0)
            self.output += usage.get("output", 0)

    @property
    def total(self) -> int:
        return self.input + self.output

    def as_dict(self) -> dict[str, int]:
        return {"input": self.input, "output": self.output, "total": self.total, "calls": self.calls}


def extract_json(text: str) -> Any:
    """Parse the first JSON object in a model reply (tolerates code fences and leading/trailing prose)."""
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.IGNORECASE)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object in model reply") from None
        try:
            return json.loads(s[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON in model reply: {exc.msg}") from None


class LLMClient:
    def __init__(
        self,
        router: LLMRouter | None = None,
        *,
        meter: UsageMeter | None = None,
        cancel: threading.Event | None = None,
        max_wait_seconds: float = 75.0,
        max_retries: int = 3,
        on_wait: Callable[[str, float], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        token_budget: int | None = None,
        deadline: float | None = None,  # time.monotonic() value
        reasoning_effort: str | None = "low",
    ):
        self.router = router or get_router()
        self.meter = meter or UsageMeter()
        self.cancel = cancel
        self.max_wait_seconds = max_wait_seconds
        self.max_retries = max_retries
        self.on_wait = on_wait
        self._sleep = sleep
        self.token_budget = token_budget
        self.deadline = deadline
        self.reasoning_effort = reasoning_effort
        self.models: dict[str, int] = {}  # 'role:provider:model' -> calls served
        self.last_model: str | None = None  # 'provider:model' that served the most recent call

    # ------------------------------------------------------------------ helpers
    def _count(self, role: str, provider: str, model: str) -> None:
        key = f"{role}:{provider}:{model}"
        self.models[key] = self.models.get(key, 0) + 1

    def check(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled()
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise DeadlineExceeded()

    def over_budget(self) -> bool:
        return self.token_budget is not None and self.meter.total >= self.token_budget

    def _wait(self, role: str) -> None:
        wait = self.router.cooldown_seconds(role) if hasattr(self.router, "cooldown_seconds") else 0.0
        wait = max(wait, 1.0)
        if self.on_wait:
            self.on_wait(role, wait)
        end = time.monotonic() + wait
        while time.monotonic() < end:
            self.check()
            self._sleep(min(0.5, max(0.0, end - time.monotonic())))

    def _kwargs(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        if self.reasoning_effort and "reasoning_effort" not in kwargs:
            kwargs = {**kwargs, "reasoning_effort": self.reasoning_effort}
        return kwargs

    def _should_wait(self, exc: UpstreamError, role: str, attempt: int) -> bool:
        """Wait and retry only when every provider is cooling down (rate limit / outage) for a bounded time.
        A rejected request (HTTP 400) leaves no cool-down, so retrying the same call would not help."""
        if exc.code != "llm_unavailable" or attempt >= self.max_retries:
            return False
        return 0 < self._cooldown(role) <= self.max_wait_seconds

    def _cooldown(self, role: str) -> float:
        return self.router.cooldown_seconds(role) if hasattr(self.router, "cooldown_seconds") else 0.0

    # ------------------------------------------------------------------ calls
    def chat(self, role: str, messages: list[dict], **kwargs: Any) -> ChatResult:
        kwargs = self._kwargs(kwargs)
        attempt = 0
        while True:
            self.check()
            try:
                res = self.router.chat(role, messages, **kwargs)
            except UpstreamError as exc:
                if not self._should_wait(exc, role, attempt):
                    raise
                attempt += 1
                self._wait(role)
                continue
            self.meter.add(res.usage)
            self.last_model = f"{res.provider}:{res.model}"
            self._count(role, res.provider, res.model)
            return res

    def stream(self, role: str, messages: list[dict], **kwargs: Any) -> Iterator[StreamChunk]:
        kwargs = self._kwargs(kwargs)
        attempt = 0
        while True:
            self.check()
            started = False
            got_usage, out_chars, served = False, 0, None
            try:
                for chunk in self.router.stream(role, messages, **kwargs):
                    started = True
                    out_chars += len(chunk.text) + sum(len(t.get("arguments") or "") for t in chunk.tool_calls)
                    if chunk.provider:
                        self.last_model = f"{chunk.provider}:{chunk.model}"
                        served = (role, chunk.provider, chunk.model)
                    if chunk.usage:
                        got_usage = True
                        self.meter.add(chunk.usage)
                    self.check()
                    yield chunk
                if served:
                    self._count(*served)
                if not got_usage:  # some providers (Gemini's compat endpoint) omit streamed usage: estimate at ~4 chars/token
                    self.meter.add({"input": len(json.dumps(messages, default=str)) // 4, "output": out_chars // 4})
                return
            except UpstreamError as exc:
                if started or not self._should_wait(exc, role, attempt):
                    raise
                attempt += 1
                self._wait(role)

    def json(self, role: str, messages: list[dict], model: type[M], **kwargs: Any) -> M:
        """JSON-object completion validated against `model`; one repair attempt on bad output."""
        kwargs = {"response_format": {"type": "json_object"}, **kwargs}
        last_err = ""
        for attempt in range(2):
            msgs = messages if attempt == 0 else [
                *messages,
                {"role": "user", "content": f"Your previous reply was not valid ({last_err}). Reply again with ONLY the corrected JSON object."},
            ]
            res = self.chat(role, msgs, **kwargs)
            try:
                return model.model_validate(extract_json(res.text))
            except (ValueError, ValidationError) as exc:
                last_err = str(exc).splitlines()[0][:160]
                log.warning("model returned invalid JSON", extra={"role": role, "attempt": attempt})
        raise UpstreamError(f"The model did not return valid JSON ({last_err})", code="llm_bad_output")
