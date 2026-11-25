"""Render one PDF page as a PNG for the viewer, optionally highlighting a quoted passage.

Highlighting is best effort: PyMuPDF searches for the quote's leading words (then shorter runs) in the page text
layer. The number of highlighted rectangles is returned so the UI can say honestly whether the quote was located."""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

MIN_WIDTH, MAX_WIDTH = 300, 1600
_WORDS = re.compile(r"\S+")


@dataclass(frozen=True)
class RenderedPage:
    png: bytes
    highlights: int


class PageOutOfRange(ValueError):
    pass


def _needles(quote: str) -> list[str]:
    """Candidate search strings, longest first: the quote's first 12, 8, 5 and 3 words with punctuation edges trimmed."""
    words = _WORDS.findall(quote.replace("...", " "))
    out: list[str] = []
    for n in (12, 8, 5, 3):
        if len(words) >= n:
            s = " ".join(words[:n]).strip(" .,;:()[]")
            if len(s) >= 12 and s not in out:
                out.append(s)
    return out


def render_page(pdf: bytes, page_number: int, width: int = 900, highlight: str | None = None) -> RenderedPage:
    width = max(MIN_WIDTH, min(MAX_WIDTH, width))
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        if not 1 <= page_number <= doc.page_count:
            raise PageOutOfRange(f"page {page_number} is outside 1-{doc.page_count}")
        page = doc[page_number - 1]
        count = 0
        if highlight:
            for needle in _needles(highlight):
                rects = page.search_for(needle)
                if rects:
                    for r in rects[:6]:
                        page.add_highlight_annot(r)
                    count = min(len(rects), 6)
                    break
        zoom = width / page.rect.width
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), annots=True)
        return RenderedPage(pix.tobytes("png"), count)
