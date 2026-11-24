"""Download and ingest the evaluation corpus (open-access, CC BY RCTs) with the app's own import code.

    python -m eval.fetch_papers

The papers are not stored in git: they are fetched from Europe PMC / the publishers' open-access links and
ingested into a dedicated eval user + project in the configured database."""

from __future__ import annotations

from sqlalchemy import select

from app.core.db import new_session
from app.models.orm import Document, IngestionJob
from app.services import ingestion
from eval.common import get_or_create_context

# PMCID -> short label (licence: CC BY for all; see Europe PMC record)
PAPERS = {
    "PMC6937915": "Oxytocin ED50/ED95 dose-finding at caesarean delivery (BMC Pregnancy Childbirth 2019)",
    "PMC9012360": "Vitamin D3 supplementation in pregnancy and lactation, HIV-positive women (PLoS Med 2022)",
    "PMC9591057": "Monthly SP-AQ vs DP malaria chemoprevention (PLoS Med 2022)",
    "PMC9455881": "Tighter or less tight glycaemic targets in gestational diabetes (PLoS Med 2022)",
    "PMC9255731": "Multicomponent intervention to shorten thrombolytic door-to-needle time (PLoS Med 2022)",
}


def main() -> None:
    db = new_session()
    ctx = get_or_create_context(db)
    for pmcid in PAPERS:
        doc, job = ingestion.create_pubmed_document(db, ctx.user.id, ctx.project.id, None, pmcid)
        if job is None:
            print(f"{pmcid}: already imported ({doc.status})")
            continue
        ingestion.process_job(job.id)
        db.expire_all()
        doc = db.get(Document, doc.id)
        job = db.get(IngestionJob, job.id)
        print(f"{pmcid}: {doc.status} full_text={doc.extra.get('full_text')} pages={doc.page_count} title={doc.title[:60]!r} "
              f"{'ERROR ' + str(doc.error) if doc.error else ''}")
    n = db.scalar(select(Document.id).where(Document.project_id == ctx.project.id).limit(1))
    print("done" if n else "no documents imported")


if __name__ == "__main__":
    main()
