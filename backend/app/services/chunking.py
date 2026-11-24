"""Section-aware chunking with overlap and a contextual header.

Input is a sequence of paragraphs already labelled with page and section. Chunks never cross a
section boundary. The header ("<title> — <Section> — p.N") is stored separately and prepended
only when embedding ("contextual retrieval"); the stored text stays clean for display/BM25."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.sections import SECTION_TITLES

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"'])")


@dataclass(frozen=True)
class Para:
    page: int
    section: str
    text: str


@dataclass
class ChunkDraft:
    text: str
    section: str | None
    page_start: int | None
    page_end: int | None
    chunk_type: str = "text"
    header: str = ""
    table_index: int | None = None  # index into the document's parsed tables
    figure_index: int | None = None


def word_count(text: str) -> int:
    return len(text.split())


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENT_SPLIT.split(text) if p.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def _split_long(sentence: str, limit: int) -> list[str]:
    words = sentence.split()
    return [" ".join(words[i : i + limit]) for i in range(0, len(words), limit)]


def make_header(title: str | None, section: str | None, page_start: int | None, page_end: int | None, paginated: bool = True) -> str:
    parts = []
    if title:
        parts.append(title.strip())
    if section:
        parts.append(SECTION_TITLES.get(section, section.replace("_", " ").title()))
    if paginated and page_start:
        parts.append(f"p.{page_start}" if page_end in (None, page_start) else f"p.{page_start}-{page_end}")
    return " — ".join(parts)


def chunk_paragraphs(
    paras: list[Para],
    *,
    title: str | None,
    target_words: int = 300,
    overlap_words: int = 50,
    paginated: bool = True,
    skip_sections: frozenset[str] = frozenset({"references"}),
) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []

    # group consecutive paragraphs by section
    groups: list[tuple[str, list[Para]]] = []
    for p in paras:
        if p.section in skip_sections or not p.text.strip():
            continue
        if groups and groups[-1][0] == p.section:
            groups[-1][1].append(p)
        else:
            groups.append((p.section, [p]))

    for section, group in groups:
        # sentence stream with page numbers; a paragraph break is carried on the first sentence
        sents: list[tuple[str, int, bool]] = []
        for p in group:
            pieces: list[str] = []
            for s in split_sentences(p.text):
                pieces.extend(_split_long(s, target_words) if word_count(s) > target_words else [s])
            for i, s in enumerate(pieces):
                sents.append((s, p.page, i == 0))

        cur: list[tuple[str, int, bool]] = []
        cur_words = 0
        fresh = 0  # sentences added since the last emit

        def emit(items: list[tuple[str, int, bool]]) -> None:
            text = ""
            for s, _, para_start in items:
                text += (("\n" if para_start else " ") if text else "") + s
            ps, pe = items[0][1], items[-1][1]
            chunks.append(ChunkDraft(text=text, section=section, page_start=ps, page_end=pe,
                                     header=make_header(title, section, ps, pe, paginated)))

        for s in sents:
            w = word_count(s[0])
            if cur and cur_words + w > target_words:
                emit(cur)
                # carry trailing sentences as overlap
                carry: list[tuple[str, int, bool]] = []
                cw = 0
                for item in reversed(cur):
                    iw = word_count(item[0])
                    if cw + iw > overlap_words:
                        break
                    carry.insert(0, item)
                    cw += iw
                cur, cur_words, fresh = carry, cw, 0
            cur.append(s)
            cur_words += w
            fresh += 1
        if fresh:  # the tail holds sentences not yet emitted (not just carried overlap)
            emit(cur)
    return chunks


def table_chunks(
    rows: list[list[str]],
    caption: str | None,
    page: int,
    *,
    title: str | None,
    table_index: int,
    max_words: int = 350,
    paginated: bool = True,
) -> list[ChunkDraft]:
    """One chunk per table; long tables are split by rows with the header row repeated."""
    if not rows:
        return []
    header_row, body = rows[0], rows[1:]
    head_md = _md_row(header_row) + "\n" + _md_row(["---"] * len(header_row))
    prefix = (caption.strip() + "\n") if caption else ""
    out: list[ChunkDraft] = []
    cur: list[str] = []
    base = word_count(prefix) + word_count(head_md)
    words = base
    for r in body or [[]]:
        line = _md_row(r) if r else ""
        w = word_count(line)
        if cur and words + w > max_words:
            out.append(_table_draft(prefix, head_md, cur, page, title, table_index, paginated))
            cur, words = [], base
        if line:
            cur.append(line)
            words += w
    out.append(_table_draft(prefix, head_md, cur, page, title, table_index, paginated))
    return out


def _md_row(cells: list[str]) -> str:
    return "| " + " | ".join(c.replace("|", "/") for c in cells) + " |"


def _table_draft(prefix: str, head_md: str, lines: list[str], page: int, title: str | None, idx: int, paginated: bool) -> ChunkDraft:
    text = prefix + head_md + ("\n" + "\n".join(lines) if lines else "")
    header = make_header(title, "Table", page, page, paginated)
    return ChunkDraft(text=text, section=None, page_start=page, page_end=page, chunk_type="table", header=header, table_index=idx)
