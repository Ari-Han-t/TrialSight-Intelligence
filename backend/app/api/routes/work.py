"""Work products: evidence table, risk of bias, forest-plot data, reports."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owned_project, user_rate_limit
from app.core.db import get_db
from app.core.errors import AppError, NotFoundError
from app.extraction import export, forest, rob
from app.extraction.schema import FIELD_BY_KEY, ROB_KEYS, coerce_value
from app.extraction.views import evidence_view, rob_view
from app.models.orm import CellEdit, Chunk, EvidenceRow, Report, RobAssessment, User, WorkJob
from app.work import report as report_mod
from app.work import runner

router = APIRouter(tags=["work products"])
_work_limit = user_rate_limit("work", "rl_work_per_hour", 3600)


# ------------------------------------------------------------------------------ models
class RunIn(BaseModel):
    document_ids: list[uuid.UUID] | None = Field(default=None, description="Restrict to these documents (default: all ready documents)")


class WorkJobOut(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    progress: int
    message: str | None
    error: str | None
    usage: dict
    created_at: str
    finished_at: str | None


class CellPatch(BaseModel):
    value: Any = Field(default=None, description="New value (omit to keep it). null marks the field as not reported")
    status: Literal["extracted", "not_reported", "needs_review"] | None = None
    citations: list[int] | None = Field(default=None, description="Chunk ids of the supporting passages")
    note: str | None = Field(default=None, max_length=500)


class DomainPatch(BaseModel):
    judgement: Literal["low", "some_concerns", "high", "no_information"] | None = None
    rationale: str | None = Field(default=None, max_length=600)


class OverallPatch(BaseModel):
    judgement: Literal["low", "some_concerns", "high"]


class ReportIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    question: str | None = Field(default=None, max_length=2000)
    document_ids: list[uuid.UUID] | None = None


class ReportOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    question: str
    markdown: str
    created_at: str
    meta: dict


def _job_out(j: WorkJob) -> WorkJobOut:
    return WorkJobOut(id=j.id, kind=j.kind, status=j.status, progress=j.progress, message=j.message, error=j.error, usage=j.usage,
                      created_at=j.created_at.isoformat(), finished_at=j.finished_at.isoformat() if j.finished_at else None)


def _start(db: Session, user: User, project_id: uuid.UUID, kind: str, body: RunIn) -> WorkJobOut:
    owned_project(db, user, project_id)
    active = db.scalar(select(WorkJob).where(WorkJob.project_id == project_id, WorkJob.kind == kind, WorkJob.status.in_(("queued", "running"))))
    if active is not None:
        raise AppError("This is already running for the project", code="already_running", status_code=409)
    job = runner.create_job(db, user.id, project_id, kind, {"document_ids": [str(d) for d in body.document_ids or []]})
    runner.get_runner().submit(job.id)
    return _job_out(job)


# ------------------------------------------------------------------------------ jobs
@router.get("/work-jobs/{job_id}", response_model=WorkJobOut, summary="Status and progress of an evidence-table / risk-of-bias run")
def get_work_job(job_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> WorkJobOut:
    job = db.get(WorkJob, job_id)
    if job is None or job.user_id != user.id:
        raise NotFoundError("Job not found")
    return _job_out(job)


@router.get("/projects/{project_id}/work-jobs", response_model=list[WorkJobOut])
def list_work_jobs(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[WorkJobOut]:
    owned_project(db, user, project_id)
    rows = db.scalars(select(WorkJob).where(WorkJob.project_id == project_id, WorkJob.user_id == user.id).order_by(WorkJob.created_at.desc()).limit(20))
    return [_job_out(j) for j in rows]


# ------------------------------------------------------------------------------ evidence table
@router.post("/projects/{project_id}/evidence-table", response_model=WorkJobOut, status_code=202, dependencies=[Depends(_work_limit)],
             summary="Extract the evidence table (background job)")
def run_evidence_table(project_id: uuid.UUID, body: RunIn | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)) -> WorkJobOut:
    return _start(db, user, project_id, "evidence_table", body or RunIn())


@router.get("/projects/{project_id}/evidence-table", summary="The evidence table with citations resolved")
def get_evidence_table(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    owned_project(db, user, project_id)
    job = runner.latest_job(db, project_id, user.id, "evidence_table")
    return {**evidence_view(db, user.id, project_id), "job": _job_out(job) if job else None}


def _row(db: Session, user: User, project_id: uuid.UUID, row_id: uuid.UUID) -> EvidenceRow:
    owned_project(db, user, project_id)
    row = db.get(EvidenceRow, row_id)
    if row is None or row.user_id != user.id or row.project_id != project_id:
        raise NotFoundError("Row not found")
    return row


@router.patch("/projects/{project_id}/evidence-table/rows/{row_id}/cells/{field}", summary="Edit one cell (history is kept)")
def patch_cell(project_id: uuid.UUID, row_id: uuid.UUID, field: str, body: CellPatch, user: User = Depends(current_user),
               db: Session = Depends(get_db)) -> dict:
    row = _row(db, user, project_id, row_id)
    spec = FIELD_BY_KEY.get(field)
    if spec is None:
        raise NotFoundError(f"Unknown field '{field}'")
    old = row.cells.get(field) or {"value": None, "citations": [], "confidence": "low", "status": "not_reported", "edited": False}
    new = dict(old)
    fields = body.model_fields_set
    if "value" in fields:
        if body.value is None or body.value == "":
            new.update(value=None, status="not_reported")
        else:
            try:
                new["value"] = coerce_value(spec, body.value)
            except (ValueError, TypeError) as exc:
                raise AppError(f"Value does not fit field '{field}' ({spec.kind}): {exc}", code="invalid_value", status_code=422) from None
            new["status"] = "extracted"
    if body.citations is not None:
        found = set(db.scalars(select(Chunk.id).where(Chunk.id.in_(body.citations), Chunk.project_id == project_id, Chunk.user_id == user.id)))
        if found != set(body.citations):
            raise AppError("Some citations are not passages of this project", code="invalid_citation", status_code=422)
        new["citations"] = list(dict.fromkeys(body.citations))
    if body.status is not None:
        new["status"] = body.status
    if body.note is not None:
        new["note"] = body.note
    new.update(edited=True, confidence="high" if new["status"] == "extracted" else new.get("confidence", "low"))
    db.add(CellEdit(user_id=user.id, project_id=project_id, target="evidence", target_id=row.id, field=field, old=old, new=new))
    row.cells = {**row.cells, field: new}
    db.commit()
    view = evidence_view(db, user.id, project_id)
    return next(r["cells"][field] for r in view["rows"] if r["id"] == str(row.id))


@router.get("/projects/{project_id}/evidence-table/rows/{row_id}/history", summary="Edit history of a row")
def row_history(project_id: uuid.UUID, row_id: uuid.UUID, field: str | None = None, user: User = Depends(current_user),
                db: Session = Depends(get_db)) -> list[dict]:
    row = _row(db, user, project_id, row_id)
    q = select(CellEdit).where(CellEdit.target == "evidence", CellEdit.target_id == row.id).order_by(CellEdit.created_at.desc(), CellEdit.id.desc())
    if field:
        q = q.where(CellEdit.field == field)
    return [{"id": e.id, "field": e.field, "old": e.old, "new": e.new, "user_id": str(e.user_id), "at": e.created_at.isoformat()} for e in db.scalars(q)]


@router.get("/projects/{project_id}/evidence-table/export", response_class=Response, summary="Export the evidence table as CSV or XLSX")
def export_table(project_id: uuid.UUID, format: Literal["csv", "xlsx"] = "xlsx", include_rob: bool = True, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> Response:
    owned_project(db, user, project_id)
    ev = evidence_view(db, user.id, project_id)
    if not ev["rows"]:
        raise AppError("The evidence table is empty; run the extraction first", code="no_evidence_table", status_code=409)
    rb = rob_view(db, user.id, project_id) if include_rob else None
    if rb is not None and not rb["assessments"]:
        rb = None
    if format == "csv":
        return Response(export.to_csv(ev, rb).encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="evidence-table.csv"'})
    return Response(export.to_xlsx(ev, rb), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="evidence-table.xlsx"'})


# ------------------------------------------------------------------------------ risk of bias
@router.post("/projects/{project_id}/risk-of-bias", response_model=WorkJobOut, status_code=202, dependencies=[Depends(_work_limit)],
             summary="Draft Cochrane RoB 2 assessments (background job; AI-assisted draft for reviewer confirmation)")
def run_rob(project_id: uuid.UUID, body: RunIn | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)) -> WorkJobOut:
    return _start(db, user, project_id, "risk_of_bias", body or RunIn())


@router.get("/projects/{project_id}/risk-of-bias", summary="Risk-of-bias assessments with supporting quotes and citations")
def get_rob(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    owned_project(db, user, project_id)
    job = runner.latest_job(db, project_id, user.id, "risk_of_bias")
    return {**rob_view(db, user.id, project_id), "job": _job_out(job) if job else None}


def _assessment(db: Session, user: User, project_id: uuid.UUID, aid: uuid.UUID) -> RobAssessment:
    owned_project(db, user, project_id)
    a = db.get(RobAssessment, aid)
    if a is None or a.user_id != user.id or a.project_id != project_id:
        raise NotFoundError("Assessment not found")
    return a


def _rob_one(db: Session, user: User, project_id: uuid.UUID, aid: uuid.UUID) -> dict:
    return next(a for a in rob_view(db, user.id, project_id)["assessments"] if a["id"] == str(aid))


@router.patch("/projects/{project_id}/risk-of-bias/{assessment_id}/domains/{domain}", summary="Edit a domain judgement (history is kept)")
def patch_domain(project_id: uuid.UUID, assessment_id: uuid.UUID, domain: str, body: DomainPatch, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    a = _assessment(db, user, project_id, assessment_id)
    if domain not in ROB_KEYS:
        raise NotFoundError(f"Unknown domain '{domain}'")
    old = a.domains[domain]
    new = {**old, "edited": True}
    if body.judgement is not None:
        new["judgement"] = body.judgement
    if body.rationale is not None:
        new["rationale"] = body.rationale
    new["status"] = "extracted" if new["judgement"] != "no_information" else "needs_review"
    db.add(CellEdit(user_id=user.id, project_id=project_id, target="rob", target_id=a.id, field=domain, old=old, new=new))
    a.domains = {**a.domains, domain: new}
    if not a.overall.get("edited"):
        a.overall = rob.overall_from(a.domains)
    db.commit()
    return _rob_one(db, user, project_id, a.id)


@router.patch("/projects/{project_id}/risk-of-bias/{assessment_id}/overall", summary="Override the overall judgement")
def patch_overall(project_id: uuid.UUID, assessment_id: uuid.UUID, body: OverallPatch, user: User = Depends(current_user),
                  db: Session = Depends(get_db)) -> dict:
    a = _assessment(db, user, project_id, assessment_id)
    new = {"judgement": body.judgement, "derived": False, "edited": True, "note": "Set by a reviewer."}
    db.add(CellEdit(user_id=user.id, project_id=project_id, target="rob", target_id=a.id, field="overall", old=a.overall, new=new))
    a.overall = new
    db.commit()
    return _rob_one(db, user, project_id, a.id)


# ------------------------------------------------------------------------------ forest plot
@router.get("/projects/{project_id}/forest", summary="Per-study effect estimates for a forest plot")
def get_forest(project_id: uuid.UUID, measure: Literal["RR", "OR", "RD", "HR"] = "RR", pool: bool = Query(False, description="Add a fixed-effect inverse-variance pooled estimate (ratio measures only)"),
               user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    owned_project(db, user, project_id)
    return forest.build_forest(evidence_view(db, user.id, project_id), measure, pool)


# ------------------------------------------------------------------------------ reports
def _report_out(r: Report) -> ReportOut:
    return ReportOut(id=r.id, project_id=r.project_id, title=r.title, question=r.question, markdown=r.markdown, created_at=r.created_at.isoformat(),
                     meta={k: v for k, v in r.meta.items() if k != "cites"})


@router.post("/projects/{project_id}/report", response_model=ReportOut, status_code=201, dependencies=[Depends(_work_limit)],
             summary="Build an evidence summary report from the stored evidence table, risk of bias and effect sizes")
def create_report(project_id: uuid.UUID, body: ReportIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> ReportOut:
    project = owned_project(db, user, project_id)
    blocks, meta = report_mod.build_blocks(db, user.id, project, body.title, body.question, body.document_ids)
    title = blocks[0]["text"]
    r = Report(user_id=user.id, project_id=project_id, title=title[:300], question=(body.question or "")[:2000], blocks=blocks,
               markdown=report_mod.to_markdown(blocks, meta["cites"]), meta=meta)
    db.add(r)
    db.commit()
    return _report_out(r)


@router.get("/projects/{project_id}/reports", response_model=list[ReportOut])
def list_reports(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[ReportOut]:
    owned_project(db, user, project_id)
    return [_report_out(r) for r in db.scalars(select(Report).where(Report.project_id == project_id, Report.user_id == user.id)
                                                 .order_by(Report.created_at.desc()).limit(50))]


@router.get("/reports/{report_id}", response_class=Response, summary="Download a report as Markdown, DOCX or PDF (or JSON metadata)")
def download_report(report_id: uuid.UUID, format: Literal["json", "md", "docx", "pdf"] = "json", user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if r is None or r.user_id != user.id:
        raise NotFoundError("Report not found")
    cites = r.meta.get("cites", {})
    if format == "json":
        return JSONResponse(_report_out(r).model_dump(mode="json"))
    name = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in r.title)[:60].strip("-") or "report"
    if format == "md":
        return Response(r.markdown.encode("utf-8"), media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
    if format == "docx":
        return Response(report_mod.to_docx(r.blocks, cites), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{name}.docx"'})
    return Response(report_mod.to_pdf(r.blocks, cites), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'})
