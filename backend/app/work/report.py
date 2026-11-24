"""Evidence summary report built deterministically from the stored artefacts (evidence table, risk of
bias, effect sizes, documents). No model call happens here: every sentence is assembled from a stored,
cited cell, so the report cannot contain statements that are not in the table.

Blocks are the single source of truth; Markdown, DOCX and PDF are rendered from them."""

from __future__ import annotations

import html
import io
import re
import uuid
from datetime import date

import pymupdf
from docx import Document as DocxDocument
from docx.shared import Pt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.extraction.export import JUDGEMENT_LABEL, study_label
from app.extraction.forest import build_forest
from app.extraction.schema import DISCLAIMER
from app.extraction.views import evidence_view, format_value, rob_view
from app.models.orm import Document, Project

Block = dict
FINDING_FIELDS = (
    ("study_design", "Design"), ("setting", "Setting"), ("n_randomised", "Randomised"), ("population", "Population"),
    ("intervention", "Intervention"), ("comparator", "Comparator"), ("primary_outcome", "Primary outcome"),
    ("primary_result", "Primary result"), ("secondary_results", "Secondary results"), ("adverse_events", "Adverse events"),
    ("follow_up", "Follow-up"), ("funding", "Funding and conflicts"),
)


def _marks(ids: list[int]) -> str:
    return "".join(f"[c:{i}]" for i in ids[:3])


def _reference(d: dict, doc: Document | None) -> str:
    authors = d.get("authors") or []
    names = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
    parts = [names or None, f"({d['year']})" if d.get("year") else None, (d.get("document_title") or "Untitled").rstrip(".") + ".",
             (doc.journal + ".") if doc and doc.journal else None]
    ids = [f"doi:{d['doi']}" if d.get("doi") else None, f"PMID {d['pmid']}" if d.get("pmid") else None,
           f"PMC ID {d['pmcid']}" if d.get("pmcid") else None, ", ".join(d.get("nct_ids") or []) or None]
    ident = "; ".join(x for x in ids if x)
    return " ".join(p for p in parts if p) + (f" {ident}." if ident else "")


