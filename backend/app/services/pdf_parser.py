"""PDF parsing with PyMuPDF: per-page text with layout blocks, sections, tables, figures, thumbnails."""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from app.services.chunking import Para
from app.services.metadata import Metadata, choose_title, extract_metadata_from_text, guess_authors
from app.services.sections import SectionTracker, is_heading_label, normalize_heading

log = logging.getLogger(__name__)

CAPTION_FIG = re.compile(r"^\s*(?:figure|fig\.?)\s*\d+[a-z]?\b", re.IGNORECASE)
CAPTION_TAB = re.compile(r"^\s*table\s*\d+[a-z]?\b", re.IGNORECASE)
INLINE_LABEL = re.compile(r"^([A-Z][A-Za-z ,]{2,45}):\s")
THUMB_WIDTH = 200
MIN_IMAGE_PX = 120
MAX_FIGURE_BYTES = 350_000


@dataclass
class ParsedTable:
    page: int
    caption: str | None
    rows: list[list[str]]

    @property
    def markdown(self) -> str:
        if not self.rows:
            return ""
        w = len(self.rows[0])
        lines = ["| " + " | ".join(c.replace("|", "/") for c in self.rows[0]) + " |", "| " + " | ".join(["---"] * w) + " |"]
        lines += ["| " + " | ".join(c.replace("|", "/") for c in r) + " |" for r in self.rows[1:]]
        return "\n".join(lines)


@dataclass
class ParsedFigure:
    page: int
    caption: str
    image: bytes | None
    mime: str | None
    description: str | None = None


@dataclass
class ParsedPage:
    number: int
    text: str
    thumbnail: bytes | None


@dataclass
class ParsedPdf:
    pages: list[ParsedPage] = field(default_factory=list)
    paras: list[Para] = field(default_factory=list)
    tables: list[ParsedTable] = field(default_factory=list)
    figures: list[ParsedFigure] = field(default_factory=list)
    metadata: Metadata = field(default_factory=Metadata)

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)


@dataclass
class _Line:
    text: str
    first_span: str
    first_bold: bool
    size: float


@dataclass
class _Block:
    bbox: tuple[float, float, float, float]
    lines: list[_Line]

    @property
    def text(self) -> str:
        return _join_lines([ln.text for ln in self.lines])


