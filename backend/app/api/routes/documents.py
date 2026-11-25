from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owned_document, owned_job, owned_project, user_rate_limit
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import AppError, NotFoundError
from app.models.orm import Document, DocumentFile, IngestionJob, Page, User
from app.schemas.api import (
    CtgovImport,
    DocumentOut,
    DocumentPage,
    ImportResponse,
    JobOut,
    PubmedImport,
    PubmedResult,
    PubmedSearchIn,
)
from app.services import europepmc, ingestion, page_render

router = APIRouter(tags=["documents"])

_import_limit = user_rate_limit("import", "rl_import_per_hour", 3600)
_upload_limit = user_rate_limit("upload", "rl_upload_per_hour", 3600)
_search_limit = user_rate_limit("pubmed_search", "rl_search_per_minute", 60)


def _respond(doc: Document, job: IngestionJob | None) -> ImportResponse:
    if job is not None:
        ingestion.get_runner().submit(job.id)
    return ImportResponse(
        document=DocumentOut.model_validate(doc),
        job=JobOut.model_validate(job) if job else None,
        duplicate=job is None,
    )


@router.post(
    "/projects/{project_id}/documents/upload",
    response_model=ImportResponse,
    status_code=202,
    dependencies=[Depends(_upload_limit)],
    summary="Upload a PDF",
)
def upload_document(
    project_id: uuid.UUID,
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ImportResponse:
    owned_project(db, user, project_id)
    limit = get_settings().max_file_bytes
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise AppError(f"File exceeds the {limit // (1024 * 1024)} MB per-file limit", code="file_too_large", status_code=413)
    doc, job = ingestion.create_pdf_document(db, user.id, project_id, file.filename or "document.pdf", data)
    return _respond(doc, job)


@router.post(
    "/projects/{project_id}/documents/import/ctgov",
    response_model=ImportResponse,
    status_code=202,
    dependencies=[Depends(_import_limit)],
    summary="Import a ClinicalTrials.gov study by NCT ID",
)
def import_ctgov(
    project_id: uuid.UUID, body: CtgovImport, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> ImportResponse:
    owned_project(db, user, project_id)
    doc, job = ingestion.create_ctgov_document(db, user.id, project_id, body.nct_id)
    return _respond(doc, job)


@router.post(
    "/projects/{project_id}/documents/import/pubmed",
    response_model=ImportResponse,
    status_code=202,
    dependencies=[Depends(_import_limit)],
    summary="Import a PubMed / PMC article by PMID or PMCID",
)
def import_pubmed(
    project_id: uuid.UUID, body: PubmedImport, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> ImportResponse:
    owned_project(db, user, project_id)
    doc, job = ingestion.create_pubmed_document(db, user.id, project_id, body.pmid, body.pmcid)
    return _respond(doc, job)


@router.post(
    "/pubmed/search",
    response_model=list[PubmedResult],
    dependencies=[Depends(_search_limit)],
    summary="Search PubMed / Europe PMC",
)
def pubmed_search(body: PubmedSearchIn, user: User = Depends(current_user)) -> list[PubmedResult]:
    records = europepmc.search(body.query, open_access_only=body.open_access_only, page_size=body.page_size)
    return [
        PubmedResult(
            pmid=r.pmid, pmcid=r.pmcid, title=r.title, authors=r.authors, year=r.year, journal=r.journal,
            doi=r.doi, abstract=r.abstract, is_open_access=r.is_open_access, license=r.license,
            has_pdf_link=bool(r.pdf_urls),
        )
        for r in records
    ]


@router.get("/projects/{project_id}/documents", response_model=list[DocumentOut])
def list_documents(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[Document]:
    owned_project(db, user, project_id)
    return list(
        db.scalars(
            select(Document)
            .where(Document.project_id == project_id, Document.user_id == user.id)
            .order_by(Document.created_at.desc())
        )
    )


@router.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(document_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Document:
    return owned_document(db, user, document_id)


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    db.delete(owned_document(db, user, document_id))
    db.commit()
    page_render.pdf_cache.discard(document_id)
    return Response(status_code=204)


@router.get(
    "/documents/{document_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
    summary="Download the original PDF",
)
def download_pdf(document_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    doc = owned_document(db, user, document_id)
    data = db.scalar(
        select(DocumentFile.data).where(DocumentFile.document_id == doc.id, DocumentFile.user_id == user.id)
    )
    if data is None:
        raise NotFoundError("This document has no stored PDF")
    name = (doc.file_name or f"{doc.id}.pdf").replace('"', "")
    return Response(bytes(data), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})


@router.get("/documents/{document_id}/pages", response_model=list[DocumentPage])
def list_pages(document_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[DocumentPage]:
    doc = owned_document(db, user, document_id)
    rows = db.execute(
        select(Page.page_number, Page.text, Page.label)
        .where(Page.document_id == doc.id, Page.user_id == user.id)
        .order_by(Page.page_number)
    ).all()
    return [DocumentPage(page_number=n, text=t, label=lbl) for n, t, lbl in rows]


@router.get(
    "/documents/{document_id}/pages/{page_number}/thumbnail",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
    summary="Page thumbnail (PNG)",
)
def page_thumbnail(
    document_id: uuid.UUID, page_number: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    doc = owned_document(db, user, document_id)
    thumb = db.scalar(
        select(Page.thumbnail).where(
            Page.document_id == doc.id, Page.user_id == user.id, Page.page_number == page_number
        )
    )
    if thumb is None:
        raise NotFoundError("No thumbnail for this page")
    return Response(bytes(thumb), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get(
    "/documents/{document_id}/pages/{page_number}/image",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
    summary="Render a page of the stored PDF as a PNG, optionally highlighting a quoted passage",
)
def page_image(
    document_id: uuid.UUID,
    page_number: int,
    width: int = Query(900, ge=300, le=1600),
    highlight: str | None = Query(None, max_length=600, description="Passage to highlight (best effort; see X-Highlight-Count)"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    doc = owned_document(db, user, document_id)
    data = page_render.pdf_cache.get(doc.id)
    if data is None:
        raw = db.scalar(select(DocumentFile.data).where(DocumentFile.document_id == doc.id, DocumentFile.user_id == user.id))
        if raw is None:
            raise NotFoundError("This document has no stored PDF")
        data = bytes(raw)
        page_render.pdf_cache.put(doc.id, data)
    try:
        out = page_render.render_page(data, page_number, width, highlight)
    except page_render.PageOutOfRange as exc:
        raise NotFoundError(str(exc)) from None
    return Response(
        out.png, media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600", "X-Highlight-Count": str(out.highlights),
                 "Access-Control-Expose-Headers": "X-Highlight-Count"},
    )


@router.get("/jobs/{job_id}", response_model=JobOut, summary="Ingestion job status")
def get_job(job_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> IngestionJob:
    return owned_job(db, user, job_id)


@router.get("/projects/{project_id}/jobs", response_model=list[JobOut], summary="Recent ingestion jobs in a project")
def list_jobs(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[IngestionJob]:
    owned_project(db, user, project_id)
    return list(
        db.scalars(
            select(IngestionJob)
            .join(Document, Document.id == IngestionJob.document_id)
            .where(Document.project_id == project_id, IngestionJob.user_id == user.id)
            .order_by(IngestionJob.created_at.desc())
            .limit(50)
        )
    )