def build_blocks(db: Session, user_id: uuid.UUID, project: Project, title: str | None, question: str | None,
                 document_ids: list[uuid.UUID] | None = None) -> tuple[list[Block], dict]:
    ev = evidence_view(db, user_id, project.id)
    rob = rob_view(db, user_id, project.id)
    if document_ids:
        want = {str(x) for x in document_ids}
        ev["rows"] = [r for r in ev["rows"] if r["document_id"] in want]
        rob["assessments"] = [a for a in rob["assessments"] if a["document_id"] in want]
    if not ev["rows"]:
        raise AppError("Build the evidence table before writing a report", code="no_evidence_table", status_code=409)
    docs = {str(d.id): d for d in db.scalars(select(Document).where(Document.id.in_([uuid.UUID(r["document_id"]) for r in ev["rows"]])))}
    cites: dict[int, dict] = {}
    for r in ev["rows"]:
        for cell in r["cells"].values():
            for c in cell["citations"]:
                cites[c["chunk_id"]] = c
    for a in rob["assessments"]:
        for dom in a["domains"].values():
            for e in dom["evidence"]:
                if e.get("citation"):
                    cites[e["chunk_id"]] = e["citation"]

    blocks: list[Block] = [{"type": "heading", "level": 1, "text": title or f"Evidence summary: {project.name}"}]
    blocks.append({"type": "paragraph", "text": f"Generated {date.today().isoformat()} from {len(ev['rows'])} document(s) in the project \"{project.name}\"."})
    blocks.append({"type": "paragraph", "text": DISCLAIMER})
    blocks.append({"type": "heading", "level": 2, "text": "Question"})
    blocks.append({"type": "paragraph", "text": (question or project.description or "No review question was specified.").strip()})

    blocks.append({"type": "heading", "level": 2, "text": "Sources"})
    rows = []
    for r in ev["rows"]:
        c = r["cells"]
        rows.append([study_label(r), format_value("text", c.get("study_design", {}).get("value")) or "not reported",
                     format_value("int", c.get("n_randomised", {}).get("value")) or "not reported", r["source_type"],
                     "; ".join(x for x in [", ".join(r["nct_ids"]), f"PMID {r['pmid']}" if r["pmid"] else "", f"doi:{r['doi']}" if r["doi"] else ""] if x)])
    blocks.append({"type": "table", "header": ["Study", "Design", "N randomised", "Source", "Identifiers"], "rows": rows})

    blocks.append({"type": "heading", "level": 2, "text": "Findings"})
    review_cells = 0
    for r in ev["rows"]:
        blocks.append({"type": "heading", "level": 3, "text": study_label(r)})
        items = []
        for key, label in FINDING_FIELDS:
            cell = r["cells"].get(key)
            if not cell or cell["status"] == "not_reported" or cell.get("value") in (None, ""):
                continue
            flag = " (needs review)" if cell["status"] == "needs_review" else ""
            review_cells += cell["status"] == "needs_review"
            items.append(f"{label}: {cell['display']}{flag} {_marks([c['chunk_id'] for c in cell['citations']])}".strip())
        blocks.append({"type": "bullets", "items": items or ["No fields could be extracted from this document."]})

    blocks.append({"type": "heading", "level": 2, "text": "Effect sizes"})
    forest = build_forest(ev, "RR")
    if forest["studies"]:
        blocks.append({"type": "paragraph", "text": "Risk ratios are computed by the application from the extracted per-arm counts (Katz log method, 95% CI); "
                                                    "where counts were not extracted the paper's own estimate is shown. No pooled estimate is included."})
        blocks.append({"type": "table", "header": ["Study", "RR (95% CI)", "Source", "Counts (intervention vs comparator)"], "rows": [
            [s["label"], f"{s['estimate']:.2f} ({s['ci_low']:.2f} to {s['ci_high']:.2f})" if s["ci_low"] is not None and s["ci_high"] is not None else f"{s['estimate']:.2f}",
             s["source"], (f"{s['events']['intervention_events']}/{s['events']['intervention_n']} vs {s['events']['comparator_events']}/{s['events']['comparator_n']}"
                           if s["events"] else "")] for s in forest["studies"]]})
    else:
        blocks.append({"type": "paragraph", "text": "No binary primary-outcome counts or risk ratios were extracted, so no effect-size table is shown."})

    blocks.append({"type": "heading", "level": 2, "text": "Risk of bias (Cochrane RoB 2, AI-assisted draft)"})
    if rob["assessments"]:
        blocks.append({"type": "paragraph", "text": "Judgements below are a draft produced from the cited passages and must be confirmed by a reviewer."})
        blocks.append({"type": "table", "header": ["Study"] + [d["label"].split(" ", 1)[0] for d in rob["domains"]] + ["Overall"], "rows": [
            [study_label(a)] + [JUDGEMENT_LABEL.get(a["domains"].get(d["key"], {}).get("judgement", ""), "") for d in rob["domains"]]
            + [JUDGEMENT_LABEL.get(a["overall"]["judgement"], "")] for a in rob["assessments"]]})
        blocks.append({"type": "paragraph", "text": "Domains: " + "; ".join(d["label"] for d in rob["domains"]) + "."})
    else:
        blocks.append({"type": "paragraph", "text": "No risk-of-bias assessment has been run for this project."})

    abstract_only = [study_label(r) for r in ev["rows"] if r.get("abstract_only")]
    blocks.append({"type": "heading", "level": 2, "text": "Limitations"})
    lim = [
        "This summary covers only the documents in the project; it is not a systematic search and may miss relevant studies.",
        "Values were extracted by an AI-assisted pipeline from the cited passages; every number should be checked against the source.",
        f"{review_cells} extracted value(s) in the findings are flagged as needing review." if review_cells else "No findings are flagged for review, which does not replace checking them.",
        "Effect sizes are not pooled and heterogeneity between studies has not been assessed.",
        "Risk-of-bias judgements are an AI-assisted draft and the overall judgement uses a simplified rule." if rob["assessments"] else "No risk-of-bias assessment was run.",
    ]
    if abstract_only:
        lim.append("Only the abstract was available for: " + ", ".join(abstract_only) + ".")
    blocks.append({"type": "bullets", "items": lim})

    blocks.append({"type": "heading", "level": 2, "text": "References"})
    blocks.append({"type": "bullets", "items": [_reference(r, docs.get(r["document_id"])) for r in ev["rows"]]})
    meta = {"cites": {str(k): {"label": _short(v), "quote": v["quote"], "document_id": v["document_id"], "page": v["page_start"]} for k, v in cites.items()},
            "document_ids": [r["document_id"] for r in ev["rows"]]}
    return blocks, meta


