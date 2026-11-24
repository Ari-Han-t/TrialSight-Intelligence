"""Document ingestion: create documents, run background jobs (parse -> chunk -> embed -> store)."""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from concurrent.futures import Executor, ThreadPoolExecutor
from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import new_session
from app.core.errors import AppError
from app.llm.router import get_router
from app.models.orm import Chunk, Document, DocumentFile, Figure, IngestionJob, Page, TableRecord
from app.services import ctgov, europepmc, quota
from app.services.chunking import ChunkDraft, Para, chunk_paragraphs, make_header, table_chunks
from app.services.embeddings import get_embedder
from app.services.pdf_parser import ParsedPage, ParsedPdf, parse_pdf

log = logging.getLogger(__name__)

FIGURE_PROMPT = (
    "You are describing a figure from a clinical trial publication for a search index. In 2-4 sentences, "
    "state the figure type (e.g. CONSORT flow diagram, Kaplan-Meier curve, forest plot, bar chart), what is "
    "plotted, and any numbers, labels or group names that are legible. Do not speculate beyond what is visible."
)
MAX_DESCRIBED_FIGURES = 12


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------- creation

def _existing(db: Session, project_id: uuid.UUID, user_id: uuid.UUID, sha: str) -> Document | None:
    """The document already in this project for this content, if any. A failed earlier attempt is
    discarded so the same source can simply be imported again."""
    doc = db.scalar(select(Document).where(Document.project_id == project_id, Document.user_id == user_id, Document.sha256 == sha))
    if doc is not None and doc.status == "failed":
        db.delete(doc)
        db.commit()
        return None
    return doc


def _new_job(db: Session, doc: Document, kind: str) -> IngestionJob:
    job = IngestionJob(user_id=doc.user_id, document_id=doc.id, kind=kind, status="queued", message="Queued")
    db.add(job)
    db.flush()
    return job


def create_pdf_document(
    db: Session, user_id: uuid.UUID, project_id: uuid.UUID, filename: str, data: bytes
) -> tuple[Document, IngestionJob | None]:
    """Validate and store a PDF, returning (document, job). job is None when it was a duplicate."""
    quota.enforce(db, user_id, len(data))
    if data[:5] != b"%PDF-":
        raise AppError("File is not a PDF", code="invalid_pdf", status_code=400)
    sha = hashlib.sha256(data).hexdigest()
    dup = _existing(db, project_id, user_id, sha)
    if dup:
        return dup, None
    doc = Document(
        user_id=user_id, project_id=project_id, source_type="pdf", status="queued", sha256=sha,
        file_name=filename[:500], byte_size=len(data), title=filename.rsplit(".", 1)[0][:300],
    )
    db.add(doc)
    db.flush()
    db.add(DocumentFile(document_id=doc.id, user_id=user_id, data=data))
    job = _new_job(db, doc, "pdf")
    db.commit()
    return doc, job


def create_ctgov_document(db: Session, user_id: uuid.UUID, project_id: uuid.UUID, nct_id: str) -> tuple[Document, IngestionJob | None]:
    nct = ctgov.normalize_nct(nct_id)
    sha = hashlib.sha256(f"ctgov:{nct}".encode()).hexdigest()
    dup = _existing(db, project_id, user_id, sha)
    if dup:
        return dup, None
    doc = Document(
        user_id=user_id, project_id=project_id, source_type="ctgov", status="queued", sha256=sha, paginated=False,
        title=nct, nct_ids=[nct], source_url=f"https://clinicaltrials.gov/study/{nct}", extra={"nct_id": nct},
    )
    db.add(doc)
    db.flush()
    job = _new_job(db, doc, "ctgov")
    db.commit()
    return doc, job


