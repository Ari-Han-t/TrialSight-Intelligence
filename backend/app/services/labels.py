"""Human-readable citation labels."""

from __future__ import annotations

from app.services.sections import SECTION_TITLES


def citation_label(title: str | None, section: str | None, page_start: int | None, page_end: int | None, paginated: bool) -> str:
    short = (title or "Untitled")[:70].rstrip()
    if title and len(title) > 70:
        short += "..."
    sec = SECTION_TITLES.get(section or "", (section or "").replace("_", " ").title()) or None
    page = None
    if paginated and page_start:
        page = f"p.{page_start}" if page_end in (None, page_start) else f"p.{page_start}-{page_end}"
    return " - ".join(x for x in (short, sec, page) if x)
