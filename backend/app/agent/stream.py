"""Server-sent events for /ask: the agent runs in a worker thread and pushes events onto a queue; the
HTTP generator forwards them (with keep-alive comments) and cancels the run if the client goes away.

Events: plan, tool_call, tool_result, answer_delta, answer_reset, citations, verification, notice, error, done."""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.agent.loop import AgentRun, RunResult
from app.core.config import get_settings
from app.core.db import new_session
from app.llm.call import LLMClient
from app.models.orm import Conversation, Turn

log = logging.getLogger("app.agent")

EVENT_TYPES = ("plan", "tool_call", "tool_result", "answer_delta", "answer_reset", "citations", "verification", "notice", "error", "done")
KEEPALIVE_SECONDS = 15.0
_SENTINEL = object()
_cancels: dict[uuid.UUID, threading.Event] = {}
_llm_factory: Callable[..., LLMClient] | None = None  # tests inject a client over a fake router


def set_llm_factory(factory: Callable[..., LLMClient] | None) -> None:
    global _llm_factory
    _llm_factory = factory


def format_sse(event: str, data: dict[str, Any]) -> str:
    """One SSE frame. Data is a single JSON line (newlines inside strings are escaped by json)."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'), default=str)}\n\n"


def request_cancel(turn_id: uuid.UUID) -> bool:
    ev = _cancels.get(turn_id)
    if ev is None:
        return False
    ev.set()
    return True


def create_turn(db, user_id: uuid.UUID, project_id: uuid.UUID, question: str, conversation_id: uuid.UUID | None) -> tuple[Turn, list[tuple[str, str]]]:
    """Create the turn row (status running) and return it with the recent history of the conversation."""
    history: list[tuple[str, str]] = []
    if conversation_id is not None:
        conv = db.get(Conversation, conversation_id)
        if conv is None or conv.user_id != user_id or conv.project_id != project_id:
            from app.core.errors import NotFoundError

            raise NotFoundError("Conversation not found")
        prior = db.scalars(select(Turn).where(Turn.conversation_id == conv.id, Turn.status == "done").order_by(Turn.created_at.desc()).limit(
            get_settings().agent_history_turns)).all()
        history = [(t.question, t.answer) for t in reversed(prior)]
    else:
        conv = Conversation(user_id=user_id, project_id=project_id, title=question.strip()[:80])
        db.add(conv)
        db.flush()
    turn = Turn(conversation_id=conv.id, user_id=user_id, project_id=project_id, question=question, status="running")
    db.add(turn)
    db.commit()
    return turn, history


def _usage(llm: LLMClient, result: RunResult, started: float) -> dict:
    return {**llm.meter.as_dict(), "steps": result.steps, "tool_calls": result.tool_calls, "latency_ms": int((time.monotonic() - started) * 1000),
            "model": llm.last_model, "models": dict(llm.models)}


def _work(q: queue.Queue, cancel: threading.Event, turn_id: uuid.UUID, conversation_id: uuid.UUID, user_id: uuid.UUID, project_id: uuid.UUID,
          question: str, history: list[tuple[str, str]], allow_imports: bool) -> None:
    started = time.monotonic()
    trace: list[dict] = []
    db = new_session()

    def emit(event: str, data: dict) -> None:
        if event != "answer_delta":
            trace.append({"event": event, "t_ms": int((time.monotonic() - started) * 1000), "data": data})
        q.put((event, data))

    def on_wait(_role: str, seconds: float) -> None:
        emit("notice", {"message": f"The model provider is rate limiting; waiting {int(seconds)}s before retrying"})

    result = RunResult(status="failed", error="internal error")
    llm = None
    try:
        factory = _llm_factory or (lambda **kw: LLMClient(reasoning_effort="low", **kw))
        llm = factory(cancel=cancel, on_wait=on_wait)
        result = AgentRun(db=db, llm=llm, user_id=user_id, project_id=project_id, question=question, emit=emit,
                          history=history, allow_imports=allow_imports).run()
    except Exception:
        log.exception("agent run crashed", extra={"turn_id": str(turn_id)})
        result.status, result.error = "failed", "Internal error while answering"
        emit("error", {"code": "internal_error", "message": result.error})
    finally:
        try:
            db.rollback()
            turn = db.get(Turn, turn_id)
            usage = _usage(llm, result, started) if llm else {}
            if turn is not None:
                turn.answer, turn.status, turn.error = result.answer, result.status, result.error
                turn.citations, turn.verification, turn.trace, turn.usage = result.citations, result.verification, trace, usage
                turn.finished_at = datetime.now(UTC)
                db.commit()
            q.put(("done", {"turn_id": str(turn_id), "conversation_id": str(conversation_id), "status": result.status, "usage": usage,
                            "literature_candidates": result.literature_candidates}))
        except Exception:
            log.exception("could not store the turn", extra={"turn_id": str(turn_id)})
            q.put(("done", {"turn_id": str(turn_id), "conversation_id": str(conversation_id), "status": result.status, "usage": {}}))
        finally:
            db.close()
            q.put(_SENTINEL)
            _cancels.pop(turn_id, None)


def event_stream(turn: Turn, history: list[tuple[str, str]], allow_imports: bool) -> Iterator[str]:
    q: queue.Queue = queue.Queue()
    cancel = threading.Event()
    _cancels[turn.id] = cancel
    worker = threading.Thread(
        target=_work, name=f"agent-{str(turn.id)[:8]}", daemon=True,
        args=(q, cancel, turn.id, turn.conversation_id, turn.user_id, turn.project_id, turn.question, history, allow_imports))
    worker.start()
    yield format_sse("notice", {"message": "started", "turn_id": str(turn.id), "conversation_id": str(turn.conversation_id)})
    try:
        while True:
            try:
                item = q.get(timeout=KEEPALIVE_SECONDS)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if item is _SENTINEL:
                return
            yield format_sse(*item)
    finally:
        if worker.is_alive():
            cancel.set()  # the client disconnected: stop spending tokens
