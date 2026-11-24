from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel

from app.api.deps import current_user, user_rate_limit
from app.core.config import get_settings
from app.core.errors import AppError
from app.llm.router import get_router
from app.models.orm import User

router = APIRouter(tags=["voice"])
_limit = user_rate_limit("transcribe", "rl_transcribe_per_minute", 60)

ALLOWED_SUFFIXES = (".wav", ".mp3", ".m4a", ".mp4", ".webm", ".ogg", ".oga", ".flac", ".mpeg", ".mpga")
ALLOWED_TYPES_PREFIX = ("audio/", "video/webm", "video/mp4", "application/octet-stream")


class TranscriptOut(BaseModel):
    text: str
    model: str | None = None


@router.post("/transcribe", response_model=TranscriptOut, dependencies=[Depends(_limit)], summary="Transcribe a spoken question (audio up to 10 MB)")
def transcribe(file: UploadFile = File(...), user: User = Depends(current_user)) -> TranscriptOut:
    limit = get_settings().max_audio_bytes
    name = (file.filename or "audio.webm").lower()
    if not name.endswith(ALLOWED_SUFFIXES) and not (file.content_type or "").startswith(ALLOWED_TYPES_PREFIX):
        raise AppError("Unsupported audio format (use wav, mp3, m4a, webm, ogg or flac)", code="unsupported_audio", status_code=415)
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise AppError(f"Audio exceeds the {limit // (1024 * 1024)} MB limit", code="audio_too_large", status_code=413)
    if len(data) < 200:
        raise AppError("The audio file is empty", code="empty_audio", status_code=400)
    router_ = get_router()
    text = router_.transcribe(file.filename or "audio.webm", data).strip()
    chain = router_.configured("speech")
    return TranscriptOut(text=text, model=f"{chain[0][0]}:{chain[0][1]}" if chain else None)
