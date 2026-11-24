"""Europe PMC (PubMed + PMC): search, record lookup, open-access full text.

Full text strategy (best first): an open-access PDF from the publisher links Europe PMC lists
(real page numbers) -> Europe PMC's JATS full-text XML (virtual pages = top-level sections) ->
the abstract only (clearly marked)."""

from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from app.core.errors import AppError, NotFoundError, UpstreamError
from app.services.chunking import Para
from app.services.http import get_http
from app.services.metadata import Metadata, extract_nct_ids
from app.services.pdf_parser import ParsedFigure, ParsedPage, ParsedPdf, ParsedTable
from app.services.sections import canonical_section

log = logging.getLogger(__name__)

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
PMID_RE = re.compile(r"^\d{1,9}$")
PMCID_RE = re.compile(r"^PMC\d{1,9}$", re.IGNORECASE)


@dataclass
class EpmcRecord:
    pmid: str | None
    pmcid: str | None
    title: str
    authors: list[str]
    year: int | None
    journal: str | None
    doi: str | None
    abstract: str
    is_open_access: bool
    license: str | None
    pdf_urls: list[str] = field(default_factory=list)

    @property
    def source_url(self) -> str:
        if self.pmcid:
            return f"https://europepmc.org/article/PMC/{self.pmcid}"
        return f"https://europepmc.org/article/MED/{self.pmid}"


