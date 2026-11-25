"""Test doubles for the LLM router."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.core.errors import UpstreamError
from app.llm.call import LLMClient
from app.llm.router import ChatResult, StreamChunk


def tool_call(name: str, args: dict, call_id: str = "call_1") -> StreamChunk:
    return StreamChunk(tool_calls=[{"index": 0, "id": call_id, "name": name, "arguments": json.dumps(args)}], provider="fake", model="fake-120b")


def text(*parts: str) -> list[StreamChunk]:
    return [StreamChunk(p, provider="fake", model="fake-120b") for p in parts] + [StreamChunk(usage={"input": 100, "output": 20}, provider="fake", model="fake-120b")]


class FakeRouter:
    """stream() pops scripted steps (each a list of StreamChunk, or an exception to raise); chat() answers
    from `chat_handler(role, messages)` (a dict, str or exception) for JSON calls."""

    def __init__(self, steps: list | None = None, chat_handler: Callable[[str, list], Any] | None = None):
        self.steps = list(steps or [])
        self.chat_handler = chat_handler
        self.stream_calls: list[dict] = []
        self.chat_calls: list[tuple[str, list]] = []

    def cooldown_seconds(self, role: str) -> float:
        return 0.0

    def stream(self, role, messages, **kw):
        self.stream_calls.append({"role": role, "messages": json.loads(json.dumps(messages, default=str)), **kw})
        if not self.steps:
            raise AssertionError("FakeRouter ran out of scripted stream steps")
        step = self.steps.pop(0)
        if callable(step):
            step = step(messages)
        if isinstance(step, Exception):
            raise step
        yield from step if isinstance(step, list) else [step]

    def chat(self, role, messages, **kw):
        self.chat_calls.append((role, messages))
        out = self.chat_handler(role, messages) if self.chat_handler else {}
        if isinstance(out, Exception):
            raise out
        body = out if isinstance(out, str) else json.dumps(out)
        return ChatResult(body, [], "fake", "fake-20b", {"input": 50, "output": 30})


def client(router: FakeRouter, **kw) -> LLMClient:
    return LLMClient(router, sleep=lambda s: None, reasoning_effort=None, **kw)


def unavailable() -> UpstreamError:
    return UpstreamError("All LLM providers failed for role 'x'", code="llm_unavailable")