def create_pubmed_document(
    db: Session, user_id: uuid.UUID, project_id: uuid.UUID, pmid: str | None, pmcid: str | None
) -> tuple[Document, IngestionJob | None]:
    kind, value = europepmc.normalize_identifier(pmid, pmcid)
    sha = hashlib.sha256(f"pubmed:{kind}:{value}".encode()).hexdigest()
    dup = _existing(db, project_id, user_id, sha)
    if dup:
        return dup, None
    doc = Document(
        user_id=user_id, project_id=project_id, source_type="pubmed", status="queued", sha256=sha,
        title=f"{'PMID ' if kind == 'pmid' else ''}{value}", pmid=value if kind == "pmid" else None,
        pmcid=value if kind == "pmcid" else None, extra={kind: value},
    )
    db.add(doc)
    db.flush()
    job = _new_job(db, doc, "pubmed")
    db.commit()
    return doc, job


# ---------------------------------------------------------------------------- runner

class JobRunner:
    """In-process background worker pool. Jobs are rows in `ingestion_jobs`, so status survives
    restarts as data; jobs interrupted by a restart are marked failed on startup."""

    def __init__(self, executor: Executor | None = None):
        self._executor = executor or ThreadPoolExecutor(max_workers=get_settings().ingestion_workers, thread_name_prefix="ingest")

    def submit(self, job_id: uuid.UUID) -> None:
        self._executor.submit(process_job, job_id)

    def shutdown(self) -> None:
        if isinstance(self._executor, ThreadPoolExecutor):
            self._executor.shutdown(wait=False, cancel_futures=True)


class InlineExecutor(Executor):
    """Runs jobs synchronously (tests, eval scripts)."""

    def submit(self, fn, /, *args, **kwargs):  # type: ignore[override]
        from concurrent.futures import Future

        fut: Future = Future()
        try:
            fut.set_result(fn(*args, **kwargs))
        except Exception as exc:  # pragma: no cover - process_job swallows errors itself
            fut.set_exception(exc)
        return fut


_runner: JobRunner | None = None
_runner_lock = threading.Lock()


def get_runner() -> JobRunner:
    global _runner
    if _runner is None:
        with _runner_lock:
            if _runner is None:
                _runner = JobRunner()
    return _runner


def set_runner(runner: JobRunner | None) -> None:
    global _runner
    _runner = runner


def fail_interrupted_jobs() -> int:
    db = new_session()
    try:
        stale = ("queued", "parsing", "embedding")
        msg = "Interrupted by a server restart; please re-import"
        ids = [r for r in db.scalars(select(IngestionJob.document_id).where(IngestionJob.status.in_(stale)))]
        db.execute(update(IngestionJob).where(IngestionJob.status.in_(stale)).values(status="failed", error=msg, finished_at=_now()))
        if ids:
            db.execute(update(Document).where(Document.id.in_(ids), Document.status != "ready").values(status="failed", error=msg))
        db.commit()
        return len(ids)
    finally:
        db.close()


# ---------------------------------------------------------------------------- processing

def _set_job(db: Session, job: IngestionJob, status: str, progress: int, message: str) -> None:
    job.status, job.progress, job.message = status, progress, message
    db.commit()


def process_job(job_id: uuid.UUID) -> None:
    db = new_session()
    try:
        job = db.get(IngestionJob, job_id)
        if job is None:
            return
        doc = db.get(Document, job.document_id)
        assert doc is not None
        job.started_at = _now()
        doc.status = "processing"
        _set_job(db, job, "parsing", 5, "Parsing")
        try:
            parsed, chunk_type = _load_and_parse(db, doc, job)
            _persist(db, doc, job, parsed, chunk_type)
            doc.status, doc.error = "ready", None
            job.finished_at = _now()
            _set_job(db, job, "ready", 100, "Ready")
            log.info("ingestion complete", extra={"document_id": str(doc.id), "kind": job.kind})
        except Exception as exc:
            db.rollback()
            msg = exc.message if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}"[:500]
            log.exception("ingestion failed", extra={"document_id": str(doc.id), "kind": job.kind})
            _cleanup_partial(db, doc.id)
            doc = db.get(Document, job.document_id)
            job = db.get(IngestionJob, job_id)
            if doc and job:
                doc.status, doc.error = "failed", msg
                job.status, job.error, job.message, job.finished_at = "failed", msg, "Failed", _now()
                db.commit()
    finally:
        db.close()


def _cleanup_partial(db: Session, doc_id: uuid.UUID) -> None:
    for model in (Chunk, Figure, TableRecord, Page):
        db.execute(delete(model).where(model.document_id == doc_id))
    db.commit()