def _short(c: dict) -> str:
    title = c["document_title"] or "Untitled"
    page = f", p.{c['page_start']}" if c["paginated"] and c["page_start"] else ""
    return f"{title[:40].rstrip()}{page}"


# ------------------------------------------------------------------------------ rendering

def _resolve(text: str, cites: dict[str, dict]) -> str:
    """Replace runs of [c:id] markers by one readable bracket: [Title, p.4; Other, p.2]."""

    def group(m: re.Match[str]) -> str:
        ids = re.findall(r"c:\s*(\d+)", m.group(0))
        labels = list(dict.fromkeys(cites[i]["label"] for i in ids if i in cites))
        return f"[{'; '.join(labels)}]" if labels else ""

    return re.sub(r"\s+([.,;])", lambda m: m.group(1), re.sub(r"(?:\[c:\s*\d+\])+", group, text)).strip()


def to_markdown(blocks: list[Block], cites: dict[str, dict]) -> str:
    out: list[str] = []
    for b in blocks:
        t = b["type"]
        if t == "heading":
            out.append("#" * b["level"] + " " + _resolve(b["text"], cites))
        elif t == "paragraph":
            out.append(_resolve(b["text"], cites))
        elif t == "bullets":
            out.append("\n".join("- " + _resolve(i, cites) for i in b["items"]))
        elif t == "table":
            esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")  # noqa: E731
            lines = ["| " + " | ".join(esc(h) for h in b["header"]) + " |", "|" + "---|" * len(b["header"])]
            lines += ["| " + " | ".join(esc(_resolve(str(c), cites)) for c in r) + " |" for r in b["rows"]]
            out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def to_docx(blocks: list[Block], cites: dict[str, dict]) -> bytes:
    doc = DocxDocument()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10.5)
    for b in blocks:
        t = b["type"]
        if t == "heading":
            doc.add_heading(_resolve(b["text"], cites), level=min(b["level"], 3) if b["level"] > 1 else 0)
        elif t == "paragraph":
            doc.add_paragraph(_resolve(b["text"], cites))
        elif t == "bullets":
            for i in b["items"]:
                doc.add_paragraph(_resolve(i, cites), style="List Bullet")
        elif t == "table":
            table = doc.add_table(rows=1, cols=len(b["header"]))
            table.style = "Table Grid"
            for i, h in enumerate(b["header"]):
                cell = table.rows[0].cells[i]
                cell.text = ""
                cell.paragraphs[0].add_run(str(h)).bold = True
            for r in b["rows"]:
                cells = table.add_row().cells
                for i, c in enumerate(r):
                    cells[i].text = _resolve(str(c), cites)
            doc.add_paragraph()
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


_CSS = (
    "body{font-family:sans-serif;font-size:9.5pt;line-height:1.35} h1{font-size:18pt} h2{font-size:13pt;margin-top:14pt} "
    "h3{font-size:11pt;margin-top:10pt} table{border-collapse:collapse;width:100%} th,td{border:1px solid #888;padding:3pt;font-size:8.5pt} "
    "th{background-color:#e8eef4} p.li{margin:0 0 2pt 12pt}"
)


def to_html(blocks: list[Block], cites: dict[str, dict]) -> str:
    e = lambda s: html.escape(_resolve(str(s), cites))  # noqa: E731
    out = []
    for b in blocks:
        t = b["type"]
        if t == "heading":
            out.append(f"<h{b['level']}>{e(b['text'])}</h{b['level']}>")
        elif t == "paragraph":
            out.append(f"<p>{e(b['text'])}</p>")
        elif t == "bullets":
            out += [f"<p class='li'>- {e(i)}</p>" for i in b["items"]]
        elif t == "table":
            head = "".join(f"<th>{html.escape(str(h))}</th>" for h in b["header"])
            rows = "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in r) + "</tr>" for r in b["rows"])
            out.append(f"<table><tr>{head}</tr>{rows}</table>")
    return "<html><body>" + "\n".join(out) + "</body></html>"


def to_pdf(blocks: list[Block], cites: dict[str, dict]) -> bytes:
    """HTML -> PDF with PyMuPDF's Story layout engine (no system dependencies, same on Windows and Linux)."""
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    story = pymupdf.Story(html=to_html(blocks, cites), user_css=_CSS)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (48, 48, -48, -48)
    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return buf.getvalue()