def strip_markup(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _authors(author_string: str | None) -> list[str]:
    return [a.strip() for a in (author_string or "").rstrip(".").split(",") if a.strip()]


def _record(r: dict) -> EpmcRecord:
    urls = [
        u["url"]
        for u in (r.get("fullTextUrlList") or {}).get("fullTextUrl", [])
        if u.get("documentStyle") == "pdf" and u.get("availabilityCode") == "OA" and u.get("site") != "Europe_PMC"
    ]
    year = r.get("pubYear")
    return EpmcRecord(
        pmid=r.get("pmid"),
        pmcid=r.get("pmcid"),
        title=strip_markup(r.get("title")).rstrip("."),
        authors=_authors(r.get("authorString")),
        year=int(year) if year and str(year).isdigit() else None,
        journal=(r.get("journalInfo") or {}).get("journal", {}).get("title") or r.get("journalTitle"),
        doi=(r.get("doi") or "").lower() or None,
        abstract=strip_markup(r.get("abstractText")),
        is_open_access=r.get("isOpenAccess") == "Y",
        license=r.get("license"),
        pdf_urls=urls,
    )


def search(query: str, *, open_access_only: bool = False, page_size: int = 10) -> list[EpmcRecord]:
    q = query.strip()
    if not q:
        raise AppError("Query is empty", code="invalid_query")
    if open_access_only:
        q += " AND OPEN_ACCESS:y"
    data = get_http().get_json(
        f"{BASE}/search",
        {"query": q, "format": "json", "pageSize": min(page_size, 25), "resultType": "core"},
    )
    return [_record(r) for r in (data.get("resultList") or {}).get("result", [])]


def normalize_identifier(pmid: str | None, pmcid: str | None) -> tuple[str, str]:
    """Returns (kind, value) with kind in {'pmid','pmcid'}."""
    if pmcid:
        v = pmcid.strip().upper()
        if not PMCID_RE.match(v):
            raise AppError("PMCID must look like PMC1234567", code="invalid_pmcid")
        return "pmcid", v
    if pmid:
        v = pmid.strip()
        if not PMID_RE.match(v):
            raise AppError("PMID must be numeric", code="invalid_pmid")
        return "pmid", v
    raise AppError("Provide pmid or pmcid", code="missing_identifier")


def fetch_record(pmid: str | None = None, pmcid: str | None = None) -> EpmcRecord:
    kind, value = normalize_identifier(pmid, pmcid)
    query = f"PMCID:{value}" if kind == "pmcid" else f"EXT_ID:{value} AND SRC:MED"
    data = get_http().get_json(f"{BASE}/search", {"query": query, "format": "json", "resultType": "core"})
    results = (data.get("resultList") or {}).get("result", [])
    if not results:
        raise NotFoundError(f"{value} was not found in Europe PMC")
    return _record(results[0])


# ---------------------------------------------------------------------------- full text

def fetch_open_access_pdf(record: EpmcRecord, max_bytes: int) -> tuple[bytes, str] | None:
    """Try the publisher OA PDF links Europe PMC lists. Only accepts responses that are real PDFs."""
    if not record.is_open_access:
        return None
    for url in record.pdf_urls:
        try:
            data = get_http().get_bytes(url, max_bytes)
        except (UpstreamError, NotFoundError):
            continue
        if data[:5] == b"%PDF-":
            return data, url
    return None


def fetch_fulltext_xml(pmcid: str) -> str | None:
    try:
        return get_http().get_text(f"{BASE}/{pmcid}/fullTextXML")
    except (UpstreamError, NotFoundError):
        return None


def _text(el: ET.Element | None) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def jats_to_parsed(xml_text: str, abstract_fallback: str = "") -> ParsedPdf:
    """JATS -> the same structure the PDF parser produces. Each top-level section becomes one
    virtual page (so citations point at a section, not a printed page)."""
    root = ET.fromstring(xml_text)
    out = ParsedPdf()
    page_texts: list[str] = []

    def new_page(label: str) -> int:
        page_texts.append("")
        return len(page_texts)

    def add(page: int, section: str, text: str) -> None:
        if text.strip():
            out.paras.append(Para(page, section, text.strip()))
            page_texts[page - 1] += text.strip() + "\n"

    abstract = root.find(".//front//abstract")
    pg = new_page("Abstract")
    add(pg, "abstract", _text(abstract) or abstract_fallback)

    body = root.find(".//body")
    if body is not None:
        for top in list(body):
            tag = _local(top.tag)
            if tag == "sec":
                title = _text(top.find("title"))
                section = canonical_section(title) or "body"
                pg = new_page(title or "Body")
                _walk_sec(top, section, pg, add, out)
            elif tag == "p":
                pg = new_page("Body") if not page_texts else len(page_texts)
                add(pg, "body", _text(top))
    back = root.find(".//back")
    if back is not None:
        for sec in back.iter():
            if _local(sec.tag) in {"ack", "fn-group"} or (_local(sec.tag) == "sec" and canonical_section(_text(sec.find("title"))) == "back_matter"):
                txt = _text(sec)
                if txt:
                    add(new_page("Back matter"), "back_matter", txt)

    for i, t in enumerate(page_texts, 1):
        out.pages.append(ParsedPage(i, t.strip(), None))
    out.metadata = Metadata(nct_ids=extract_nct_ids(out.full_text))
    return out


def _walk_sec(sec: ET.Element, section: str, page: int, add, out: ParsedPdf) -> None:
    for child in sec:
        tag = _local(child.tag)
        if tag == "p":
            add(page, section, _text(child))
        elif tag == "sec":
            sub = canonical_section(_text(child.find("title")))
            _walk_sec(child, sub or section, page, add, out)
        elif tag == "table-wrap":
            caption = " ".join(x for x in [_text(child.find("label")), _text(child.find("caption"))] if x) or None
            rows = []
            for tr in child.iter():
                if _local(tr.tag) == "tr":
                    rows.append([_text(c) for c in tr if _local(c.tag) in {"th", "td"}])
            rows = [r for r in rows if any(r)]
            if len(rows) >= 2:
                width = max(len(r) for r in rows)
                out.tables.append(ParsedTable(page, caption, [r + [""] * (width - len(r)) for r in rows]))
        elif tag == "fig":
            cap = " ".join(x for x in [_text(child.find("label")), _text(child.find("caption"))] if x)
            if cap:
                out.figures.append(ParsedFigure(page, cap, None, None))


def abstract_to_parsed(record: EpmcRecord) -> ParsedPdf:
    out = ParsedPdf()
    out.pages.append(ParsedPage(1, record.abstract, None))
    out.paras.append(Para(1, "abstract", record.abstract))
    out.metadata = Metadata(nct_ids=extract_nct_ids(record.abstract))
    return out