def _load_and_parse(db: Session, doc: Document, job: IngestionJob) -> tuple[ParsedPdf, str]:
    s = get_settings()
    if job.kind == "pdf":
        data = db.scalar(select(DocumentFile.data).where(DocumentFile.document_id == doc.id))
        if data is None:
            raise AppError("Stored file is missing", code="missing_file")
        parsed = parse_pdf(bytes(data), max_pages=s.max_pages_per_document)
        _apply_metadata(doc, parsed)
        return parsed, "text"

    if job.kind == "ctgov":
        study = ctgov.parse_study(ctgov.fetch_study(doc.extra["nct_id"]))
        doc.title = study.title[:1000]
        doc.year = study.year
        doc.journal = "ClinicalTrials.gov"
        doc.nct_ids = [study.nct_id]
        doc.extra = {**doc.extra, **study.extra}
        parsed = ParsedPdf()
        for i, sec in enumerate(study.sections, 1):
            parsed.pages.append(ParsedPage(i, sec.text, None))
            for line in sec.text.split("\n"):
                if line.strip():
                    parsed.paras.append(Para(i, sec.key, line.strip()))
        doc.page_count = len(parsed.pages)
        return parsed, "registry"

    if job.kind == "pubmed":
        rec = europepmc.fetch_record(pmid=doc.extra.get("pmid"), pmcid=doc.extra.get("pmcid"))
        doc.title, doc.authors, doc.year, doc.journal, doc.doi = rec.title[:1000], rec.authors, rec.year, rec.journal, rec.doi
        doc.pmid, doc.pmcid, doc.source_url = rec.pmid, rec.pmcid, rec.source_url
        doc.extra = {**doc.extra, "license": rec.license, "open_access": rec.is_open_access}
        got = europepmc.fetch_open_access_pdf(rec, s.max_file_bytes) if rec.is_open_access else None
        if got and _try_store_pdf(db, doc, got[0]):
            parsed = parse_pdf(got[0], max_pages=s.max_pages_per_document)
            doc.extra = {**doc.extra, "full_text": "pdf"}
            keep = (doc.title, doc.authors, doc.year, doc.doi)
            _apply_metadata(doc, parsed)
            doc.title, doc.authors, doc.year, doc.doi = (keep[0] or doc.title, keep[1] or doc.authors, keep[2] or doc.year, keep[3] or doc.doi)
            return parsed, "text"
        xml = europepmc.fetch_fulltext_xml(rec.pmcid) if rec.pmcid and rec.is_open_access else None
        if xml:
            try:
                parsed = europepmc.jats_to_parsed(xml, rec.abstract)
            except Exception:
                parsed = None
            if parsed and len(parsed.paras) > 3:
                doc.paginated, doc.extra = False, {**doc.extra, "full_text": "xml"}
                doc.page_count = len(parsed.pages)
                doc.nct_ids = sorted(set(doc.nct_ids) | set(parsed.metadata.nct_ids))
                return parsed, "text"
        if not rec.abstract:
            raise AppError("No abstract or open-access full text is available for this record", code="no_content")
        parsed = europepmc.abstract_to_parsed(rec)
        doc.paginated, doc.abstract_only = False, True
        doc.extra = {**doc.extra, "full_text": "abstract"}
        doc.page_count = 1
        doc.nct_ids = sorted(set(doc.nct_ids) | set(parsed.metadata.nct_ids))
        return parsed, "text"

    raise AppError(f"Unknown job kind {job.kind}")


def _try_store_pdf(db: Session, doc: Document, data: bytes) -> bool:
    """Keep the downloaded OA PDF (for the viewer) if it fits the user's quota."""
    s = get_settings()
    try:
        quota.check_upload_allowed(len(data), quota.used_bytes(db, doc.user_id), max_file=s.max_file_bytes, quota=s.user_quota_bytes)
    except AppError:
        return False
    db.add(DocumentFile(document_id=doc.id, user_id=doc.user_id, data=data))
    doc.byte_size = len(data)
    db.flush()
    return True


