"""Citation markers: `[c:<chunk_id>]` in model output.

The model cites by chunk id; this module parses and validates markers (only chunks that were actually
returned to the model in the current run are allowed), splits an answer into claim sentences for the
verifier, and resolves ids to {document, page, section, quote} for the API."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.orm import Chunk, Document
from app.services.labels import citation_label

# gpt-oss models sometimes write the marker with full-width brackets (U+3010 / U+3011); accept both and normalise to [c:id]
MARKER_RE = re.compile(r"[\[【]\s*c:\s*(\d+(?:\s*,\s*(?:c:\s*)?\d+)*)\s*[\]】]")
_TRAILING_MARKER_RE = re.compile(r"([.!?])\s*((?:[\[【]c:[^\]】]*[\]】]\s*)+)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[(\"'*_])")
REFUSAL_PHRASE = "Not found in the project's sources"


def marker_ids(text: str) -> list[int]:
    """Chunk ids cited in `text`, in order of first appearance."""
    seen: dict[int, None] = {}
    for m in MARKER_RE.finditer(text):
        for n in re.findall(r"\d+", m.group(1)):
            seen.setdefault(int(n), None)
    return list(seen)


def sanitize_markers(text: str, allowed: set[int]) -> tuple[str, list[int]]:
    """Drop cited ids that are not in `allowed` (never retrieved in this run) and normalise the
    marker syntax to one `[c:id]` per id. Returns (clean text, invalid ids)."""
    invalid: list[int] = []

    def fix(m: re.Match[str]) -> str:
        ids = [int(n) for n in re.findall(r"\d+", m.group(1))]
        keep = [i for i in dict.fromkeys(ids) if i in allowed]
        invalid.extend(i for i in ids if i not in allowed and i not in invalid)
        return "".join(f"[c:{i}]" for i in keep)

    return MARKER_RE.sub(fix, text), invalid


def strip_markers(text: str) -> str:
    return re.sub(r"\s{2,}", " ", MARKER_RE.sub("", text)).strip()


def is_refusal(text: str) -> bool:
    return REFUSAL_PHRASE.lower() in text.lower()[:160]


@dataclass
class Claim:
    text: str  # sentence without markers
    chunk_ids: list[int] = field(default_factory=list)


def _clean_claim(s: str) -> str:
    s = strip_markers(s)
    s = re.sub(r"^[\s>*#\-\d.)]+", "", s)  # list bullets / headings / numbering
    return s.replace("**", "").replace("__", "").strip()


def split_claims(markdown: str) -> tuple[list[Claim], int]:
    """(cited claim sentences, number of uncited factual-looking sentences).

    A sentence counts as uncited-factual when it has at least 6 words and is not a refusal, a heading
    or a lead-in ending with ':'."""
    cited: list[Claim] = []
    uncited = 0
    text = _TRAILING_MARKER_RE.sub(lambda m: f" {m.group(2).strip()}{m.group(1)} ", markdown)
    for line in re.split(r"\n+", text):
        line = line.strip()
        if not line or line.startswith("|") or re.fullmatch(r"[-=*_ ]+", line):
            continue
        for sent in _SENTENCE_SPLIT.split(line):
            ids = marker_ids(sent)
            clean = _clean_claim(sent)
            if len(clean.split()) < 3:
                continue
            if ids:
                cited.append(Claim(clean, ids))
            elif len(clean.split()) >= 6 and not clean.endswith(":") and not is_refusal(clean) and not line.startswith("#"):
                uncited += 1
    return cited, uncited


_WORD = re.compile(r"[a-z0-9]+")


def best_quote(chunk_text: str, claim: str | None, max_chars: int = 300) -> str:
    """The sentence of the chunk that overlaps the claim most (first sentence when no claim)."""
    flat = re.sub(r"\s+", " ", chunk_text).strip()
    sents = _SENTENCE_SPLIT.split(flat) or [flat]
    if claim:
        q = set(_WORD.findall(claim.lower()))
        scored = [(len(q & set(_WORD.findall(s.lower()))) / (1 + len(s) / 400), i) for i, s in enumerate(sents)]
        quote = sents[max(scored)[1]]
    else:
        quote = sents[0]
    return quote if len(quote) <= max_chars else quote[: max_chars - 3].rstrip() + "..."


def resolve_citations(
    db: Session, user_id: uuid.UUID, chunk_ids: list[int], claims: list[Claim] | None = None, display_start: int = 1,
    keep_text: bool = False,
) -> list[dict]:
    """Chunk ids -> citation objects (ordered as given). `quote` is the sentence best supporting the first claim citing the chunk."""
    if not chunk_ids:
        return []
    rows = db.execute(
        select(Chunk, Document.title, Document.source_type, Document.paginated)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_(chunk_ids), Chunk.user_id == user_id)
    ).all()
    by_id = {c.id: (c, title, st, pag) for c, title, st, pag in rows}
    claim_for: dict[int, str] = {}
    for cl in claims or []:
        for i in cl.chunk_ids:
            claim_for.setdefault(i, cl.text)
    out = []
    for n, cid in enumerate(chunk_ids, start=display_start):
        if cid not in by_id:
            continue
        c, title, st, pag = by_id[cid]
        out.append({
            "n": n,
            "marker": f"c:{cid}",
            "chunk_id": cid,
            "document_id": str(c.document_id),
            "document_title": title,
            "source_type": st,
            "page_start": c.page_start,
            "page_end": c.page_end,
            "paginated": pag,
            "section": c.section,
            "chunk_type": c.chunk_type,
            "label": citation_label(title, c.section, c.page_start, c.page_end, pag),
            "quote": best_quote(c.text, claim_for.get(cid)),
            **({"_text": c.text} if keep_text else {}),
        })
    return out
