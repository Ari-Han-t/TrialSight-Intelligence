"""Read models of the stored work products: evidence table and risk of bias with citations resolved."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.citations import best_quote, resolve_citations
from app.extraction.schema import DISCLAIMER, FIELD_BY_KEY, FIELDS, ROB_DOMAINS
from app.models.orm import Document, EvidenceRow, RobAssessment

FIELD_META = [{"key": f.key, "label": f.label, "kind": f.kind, "group": f.group} for f in FIELDS]
ROB_META = [{"key": k, "label": lbl} for k, lbl, _ in ROB_DOMAINS]


def format_value(kind: str, value: Any) -> str:
    """Human-readable form of a cell value (CSV/XLSX/report)."""
    if value is None:
        return ""
    if kind == "counts" and isinstance(value, dict):
        what = f"{value.get('outcome')}: " if value.get("outcome") else ""
        return (f"{what}intervention {value['intervention_events']}/{value['intervention_n']} vs "
                f"comparator {value['comparator_events']}/{value['comparator_n']}")
    if kind == "effect" and isinstance(value, dict):
        ci = f" (95% CI {value['ci_low']} to {value['ci_high']})" if value.get("ci_low") is not None and value.get("ci_high") is not None else ""
        p = f", p {value['p_value']}" if value.get("p_value") else ""
        return f"{value.get('measure', '')} {value['estimate']}{ci}{p}".strip()
    return str(value)


def _doc_info(d: Document) -> dict:
    return {"document_id": str(d.id), "document_title": d.title or d.file_name, "year": d.year, "source_type": d.source_type,
            "doi": d.doi, "pmid": d.pmid, "pmcid": d.pmcid, "nct_ids": d.nct_ids, "authors": d.authors, "abstract_only": d.abstract_only}


def _resolve(db: Session, user_id: uuid.UUID, ids: set[int]) -> dict[int, dict]:
    return {c["chunk_id"]: c for c in resolve_citations(db, user_id, sorted(ids), keep_text=True)}


def _cite_for(base: dict, hint: str) -> dict:
    """The citation with the quote chosen for this particular cell (a passage can support several fields)."""
    c = {k: v for k, v in base.items() if k != "_text"}
    c["quote"] = best_quote(base["_text"], hint)
    return c


def evidence_view(db: Session, user_id: uuid.UUID, project_id: uuid.UUID) -> dict:
    rows = db.execute(
        select(EvidenceRow, Document).join(Document, Document.id == EvidenceRow.document_id)
        .where(EvidenceRow.project_id == project_id, EvidenceRow.user_id == user_id).order_by(Document.year.desc().nullslast(), Document.title)
    ).all()
    ids = {c for r, _ in rows for cell in r.cells.values() for c in cell.get("citations", [])}
    cites = _resolve(db, user_id, ids)
    out = []
    for r, d in rows:
        cells = {}
        for key, cell in r.cells.items():
            spec = FIELD_BY_KEY.get(key)
            display = format_value(spec.kind if spec else "text", cell.get("value"))
            hint = f"{spec.label if spec else key} {display}"
            cells[key] = {**cell, "display": display, "citations": [_cite_for(cites[c], hint) for c in cell.get("citations", []) if c in cites]}
        out.append({"id": str(r.id), **_doc_info(d), "cells": cells, "meta": r.meta, "updated_at": r.updated_at.isoformat()})
    return {"fields": FIELD_META, "rows": out, "disclaimer": DISCLAIMER}


def rob_view(db: Session, user_id: uuid.UUID, project_id: uuid.UUID) -> dict:
    rows = db.execute(
        select(RobAssessment, Document).join(Document, Document.id == RobAssessment.document_id)
        .where(RobAssessment.project_id == project_id, RobAssessment.user_id == user_id).order_by(Document.year.desc().nullslast(), Document.title)
    ).all()
    ids = {e["chunk_id"] for r, _ in rows for dom in r.domains.values() for e in dom.get("evidence", [])}
    cites = _resolve(db, user_id, ids)
    out = []
    for r, d in rows:
        domains = {}
        for key, dom in r.domains.items():
            domains[key] = {**dom, "evidence": [{**e, "citation": _cite_for(cites[e["chunk_id"]], e.get("quote", "")) if e["chunk_id"] in cites else None}
                                                for e in dom.get("evidence", [])]}
        out.append({"id": str(r.id), **_doc_info(d), "domains": domains, "overall": r.overall, "meta": r.meta,
                    "updated_at": r.updated_at.isoformat()})
    return {"domains": ROB_META, "assessments": out, "disclaimer": DISCLAIMER}
