"""Bibliographic metadata extraction from PDF text (regex + first-page heuristics)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

NCT_RE = re.compile(r"\bNCT\d{8}\b", re.IGNORECASE)
DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\"<>]+", re.IGNORECASE)
_YEAR_CTX = re.compile(
    r"(?:©|\(c\)|copyright|published(?: online)?|accepted|received|epub)[^\d]{0,40}?((?:19|20)\d{2})", re.IGNORECASE
)
_ANY_YEAR = re.compile(r"\b((?:19[89]\d|20[0-4]\d))\b")


@dataclass
class Metadata:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    journal: str | None = None
    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    nct_ids: list[str] = field(default_factory=list)


def extract_nct_ids(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for m in NCT_RE.finditer(text):
        seen.setdefault(m.group(0).upper(), None)
    return list(seen)


def extract_doi(text: str) -> str | None:
    for m in DOI_RE.finditer(text):
        doi = m.group(0).rstrip(".,;:)]}>\"'")
        # a doi that runs into following text ("...s12345-019-0001-2Received") is trimmed at a known suffix
        doi = re.sub(r"(?i)(received|accepted|published|keywords?|abstract|background)$", "", doi)
        if len(doi) > 9:
            return doi.lower()
    return None


def guess_year(first_page_text: str, pdf_creation_year: int | None = None) -> int | None:
    years = [int(y) for y in _YEAR_CTX.findall(first_page_text)]
    years = [y for y in years if 1950 <= y <= 2100]
    if years:
        return max(years) if len(set(years)) > 1 and max(years) - min(years) <= 1 else years[0]
    if pdf_creation_year and 1950 <= pdf_creation_year <= 2100:
        return pdf_creation_year
    any_years = [int(y) for y in _ANY_YEAR.findall(first_page_text)]
    return max(any_years) if any_years else None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def choose_title(font_title: str | None, pdf_meta_title: str | None, first_page_text: str) -> str | None:
    """Prefer the PDF's embedded title only when it demonstrably appears on page 1 (embedded titles
    are often file names or template leftovers); otherwise use the largest-font text."""
    if pdf_meta_title:
        t = pdf_meta_title.strip()
        if len(t.split()) >= 3 and not t.lower().endswith((".pdf", ".doc", ".docx")) and _norm(t) in _norm(first_page_text):
            return t
    if font_title and len(font_title.split()) >= 2:
        return font_title.strip()
    return None


_AUTHOR_TOKEN = re.compile(r"^[A-Z][A-Za-z'’.\-]+(?:\s+[A-Z][A-Za-z'’.\-]+){0,3}$")


def guess_authors(candidate_blocks: list[str]) -> list[str]:
    """Pick the first block that looks like an author list (comma/'and' separated personal names)."""
    for block in candidate_blocks:
        flat = re.sub(r"[*†‡§¶#]|\d+", "", block)
        flat = re.sub(r"\s+", " ", flat).strip()
        if not (8 < len(flat) < 600) or flat.endswith("."):
            continue
        names = [n.strip() for n in re.split(r",|\band\b|&", flat) if n.strip()]
        if len(names) >= 1 and all(_AUTHOR_TOKEN.match(n) and len(n.split()) >= 2 for n in names) and len(names) >= 2:
            return names
    return []


def extract_metadata_from_text(first_page_text: str, full_text: str) -> Metadata:
    return Metadata(
        doi=extract_doi(first_page_text) or extract_doi(full_text[:20000]),
        nct_ids=extract_nct_ids(full_text),
        year=guess_year(first_page_text),
    )
