"""Shared helpers for the evaluation scripts: the dedicated eval user/project and paper list."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.orm import Document, Project, User

EVAL_DIR = Path(__file__).parent
GOLD_PATH = EVAL_DIR / "gold.jsonl"
PARAPHRASE_PATH = EVAL_DIR / "gold_paraphrase.jsonl"
EXTRACTION_GOLD_PATH = EVAL_DIR / "extraction_gold.json"
RESULTS_PATH = EVAL_DIR / "results.md"
SECTION_ORDER = ("performance", "retrieval", "faithfulness", "extraction", "retrieval_2026_11_25", "faithfulness_2026_11_25")  # the last two keep the earlier numbers
EVAL_EMAIL = "eval@trialsight.invalid"
EVAL_PROJECT = "eval-corpus"

# Open-access RCTs (CC BY) imported through the app's own Europe PMC import code.
# `key` is what gold.jsonl refers to.
PAPERS: list[dict[str, str]] = []  # filled by papers.py (kept separate so the list is easy to edit)


@dataclass
class EvalContext:
    user: User
    project: Project


def get_or_create_context(db: Session) -> EvalContext:
    user = db.scalar(select(User).where(User.email == EVAL_EMAIL))
    if user is None:
        # random password: the eval user is never logged into
        user = User(email=EVAL_EMAIL, password_hash=hash_password(uuid.uuid4().hex))
        db.add(user)
        db.commit()
    project = db.scalar(select(Project).where(Project.user_id == user.id, Project.name == EVAL_PROJECT))
    if project is None:
        project = Project(user_id=user.id, name=EVAL_PROJECT, description="Evaluation corpus (open-access RCTs)")
        db.add(project)
        db.commit()
    return EvalContext(user, project)


def documents_by_key(db: Session, ctx: EvalContext) -> dict[str, Document]:
    """Map the PMCID of each eval paper to its stored document."""
    docs = db.scalars(select(Document).where(Document.project_id == ctx.project.id, Document.user_id == ctx.user.id))
    return {d.pmcid: d for d in docs if d.pmcid}


def write_section(name: str, body: str) -> None:
    """Replace one section of eval/results.md (each eval script owns its section; the others are kept)."""
    import re

    pattern = re.compile(r"<!-- section:(\w+) -->\n(.*?)\n<!-- /section:\1 -->", re.S)
    current = RESULTS_PATH.read_text(encoding="utf-8").replace("\r\n", "\n") if RESULTS_PATH.exists() else ""
    sections = {m.group(1): m.group(2) for m in pattern.finditer(current)}
    sections[name] = body.strip()
    parts = ["# Evaluation", ""]
    for key in SECTION_ORDER:
        if key in sections:
            parts += [f"<!-- section:{key} -->", sections[key], f"<!-- /section:{key} -->", ""]
    notes = EVAL_DIR / "notes.md"  # hand-written caveats, appended after the generated sections
    if notes.exists():
        parts += [notes.read_text(encoding="utf-8").strip(), ""]
    RESULTS_PATH.write_text("\n".join(parts), encoding="utf-8")
