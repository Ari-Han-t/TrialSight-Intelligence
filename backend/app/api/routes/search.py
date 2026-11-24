from __future__ import annotations

import time

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user, owned_project, user_rate_limit
from app.core.config import get_settings
from app.core.db import get_db
from app.models.orm import User
from app.schemas.api import Citation, HitOut, SearchRequest, SearchResponse
from app.services import retrieval
from app.services.sections import SECTION_TITLES

router = APIRouter(tags=["search"])
_search_limit = user_rate_limit("search", "rl_search_per_minute", 60)


def citation_label(title: str | None, section: str | None, page_start: int | None, page_end: int | None, paginated: bool) -> str:
    short = (title or "Untitled")[:70].rstrip()
    if title and len(title) > 70:
        short += "..."
    sec = SECTION_TITLES.get(section or "", (section or "").replace("_", " ").title()) or None
    page = None
    if paginated and page_start:
        page = f"p.{page_start}" if page_end in (None, page_start) else f"p.{page_start}-{page_end}"
    return " - ".join(x for x in (short, sec, page) if x)


@router.post(
    "/search",
    response_model=SearchResponse,
    dependencies=[Depends(_search_limit)],
    summary="Retrieve evidence passages (hybrid search)",
)
def search(body: SearchRequest, user: User = Depends(current_user), db: Session = Depends(get_db)) -> SearchResponse:
    owned_project(db, user, body.project_id)
    t0 = time.perf_counter()
    reranked = body.rerank if body.rerank is not None else get_settings().rerank_enabled
    hits = retrieval.search(
        db, user.id, body.project_id, body.query, top_k=body.top_k, mode=body.mode, rerank=body.rerank,
        filters=retrieval.Filters(body.document_ids, body.sections, body.chunk_types),
    )
    return SearchResponse(
        query=body.query,
        mode=body.mode,
        reranked=bool(reranked) and bool(hits),
        took_ms=int((time.perf_counter() - t0) * 1000),
        hits=[
            HitOut(
                chunk_id=h.chunk_id,
                score=h.score,
                text=h.text,
                ranks=h.ranks,
                citation=Citation(
                    document_id=h.document_id,
                    document_title=h.document_title,
                    source_type=h.source_type,  # type: ignore[arg-type]
                    page_start=h.page_start,
                    page_end=h.page_end,
                    paginated=h.paginated,
                    section=h.section,
                    chunk_type=h.chunk_type,  # type: ignore[arg-type]
                    label=citation_label(h.document_title, h.section, h.page_start, h.page_end, h.paginated),
                ),
            )
            for h in hits
        ],
    )
