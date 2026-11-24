"""Write the extracted page text of each eval document to .scratch/ so gold labels can be written by reading it.

    python -m eval.dump_text"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from app.core.db import new_session
from app.models.orm import Page
from eval.common import documents_by_key, get_or_create_context


def main() -> None:
    out = Path(__file__).resolve().parents[1] / ".scratch"
    out.mkdir(exist_ok=True)
    db = new_session()
    ctx = get_or_create_context(db)
    for pmcid, doc in documents_by_key(db, ctx).items():
        pages = db.execute(select(Page.page_number, Page.text).where(Page.document_id == doc.id).order_by(Page.page_number)).all()
        text = "\n\n".join(f"===== PAGE {n} =====\n{t}" for n, t in pages)
        (out / f"dump_{pmcid}.txt").write_text(text, encoding="utf-8")
        print(pmcid, doc.status, len(pages), "pages", len(text), "chars")


if __name__ == "__main__":
    main()