def _apply_metadata(doc: Document, parsed: ParsedPdf) -> None:
    md = parsed.metadata
    doc.title = md.title or doc.title
    doc.authors = md.authors or doc.authors or []
    doc.year = md.year or doc.year
    doc.doi = md.doi or doc.doi
    doc.nct_ids = sorted(set(doc.nct_ids or []) | set(md.nct_ids))
    doc.page_count = len(parsed.pages)


def _persist(db: Session, doc: Document, job: IngestionJob, parsed: ParsedPdf, base_chunk_type: str) -> None:
    s = get_settings()
    # pages
    for p in parsed.pages:
        db.add(Page(document_id=doc.id, user_id=doc.user_id, page_number=p.number, text=p.text, thumbnail=p.thumbnail))
    # tables
    table_ids: list[uuid.UUID] = []
    for t in parsed.tables:
        rec = TableRecord(document_id=doc.id, user_id=doc.user_id, page_number=t.page, caption=t.caption, markdown=t.markdown, rows=t.rows)
        db.add(rec)
        db.flush()
        table_ids.append(rec.id)
    # figures (optionally described by a vision model)
    figure_ids: list[uuid.UUID] = []
    described = 0
    router = get_router() if s.describe_figures else None
    for f in parsed.figures:
        description = None
        if router and f.image and described < MAX_DESCRIBED_FIGURES:
            try:
                description = router.describe_image(f.image, f.mime or "image/png", FIGURE_PROMPT).text.strip() or None
                described += 1
            except AppError:
                log.warning("figure description unavailable; continuing with caption only")
                router = None
        rec = Figure(document_id=doc.id, user_id=doc.user_id, page_number=f.page, caption=f.caption, description=description,
                     image=f.image, image_mime=f.mime)
        db.add(rec)
        db.flush()
        figure_ids.append(rec.id)
        f.description = description
    db.commit()

    # chunk drafts
    title = doc.title if doc.source_type != "ctgov" else f"{doc.nct_ids[0] if doc.nct_ids else ''} {doc.extra.get('brief_title') or ''}".strip()
    drafts: list[ChunkDraft] = chunk_paragraphs(
        parsed.paras, title=title, target_words=s.chunk_target_words, overlap_words=s.chunk_overlap_words, paginated=doc.paginated
    )
    if base_chunk_type == "registry":
        for d in drafts:
            d.chunk_type = "registry"
    for i, t in enumerate(parsed.tables):
        drafts += table_chunks(t.rows, t.caption, t.page, title=title, table_index=i, paginated=doc.paginated)
    for i, f in enumerate(parsed.figures):
        text = f.caption + (f"\nFigure description: {f.description}" if f.description else "")
        drafts.append(ChunkDraft(text=text, section=None, page_start=f.page, page_end=f.page, chunk_type="figure",
                                 header=make_header(title, "Figure", f.page, f.page, doc.paginated), figure_index=i))
    drafts.sort(key=lambda d: (d.page_start or 0, d.chunk_type != "text"))
    if not drafts:
        raise AppError("No extractable text found (scanned PDFs need OCR, which is not supported yet)", code="no_text")

    _set_job(db, job, "embedding", 40, f"Embedding {len(drafts)} chunks")
    embedder = get_embedder()
    inputs = [f"{d.header}\n{d.text}" if d.header else d.text for d in drafts]
    vectors: list[list[float]] = []
    step = max(1, s.embedding_batch_size * 4)
    for start in range(0, len(inputs), step):
        vectors += embedder.embed_documents(inputs[start : start + step])
        job.progress = 40 + int(55 * len(vectors) / len(inputs))
        db.commit()

    for idx, (d, vec) in enumerate(zip(drafts, vectors)):
        db.add(Chunk(
            document_id=doc.id, project_id=doc.project_id, user_id=doc.user_id, chunk_index=idx, chunk_type=d.chunk_type,
            section=d.section, page_start=d.page_start, page_end=d.page_end, header=d.header, text=d.text, embedding=vec,
            table_id=table_ids[d.table_index] if d.table_index is not None else None,
            figure_id=figure_ids[d.figure_index] if d.figure_index is not None else None,
        ))
    db.commit()
