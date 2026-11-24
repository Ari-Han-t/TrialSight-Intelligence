from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import stream
from app.api.deps import current_user, owned_project, user_rate_limit
from app.core.db import get_db
from app.core.errors import NotFoundError
from app.models.orm import Conversation, Turn, User

router = APIRouter(tags=["agent"])
_ask_limit = user_rate_limit("ask", "rl_ask_per_minute", 60)


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    conversation_id: uuid.UUID | None = Field(default=None, description="Continue a conversation (recent turns are given to the agent as context)")
    allow_imports: bool = Field(default=False, description="Let the agent import a ClinicalTrials.gov record it looks up (explicit user approval)")


class TurnOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    question: str
    answer: str
    status: str
    citations: list
    verification: dict | None
    trace: list
    usage: dict
    error: str | None
    created_at: str
    finished_at: str | None


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: str
    turns: int


def _turn_out(t: Turn) -> TurnOut:
    return TurnOut(id=t.id, conversation_id=t.conversation_id, question=t.question, answer=t.answer, status=t.status, citations=t.citations,
                   verification=t.verification, trace=t.trace, usage=t.usage, error=t.error, created_at=t.created_at.isoformat(),
                   finished_at=t.finished_at.isoformat() if t.finished_at else None)


@router.post(
    "/projects/{project_id}/ask",
    dependencies=[Depends(_ask_limit)],
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "SSE: plan, tool_call, tool_result, answer_delta, answer_reset, "
                                                                          "citations, verification, notice, error, done"}},
    summary="Ask a question; streams the agent's trace and a cited, verified answer (SSE)",
)
def ask(project_id: uuid.UUID, body: AskIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> StreamingResponse:
    owned_project(db, user, project_id)
    turn, history = stream.create_turn(db, user.id, project_id, body.question.strip(), body.conversation_id)
    return StreamingResponse(
        stream.event_stream(turn, history, body.allow_imports),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.post("/turns/{turn_id}/cancel", status_code=202, summary="Cancel a running answer")
def cancel_turn(turn_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    turn = db.get(Turn, turn_id)
    if turn is None or turn.user_id != user.id:
        raise NotFoundError("Turn not found")
    return {"cancelled": stream.request_cancel(turn_id)}


@router.get("/turns/{turn_id}", response_model=TurnOut, summary="One stored turn with its trace")
def get_turn(turn_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> TurnOut:
    turn = db.get(Turn, turn_id)
    if turn is None or turn.user_id != user.id:
        raise NotFoundError("Turn not found")
    return _turn_out(turn)


@router.get("/projects/{project_id}/conversations", response_model=list[ConversationOut])
def list_conversations(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[ConversationOut]:
    owned_project(db, user, project_id)
    convs = db.scalars(select(Conversation).where(Conversation.project_id == project_id, Conversation.user_id == user.id)
                       .order_by(Conversation.created_at.desc()).limit(50)).all()
    out = []
    for c in convs:
        n = len(db.scalars(select(Turn.id).where(Turn.conversation_id == c.id)).all())
        out.append(ConversationOut(id=c.id, title=c.title, created_at=c.created_at.isoformat(), turns=n))
    return out


@router.get("/conversations/{conversation_id}/turns", response_model=list[TurnOut])
def list_turns(conversation_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[TurnOut]:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user.id:
        raise NotFoundError("Conversation not found")
    return [_turn_out(t) for t in db.scalars(select(Turn).where(Turn.conversation_id == conv.id).order_by(Turn.created_at))]
