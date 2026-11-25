"""Background runs of the evidence-table and risk-of-bias extraction, with progress stored on `work_jobs`."""

from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import Executor, ThreadPoolExecutor
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import new_session
from app.core.errors import AppError
from app.extraction import pipeline, rob
from app.extraction.schema import GROUPS
from app.llm.call import LLMClient
from app.models.orm import Document, WorkJob

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


class WorkRunner:
    def __init__(self, executor: Executor | None = None):
        self._executor = executor or ThreadPoolExecutor(max_workers=get_settings().work_workers, thread_name_prefix="work")

    def submit(self, job_id: uuid.UUID) -> None:
        self._executor.submit(process_work_job, job_id)

    def shutdown(self) -> None:
        if isinstance(self._executor, ThreadPoolExecutor):
            self._executor.shutdown(wait=False, cancel_futures=True)


_runner: WorkRunner | None = None
_lock = threading.Lock()
_llm_factory = None  # tests inject a factory returning an LLMClient over a fake router


def get_runner() -> WorkRunner:
    global _runner
    if _runner is None:
        with _lock:
            if _runner is None:
                _runner = WorkRunner()
    return _runner


def set_runner(runner: WorkRunner | None) -> None:
    global _runner
    _runner = runner


def set_llm_factory(factory) -> None:
    global _llm_factory
    _llm_factory = factory


def create_job(db: Session, user_id: uuid.UUID, project_id: uuid.UUID, kind: str, params: dict) -> WorkJob:
    job = WorkJob(user_id=user_id, project_id=project_id, kind=kind, status="queued", message="Queued", params=params)
    db.add(job)
    db.commit()
    return job


def fail_interrupted_jobs() -> int:
    db = new_session()
    try:
        res = db.execute(update(WorkJob).where(WorkJob.status.in_(("queued", "running"))).values(
            status="failed", error="Interrupted by a server restart; please run it again", finished_at=_now()))
        db.commit()
        return res.rowcount or 0
    finally:
        db.close()


def _set(db: Session, job: WorkJob, **values) -> None:
    for k, v in values.items():
        setattr(job, k, v)
    db.commit()


def process_work_job(job_id: uuid.UUID) -> None:
    db = new_session()
    try:
        job = db.get(WorkJob, job_id)
        if job is None:
            return
        _set(db, job, status="running", started_at=_now(), message="Starting", progress=1)

        def on_wait(_role: str, seconds: float) -> None:
            _set(db, job, message=f"Waiting {int(seconds)}s for the model provider's rate limit")

        llm = _llm_factory(on_wait) if _llm_factory else LLMClient(on_wait=on_wait, reasoning_effort="low", max_retries=8, max_wait_seconds=150)  # background jobs can afford to wait out rate limits
        try:
            doc_ids = [uuid.UUID(x) for x in job.params.get("document_ids") or []] or None
            studies = pipeline.study_documents(db, job.user_id, job.project_id, doc_ids)
            if job.kind == "risk_of_bias":
                studies = [(d, regs) for d, regs in studies if d.source_type != "ctgov"]
            if not studies:
                raise AppError("No ready documents to process in this project", code="no_documents")
            ok, errors = _run(db, job, llm, studies)
            usage = llm.meter.as_dict()
            if ok == 0:
                _set(db, job, status="failed", error=errors[0] if errors else "Nothing was extracted", message="Failed",
                     finished_at=_now(), usage=usage)
            else:
                msg = f"{ok} of {len(studies)} documents done" + (f"; {len(errors)} failed: {errors[0]}" if errors else "")
                _set(db, job, status="ready", progress=100, message=msg, finished_at=_now(), usage=usage,
                     params={**job.params, "errors": errors})
        except Exception as exc:
            db.rollback()
            msg = exc.message if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}"[:500]
            log.exception("work job failed", extra={"job_id": str(job_id), "kind": job.kind})
            job = db.get(WorkJob, job_id)
            if job:
                _set(db, job, status="failed", error=msg, message="Failed", finished_at=_now())
    finally:
        db.close()


def _run(db: Session, job: WorkJob, llm: LLMClient, studies: list[tuple[Document, list[Document]]]) -> tuple[int, list[str]]:
    ok, errors = 0, []
    steps_per_doc = len(GROUPS) if job.kind == "evidence_table" else 1
    total = len(studies) * steps_per_doc
    done = 0
    for doc, regs in studies:
        title = (doc.title or doc.file_name or "document")[:60]

        def tick(_g: str = "", title: str = title) -> None:
            nonlocal done
            done += 1
            _set(db, job, progress=min(99, 1 + int(98 * done / total)), message=f"{title}")

        try:
            if job.kind == "evidence_table":
                cells = pipeline.extract_document(db, llm, job.user_id, job.project_id, doc, regs, on_group=tick)
                pipeline.save_row(db, job.user_id, job.project_id, doc, cells, llm, regs)
            else:
                domains, overall = rob.assess_document(db, llm, job.user_id, job.project_id, doc)
                rob.save_assessment(db, job.user_id, job.project_id, doc, domains, overall, llm)
                tick()
            ok += 1
        except Exception as exc:
            db.rollback()
            msg = exc.message if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}"[:200]
            errors.append(f"{title}: {msg}")
            log.warning("work item failed", extra={"document_id": str(doc.id), "kind": job.kind, "error": msg})
            done = min(total, done + (steps_per_doc if job.kind == "evidence_table" else 0))
    return ok, errors


def latest_job(db: Session, project_id: uuid.UUID, user_id: uuid.UUID, kind: str) -> WorkJob | None:
    return db.scalar(select(WorkJob).where(WorkJob.project_id == project_id, WorkJob.user_id == user_id, WorkJob.kind == kind)
                     .order_by(WorkJob.created_at.desc()).limit(1))