def _join_lines(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if out.endswith("-") and ln[:1].islower():
            out = out[:-1] + ln  # de-hyphenate a line-end break
        else:
            out += (" " if out else "") + ln
    return re.sub(r"\s+", " ", out).strip()


def _blocks(page: pymupdf.Page) -> list[_Block]:
    out: list[_Block] = []
    for b in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT).get("blocks", []):
        if b.get("type") != 0:
            continue
        lines: list[_Line] = []
        for ln in b.get("lines", []):
            spans = [s for s in ln.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            first = spans[0]
            lines.append(
                _Line(
                    text="".join(s["text"] for s in ln["spans"]).replace("\x00", ""),
                    first_span=first["text"].replace("\x00", ""),
                    first_bold=bool(first["flags"] & 16) or "bold" in first.get("font", "").lower(),
                    size=max(s["size"] for s in spans),
                )
            )
        if lines:
            out.append(_Block(tuple(b["bbox"]), lines))
    return out


def _clean_meta(value: str | None) -> str | None:
    return value.replace("\x00", "").strip() if value else value


def _norm_hf(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", text.strip().lower()))


def _repeated_margin_texts(doc: pymupdf.Document, blocks_by_page: list[list[_Block]]) -> set[str]:
    """Running headers/footers/page numbers: text in the top/bottom margin repeated on many pages."""
    n = len(blocks_by_page)
    if n < 3:
        return set()
    counts: Counter[str] = Counter()
    for pno, blocks in enumerate(blocks_by_page):
        h = doc[pno].rect.height
        seen = set()
        for b in blocks:
            if b.bbox[3] < h * 0.07 or b.bbox[1] > h * 0.93:
                key = _norm_hf(b.text)
                if key and key not in seen:
                    seen.add(key)
                    counts[key] += 1
    return {k for k, c in counts.items() if c >= max(3, int(n * 0.4))}


def _inside(b: tuple[float, float, float, float], area: tuple[float, float, float, float]) -> bool:
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return area[0] - 2 <= cx <= area[2] + 2 and area[1] - 2 <= cy <= area[3] + 2


def _clean_cell(c: object) -> str:
    return re.sub(r"\s+", " ", str(c or "").replace("\x00", "")).strip()


def _extract_tables(page: pymupdf.Page, has_caption: bool) -> list[tuple[tuple[float, float, float, float], list[list[str]]]]:
    found: list[tuple[tuple[float, float, float, float], list[list[str]]]] = []
    # find_tables() is the slowest step (seconds per page); only run it where a table is plausible.
    try:
        if not has_caption and len(page.get_drawings()) < 30:
            return found
    except Exception:
        return found
    try:
        finder = page.find_tables()
    except Exception:  # find_tables can raise on malformed pages; treat as "no tables"
        log.warning("find_tables failed", extra={"page": page.number + 1})
        return found
    for t in finder.tables:
        rows = [[_clean_cell(c) for c in r] for r in t.extract()]
        rows = [r for r in rows if any(r)]
        if len(rows) < 2 or not rows[0] or len(rows[0]) < 2:
            continue
        cells = [c for r in rows for c in r]
        if sum(1 for c in cells if c) / max(1, len(cells)) < 0.4:
            continue
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        found.append((tuple(t.bbox), rows))
    return found


def _render_clip(page: pymupdf.Page, clip: pymupdf.Rect) -> tuple[bytes, str] | None:
    try:
        pix = page.get_pixmap(clip=clip, dpi=110)
        data = pix.tobytes("png")
        if len(data) <= MAX_FIGURE_BYTES:
            return data, "image/png"
        return pix.tobytes("jpeg", jpg_quality=70), "image/jpeg"
    except Exception:
        log.warning("figure render failed", extra={"page": page.number + 1})
        return None


def _figure_image(page: pymupdf.Page, caption_bbox: tuple[float, float, float, float]) -> tuple[bytes, str] | None:
    """Render the raster image(s) adjacent to a caption (within ~100pt)."""
    rects = []
    try:
        infos = page.get_image_info()
    except Exception:
        return None
    for info in infos:
        r = pymupdf.Rect(info["bbox"])
        if info.get("width", 0) < MIN_IMAGE_PX or info.get("height", 0) < MIN_IMAGE_PX or r.get_area() < 6000:
            continue
        gap = min(abs(r.y1 - caption_bbox[1]), abs(r.y0 - caption_bbox[3]))
        if gap <= 100:
            rects.append(r)
    if not rects:
        return None
    union = rects[0]
    for r in rects[1:]:
        union |= r
    return _render_clip(page, union & page.rect)


def _thumbnail(page: pymupdf.Page) -> bytes | None:
    try:
        zoom = THUMB_WIDTH / page.rect.width
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
        return pix.tobytes("png")
    except Exception:
        return None


def _font_title(first_page_blocks: list[_Block], page_height: float) -> str | None:
    cands = [(ln.size, ln.text.strip(), b) for b in first_page_blocks if b.bbox[1] < page_height * 0.6 for ln in b.lines if len(ln.text.strip()) > 3]
    if not cands:
        return None
    biggest = max(s for s, _, _ in cands)
    parts: list[str] = []
    for b in first_page_blocks:
        if b.bbox[1] >= page_height * 0.6:
            continue
        lines = [ln.text.strip() for ln in b.lines if ln.size >= biggest * 0.92 and len(ln.text.strip()) > 1]
        if lines:
            parts.append(_join_lines(lines))
    title = " ".join(parts).strip()
    return title if 2 <= len(title.split()) <= 60 else None


def parse_pdf(data: bytes, *, max_pages: int = 300, thumbnails: bool = True) -> ParsedPdf:
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        if doc.needs_pass:
            raise ValueError("PDF is password protected")
        if doc.page_count == 0:
            raise ValueError("PDF has no pages")
        if doc.page_count > max_pages:
            raise ValueError(f"PDF has {doc.page_count} pages (limit {max_pages})")
        return _parse(doc, thumbnails)
    finally:
        doc.close()


def _parse(doc: pymupdf.Document, thumbnails: bool) -> ParsedPdf:
    out = ParsedPdf()
    blocks_by_page = [_blocks(doc[i]) for i in range(doc.page_count)]
    margins = _repeated_margin_texts(doc, blocks_by_page)
    tracker = SectionTracker()

    for i in range(doc.page_count):
        page = doc[i]
        pno = i + 1
        h = page.rect.height
        blocks = blocks_by_page[i]
        tables = _extract_tables(page, any(CAPTION_TAB.match(b.text) for b in blocks))
        table_areas = [bbox for bbox, _ in tables]
        used_captions: set[int] = set()

        # tables: caption = nearest "Table N" block just above (or below) the table
        for bbox, rows in tables:
            caption = None
            best = 1e9
            for bi, b in enumerate(blocks):
                if bi in used_captions or not CAPTION_TAB.match(b.text):
                    continue
                gap = min(abs(b.bbox[3] - bbox[1]), abs(b.bbox[1] - bbox[3]))
                if gap < 90 and gap < best:
                    best, caption, cap_i = gap, b.text, bi
            if caption:
                used_captions.add(cap_i)
            out.tables.append(ParsedTable(pno, caption, rows))

        # figures: caption blocks
        for bi, b in enumerate(blocks):
            if bi in used_captions or not CAPTION_FIG.match(b.text):
                continue
            used_captions.add(bi)
            img = _figure_image(page, b.bbox)
            out.figures.append(ParsedFigure(pno, b.text, img[0] if img else None, img[1] if img else None))

        page_text_parts: list[str] = []
        for bi, b in enumerate(blocks):
            text = b.text
            if not text:
                continue
            page_text_parts.append(text)
            if bi in used_captions or any(_inside(b.bbox, a) for a in table_areas):
                continue
            if (b.bbox[3] < h * 0.07 or b.bbox[1] > h * 0.93) and _norm_hf(text) in margins:
                continue
            _emit_block(b, pno, tracker, out.paras)

        out.pages.append(ParsedPage(pno, "\n".join(page_text_parts), _thumbnail(page) if thumbnails else None))

    first_text = out.pages[0].text if out.pages else ""
    md = extract_metadata_from_text(first_text, out.full_text)
    page1 = blocks_by_page[0]
    font_title = _font_title(page1, doc[0].rect.height)
    pdf_meta = doc.metadata or {}
    md.title = choose_title(_clean_meta(font_title), _clean_meta(pdf_meta.get("title")), first_text)
    if md.title:
        after = [b.text for b in page1 if b.text.strip() and b.text.strip() not in md.title][:6]
        # skip blocks that are part of the title itself
        after = [t for t in after if t not in md.title]
        md.authors = guess_authors(after)
    if md.year is None:
        m = re.match(r"D:(\d{4})", pdf_meta.get("creationDate") or "")
        md.year = int(m.group(1)) if m else None
    out.metadata = md
    return out


def _emit_block(b: _Block, pno: int, tracker: SectionTracker, paras: list[Para]) -> None:
    """Split a block into heading lines (which change the section) and body text."""
    body: list[str] = []

    def flush() -> None:
        text = _join_lines(body)
        if text:
            paras.append(Para(pno, tracker.section, text))
        body.clear()

    for ln in b.lines:
        raw = ln.text.strip()
        # inline structured-abstract label ("Methods: ...") keeps its text but advances the tracker
        m = INLINE_LABEL.match(raw)
        if m and tracker.in_abstract and is_heading_label(m.group(1)):
            tracker.heading(m.group(1), pno)
        # standalone heading line
        if raw and is_heading_label(raw) and len(raw.split()) <= 8:
            new = tracker.heading(raw, pno)
            if new is not None:
                flush()
                continue
        # bold lead-in ("Methods. Patients were ..." / "Results: ...")
        if ln.first_bold and len(ln.first_span.strip()) < 40:
            lead = ln.first_span.strip()
            if is_heading_label(lead) and normalize_heading(lead) != normalize_heading(raw):
                new = tracker.heading(lead, pno)
                if new is not None:
                    flush()
                    rest = raw[len(lead):].lstrip(" :.—-") if raw.startswith(lead) else raw
                    if rest:
                        body.append(rest)
                    continue
        body.append(raw)
    flush()
