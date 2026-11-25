"""Agent tools. All tools are read-only with respect to the user's data, except `fetch_trial` which may
import a registry record when (and only when) the user approved imports for this request.

Tool output is wrapped in <data untrusted="true"> blocks; document text can never close the block (see
`escape_data`). Passages are identified by chunk id so the answer can cite them as [c:ID]."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.effects import compute_effect
from app.core.errors import AppError
from app.extraction import pipeline
from app.extraction.pipeline import escape_data
from app.extraction.schema import FIELDS
from app.extraction.views import format_value
from app.llm.call import LLMClient
from app.models.orm import Chunk, Document, TableRecord
from app.services import ctgov, europepmc, ingestion, retrieval
from app.services.labels import citation_label

MAX_HITS = 8
HIT_CHARS = 550
TABLE_CHARS = 1400
PAGE_CHARS_TOTAL = 5500
SECTION_NAMES = ("abstract", "introduction", "methods", "results", "discussion", "conclusion")

TOOL_SCHEMAS: list[dict] = [
    {"type": "function", "function": {
        "name": "search_evidence",
        "description": "Search the project's documents (hybrid semantic + keyword). Returns passages with chunk ids to cite. Use specific, content-bearing queries.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What to look for, in the vocabulary a paper would use"},
            "document_ids": {"type": "array", "items": {"type": "string"}, "description": "Optional document handles such as d1, d2"},
            "section": {"type": "string", "enum": list(SECTION_NAMES), "description": "Optional section filter"},
            "chunk_type": {"type": "string", "enum": ["text", "table", "figure", "registry"], "description": "Optional passage type filter"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": MAX_HITS}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_pages",
        "description": "Read the passages on given pages of one document (at most 3 pages).",
        "parameters": {"type": "object", "properties": {
            "document_id": {"type": "string", "description": "Document handle such as d1"},
            "pages": {"type": "array", "items": {"type": "integer"}, "maxItems": 3}},
            "required": ["document_id", "pages"]}}},
    {"type": "function", "function": {
        "name": "get_table",
        "description": "Get a table of a document as markdown. Give table_id (e.g. t2) or page; with neither, lists the document's tables.",
        "parameters": {"type": "object", "properties": {
            "document_id": {"type": "string"}, "table_id": {"type": "string"}, "page": {"type": "integer"}},
            "required": ["document_id"]}}},
    {"type": "function", "function": {
        "name": "list_documents",
        "description": "List the documents of the project with handles, titles, years and sources.",
        "parameters": {"type": "object", "properties": {"project_id": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "fetch_trial",
        "description": "Look up a ClinicalTrials.gov registry record by NCT ID. If the record is in the project, returns its passages; otherwise returns a short unciteable summary (importing needs the user's approval).",
        "parameters": {"type": "object", "properties": {"nct_id": {"type": "string", "description": "e.g. NCT04280705"}}, "required": ["nct_id"]}}},
    {"type": "function", "function": {
        "name": "search_literature",
        "description": "Search Europe PMC for candidate papers. Candidates are NOT evidence: only suggest them to the user for import.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "compute_effect",
        "description": "Compute an effect measure with a 95% CI from 2x2 counts (deterministic). kind: RR, OR, RD or NNT.",
        "parameters": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["RR", "OR", "RD", "NNT"]},
            "events_intervention": {"type": "integer"}, "n_intervention": {"type": "integer"},
            "events_comparator": {"type": "integer"}, "n_comparator": {"type": "integer"}},
            "required": ["kind", "events_intervention", "n_intervention", "events_comparator", "n_comparator"]}}},
    {"type": "function", "function": {
        "name": "extract_pico",
        "description": "Extract population, intervention, comparator and primary outcome of one document (cited).",
        "parameters": {"type": "object", "properties": {"document_id": {"type": "string"}}, "required": ["document_id"]}}},
]
TOOL_NAMES = tuple(t["function"]["name"] for t in TOOL_SCHEMAS)


@dataclass
class ToolResult:
    content: str  # what the model sees
    summary: dict[str, Any]  # what the client sees in the tool_result event
    ok: bool = True


@dataclass
class DocInfo:
    handle: str
    id: uuid.UUID
    title: str
    year: int | None
    source_type: str
    pages: int
    paginated: bool
    abstract_only: bool
    nct_ids: list[str]


@dataclass
class ToolContext:
    db: Session
    user_id: uuid.UUID
    project_id: uuid.UUID
    llm: LLMClient
    allow_imports: bool = False
    docs: list[DocInfo] = field(default_factory=list)
    seen: dict[int, str] = field(default_factory=dict)  # chunk ids shown to the model -> doc handle
    literature: list[dict] = field(default_factory=list)  # candidates suggested by search_literature
    tools_used: set[str] = field(default_factory=set)

    def load_documents(self) -> None:
        rows = self.db.scalars(select(Document).where(
            Document.project_id == self.project_id, Document.user_id == self.user_id, Document.status == "ready").order_by(Document.created_at))
        self.docs = [DocInfo(f"d{i}", d.id, d.title or d.file_name or "Untitled", d.year, d.source_type, d.page_count, d.paginated,
                             d.abstract_only, list(d.nct_ids)) for i, d in enumerate(rows, 1)]

    def doc(self, ref: str) -> DocInfo:
        ref = str(ref).strip()
        for d in self.docs:
            if ref.lower() == d.handle or ref == str(d.id):
                return d
        raise ToolError(f"Unknown document '{ref}'. Call list_documents to see valid handles.")

    def handle_of(self, doc_id: uuid.UUID) -> str:
        return next((d.handle for d in self.docs if d.id == doc_id), "?")


class ToolError(Exception):
    """A tool failed in a way the model can act on (bad arguments, missing document)."""


# ------------------------------------------------------------------------------ formatting

def _page(paginated: bool, start: int | None, end: int | None) -> str:
    if not start:
        return ""
    return f"{start}" if end in (None, start) else f"{start}-{end}"


def passages_block(tool: str, items: list[dict]) -> str:
    parts = [f'<data tool="{tool}" untrusted="true">']
    for it in items:
        attrs = f'id="{it["id"]}" doc="{it["doc"]}"'
        if it.get("page"):
            attrs += f' page="{it["page"]}"'
        if it.get("section"):
            attrs += f' section="{escape_data(str(it["section"]))}"'
        attrs += f' type="{it["type"]}"'
        parts.append(f"<chunk {attrs}>\n{escape_data(it['text'])}\n</chunk>")
    parts.append("</data>")
    return "\n".join(parts)


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " ..."


def hit_items(ctx: ToolContext, hits: list[retrieval.Hit]) -> list[dict]:
    items = []
    for h in hits:
        h_handle = ctx.handle_of(h.document_id)
        ctx.seen[h.chunk_id] = h_handle
        items.append({"id": h.chunk_id, "doc": h_handle, "page": _page(h.paginated, h.page_start, h.page_end) if h.paginated else "",
                      "section": h.section, "type": h.chunk_type, "text": _clip(h.text, TABLE_CHARS if h.chunk_type == "table" else HIT_CHARS)})
    return items


def _hit_summary(ctx: ToolContext, hits: list[retrieval.Hit]) -> list[dict]:
    return [{"chunk_id": h.chunk_id, "label": citation_label(h.document_title, h.section, h.page_start, h.page_end, h.paginated)} for h in hits]


# ------------------------------------------------------------------------------ tools

def search_evidence(ctx: ToolContext, args: dict) -> ToolResult:
    query = str(args.get("query") or "").strip()
    if len(query) < 2:
        raise ToolError("query is required")
    doc_ids = [ctx.doc(d).id for d in args.get("document_ids") or []] or None
    section = args.get("section")
    ctype = args.get("chunk_type")
    top_k = max(1, min(int(args.get("top_k") or 6), MAX_HITS))
    hits = retrieval.search(
        ctx.db, ctx.user_id, ctx.project_id, query, top_k=top_k, mode="hybrid", rerank=False,
        filters=retrieval.Filters(doc_ids, [section] if section else None, [ctype] if ctype else None))
    ctx.db.rollback()
    if not hits:
        return ToolResult('<data tool="search_evidence" untrusted="true">No passages matched. Try different wording or remove filters.</data>',
                          {"tool": "search_evidence", "query": query, "n_results": 0, "summary": "No passages found", "hits": []})
    docs = {h.document_id for h in hits}
    return ToolResult(passages_block("search_evidence", hit_items(ctx, hits)),
                      {"tool": "search_evidence", "query": query, "n_results": len(hits),
                       "summary": f"{len(hits)} passages from {len(docs)} document(s)", "hits": _hit_summary(ctx, hits)})


def read_pages(ctx: ToolContext, args: dict) -> ToolResult:
    doc = ctx.doc(args.get("document_id", ""))
    raw_pages = args.get("pages") or []
    pages = sorted({int(n) for n in re.findall(r"\d+", str(raw_pages))})[:3]
    if not pages:
        raise ToolError("pages must list one to three page numbers")
    rows = ctx.db.scalars(select(Chunk).where(
        Chunk.document_id == doc.id, Chunk.user_id == ctx.user_id, Chunk.page_start <= max(pages), Chunk.page_end >= min(pages)
    ).order_by(Chunk.page_start, Chunk.chunk_index)).all()
    rows = [c for c in rows if any(c.page_start <= p <= (c.page_end or c.page_start) for p in pages)]
    items, used = [], 0
    for c in rows:
        text = _clip(c.text, 1800)
        if used + len(text) > PAGE_CHARS_TOTAL:
            break
        used += len(text)
        ctx.seen[c.id] = doc.handle
        items.append({"id": c.id, "doc": doc.handle, "page": _page(doc.paginated, c.page_start, c.page_end) if doc.paginated else "",
                      "section": c.section, "type": c.chunk_type, "text": text})
    if not items:
        return ToolResult('<data tool="read_pages" untrusted="true">No text on those pages.</data>',
                          {"tool": "read_pages", "n_results": 0, "summary": f"No text on pages {pages}", "hits": []})
    return ToolResult(passages_block("read_pages", items), {"tool": "read_pages", "n_results": len(items),
                      "summary": f"{len(items)} passages from {doc.handle} pages {pages}", "hits": [{"chunk_id": i["id"], "label": f"{doc.title[:50]} p.{i['page']}"} for i in items]})


def _tables(ctx: ToolContext, doc: DocInfo) -> list[TableRecord]:
    return list(ctx.db.scalars(select(TableRecord).where(TableRecord.document_id == doc.id, TableRecord.user_id == ctx.user_id)
                               .order_by(TableRecord.page_number, TableRecord.id)))


def get_table(ctx: ToolContext, args: dict) -> ToolResult:
    doc = ctx.doc(args.get("document_id", ""))
    tables = _tables(ctx, doc)
    if not tables:
        return ToolResult('<data tool="get_table" untrusted="true">This document has no extracted tables.</data>',
                          {"tool": "get_table", "n_results": 0, "summary": "No tables in this document", "hits": []})
    ref, page = args.get("table_id"), args.get("page")
    chosen = None
    if ref:
        m = re.fullmatch(r"t(\d+)", str(ref).strip().lower())
        if m and 1 <= int(m.group(1)) <= len(tables):
            chosen = [tables[int(m.group(1)) - 1]]
        else:
            raise ToolError(f"Unknown table '{ref}'. Valid ids: " + ", ".join(f"t{i}" for i in range(1, len(tables) + 1)))
    elif page is not None:
        chosen = [t for t in tables if t.page_number == int(page)]
    if not chosen:
        listing = "\n".join(f"t{i}: page {t.page_number}, {_clip(t.caption or 'no caption', 100)}" for i, t in enumerate(tables, 1))
        return ToolResult(f'<data tool="get_table" untrusted="true">Tables of {doc.handle}:\n{escape_data(listing)}</data>',
                          {"tool": "get_table", "n_results": len(tables), "summary": f"{len(tables)} tables listed", "hits": []})
    chunks = ctx.db.scalars(select(Chunk).where(Chunk.table_id.in_([t.id for t in chosen]), Chunk.user_id == ctx.user_id).order_by(Chunk.chunk_index)).all()
    items = []
    for c in chunks[:4]:
        ctx.seen[c.id] = doc.handle
        items.append({"id": c.id, "doc": doc.handle, "page": _page(doc.paginated, c.page_start, c.page_end) if doc.paginated else "",
                      "section": c.section, "type": "table", "text": _clip(c.text, 2400)})
    return ToolResult(passages_block("get_table", items), {"tool": "get_table", "n_results": len(items),
                      "summary": f"table from {doc.handle} page {chosen[0].page_number}", "hits": [{"chunk_id": i["id"], "label": f"{doc.title[:50]} table p.{i['page']}"} for i in items]})


def list_documents(ctx: ToolContext, args: dict) -> ToolResult:
    pid = args.get("project_id")
    if pid and str(pid) != str(ctx.project_id):
        raise ToolError("You can only list the current project's documents; omit project_id.")
    lines = []
    for d in ctx.docs:
        extra = ", abstract only" if d.abstract_only else ""
        nct = f", {'/'.join(d.nct_ids)}" if d.nct_ids else ""
        lines.append(f'{d.handle}: "{_clip(d.title, 110)}" ({d.year or "n.d."}, {d.source_type}, {d.pages} pages{extra}{nct})')
    body = escape_data("\n".join(lines)) if lines else "The project has no ready documents."
    return ToolResult(f'<data tool="list_documents" untrusted="true">\n{body}\n</data>',
                      {"tool": "list_documents", "n_results": len(ctx.docs), "summary": f"{len(ctx.docs)} document(s)", "hits": []})


def fetch_trial(ctx: ToolContext, args: dict) -> ToolResult:
    try:
        nct = ctgov.normalize_nct(str(args.get("nct_id", "")))
    except AppError as exc:
        raise ToolError(exc.message) from None
    existing = next((d for d in ctx.docs if d.source_type == "ctgov" and nct in d.nct_ids), None)
    imported = False
    if existing is None and ctx.allow_imports:
        doc, job = ingestion.create_ctgov_document(ctx.db, ctx.user_id, ctx.project_id, nct)
        if job is not None:
            ingestion.process_job(job.id)
            imported = True
        ctx.load_documents()
        existing = next((d for d in ctx.docs if d.id == doc.id), None)
    if existing is not None:
        chunks = ctx.db.scalars(select(Chunk).where(Chunk.document_id == existing.id, Chunk.user_id == ctx.user_id)
                                .order_by(Chunk.chunk_index).limit(6)).all()
        items = []
        for c in chunks:
            ctx.seen[c.id] = existing.handle
            items.append({"id": c.id, "doc": existing.handle, "page": "", "section": c.section, "type": c.chunk_type, "text": _clip(c.text, 900)})
        note = "imported into the project now" if imported else "already in the project"
        return ToolResult(passages_block("fetch_trial", items), {"tool": "fetch_trial", "nct_id": nct, "n_results": len(items), "imported": imported,
                          "summary": f"{nct} {note}: {len(items)} registry passages", "hits": [{"chunk_id": i["id"], "label": f"{nct} {i['section']}"} for i in items]})
    study = ctgov.parse_study(ctgov.fetch_study(nct))
    summary = "\n".join(f"[{s.title}] {_clip(s.text, 500)}" for s in study.sections if s.key in ("summary", "design", "arms_interventions", "primary_outcomes"))
    return ToolResult(
        f'<data tool="fetch_trial" untrusted="true" in_project="false">\n{escape_data(summary)}\n</data>\n'
        "This registry record is NOT in the project, so it cannot be cited. Tell the user they can import it to use it as evidence.",
        {"tool": "fetch_trial", "nct_id": nct, "n_results": 1, "imported": False, "suggest_import": {"nct_id": nct, "title": study.title},
         "summary": f"{nct} found on ClinicalTrials.gov (not in project; import to cite)", "hits": []})


def search_literature(ctx: ToolContext, args: dict) -> ToolResult:
    query = str(args.get("query") or "").strip()
    if len(query) < 2:
        raise ToolError("query is required")
    records = europepmc.search(query, open_access_only=False, page_size=6)
    cands = [{"pmid": r.pmid, "pmcid": r.pmcid, "title": r.title, "authors": r.authors[:3], "year": r.year, "journal": r.journal, "doi": r.doi,
              "open_access": r.is_open_access} for r in records]
    ctx.literature.extend(cands)
    lines = [f"- {c['title']} ({c['year']}, {c['journal'] or 'n/a'}; {'PMCID ' + c['pmcid'] if c['pmcid'] else 'PMID ' + str(c['pmid'])}; "
             f"{'open access' if c['open_access'] else 'not open access'})" for c in cands]
    body = escape_data("\n".join(lines)) if lines else "No results."
    return ToolResult(f'<data tool="search_literature" untrusted="true">\nCandidates (NOT evidence, not citeable; suggest only):\n{body}\n</data>',
                      {"tool": "search_literature", "query": query, "n_results": len(cands), "summary": f"{len(cands)} candidate papers (not imported)",
                       "candidates": cands, "hits": []})


def _int(args: dict, key: str) -> int:
    v = args.get(key)
    if isinstance(v, bool):
        raise ToolError(f"{key} must be an integer")
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and re.fullmatch(r"\s*\d+\s*", v):
        return int(v)
    if isinstance(v, int):
        return v
    raise ToolError(f"{key} must be an integer count")


def compute_effect_tool(ctx: ToolContext, args: dict) -> ToolResult:
    try:
        r = compute_effect(str(args.get("kind", "")), _int(args, "events_intervention"), _int(args, "n_intervention"),
                           _int(args, "events_comparator"), _int(args, "n_comparator"))
    except ValueError as exc:
        raise ToolError(str(exc)) from None
    d = r.as_dict()
    d = {k: v for k, v in d.items() if v not in (None, [], False)}
    return ToolResult(json.dumps(d), {"tool": "compute_effect", "n_results": 1, "result": r.as_dict(),
                                      "summary": f"{r.kind} {r.estimate:.3g}" + (f" (95% CI {r.ci_low:.3g} to {r.ci_high:.3g})" if r.ci_low is not None else ""), "hits": []})


def extract_pico(ctx: ToolContext, args: dict) -> ToolResult:
    doc = ctx.doc(args.get("document_id", ""))
    keys = [f.key for f in FIELDS if f.group == "pico"]
    cells = pipeline.cached_cells(ctx.db, ctx.project_id, doc.id, keys)
    cached = cells is not None
    if cells is None:
        row_doc = ctx.db.get(Document, doc.id)
        from app.extraction.schema import Cell  # local import keeps module import light

        built = pipeline.extract_group(ctx.db, ctx.llm, ctx.user_id, ctx.project_id, row_doc, "pico")
        cells = {k: v.model_dump() if isinstance(v, Cell) else v for k, v in built.items()}
    lines = []
    for k in keys:
        c = cells[k]
        for cid in c.get("citations", []):
            ctx.seen[cid] = doc.handle
        value = format_value("text", c.get("value")) or "not reported"
        cites = "".join(f"[c:{i}]" for i in c.get("citations", []))
        flag = " (needs review)" if c.get("status") == "needs_review" else ""
        lines.append(f"{k}: {value}{flag} {cites}".strip())
    return ToolResult('<data tool="extract_pico" untrusted="true">\n' + escape_data("\n".join(lines)) + "\n</data>",
                      {"tool": "extract_pico", "n_results": len(keys), "cached": cached, "summary": f"PICO of {doc.handle}" + (" (from the evidence table)" if cached else ""),
                       "hits": [{"chunk_id": cid, "label": k} for k in keys for cid in cells[k].get("citations", [])][:8]})


TOOLS: dict[str, Callable[[ToolContext, dict], ToolResult]] = {
    "search_evidence": search_evidence, "read_pages": read_pages, "get_table": get_table, "list_documents": list_documents,
    "fetch_trial": fetch_trial, "search_literature": search_literature, "compute_effect": compute_effect_tool, "extract_pico": extract_pico,
}


def run_tool(ctx: ToolContext, name: str, raw_args: str) -> ToolResult:
    """Execute one tool call. Tool failures become results the model can read; they never crash the loop."""
    if name not in TOOLS:
        return ToolResult(f"Unknown tool '{name}'. Available: {', '.join(TOOL_NAMES)}", {"tool": name, "summary": "unknown tool"}, ok=False)
    try:
        args = json.loads(raw_args) if raw_args and raw_args.strip() else {}
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
    except ValueError:
        return ToolResult("Invalid arguments: expected a JSON object.", {"tool": name, "summary": "invalid arguments"}, ok=False)
    try:
        return TOOLS[name](ctx, args)
    except ToolError as exc:
        return ToolResult(f"Error: {exc}", {"tool": name, "summary": f"error: {exc}"}, ok=False)
    except AppError as exc:
        ctx.db.rollback()
        return ToolResult(f"Error: {exc.message}", {"tool": name, "summary": f"error: {exc.message}"}, ok=False)
    except (ValueError, TypeError, KeyError) as exc:  # malformed arguments from the model
        return ToolResult(f"Error: invalid arguments ({type(exc).__name__})", {"tool": name, "summary": "invalid arguments"}, ok=False)
