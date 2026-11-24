"""CSV and XLSX export of the evidence table (with risk of bias)."""

from __future__ import annotations

import csv
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.extraction.views import format_value

JUDGEMENT_LABEL = {"low": "Low", "some_concerns": "Some concerns", "high": "High", "no_information": "No information"}
_FILL = {"needs_review": PatternFill("solid", fgColor="FFF2CC"), "not_reported": PatternFill("solid", fgColor="EDEDED")}
_JFILL = {"low": "C6EFCE", "some_concerns": "FFEB9C", "high": "FFC7CE", "no_information": "EDEDED"}


def study_label(row: dict) -> str:
    first = (row.get("authors") or [""])[0].split(" ")[0] if row.get("authors") else ""
    base = f"{first} {row['year']}".strip() if first and row.get("year") else (row.get("document_title") or "Untitled")
    return base[:80]


def _csv_safe(value: str) -> str:
    """Neutralise spreadsheet formula injection for cells that start with = + - @ (not numbers)."""
    if value[:1] in ("=", "+", "@") or (value[:1] == "-" and not value[1:2].isdigit()):
        return "'" + value
    return value


def to_csv(ev: dict, rob: dict | None = None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    rob_by_doc = {a["document_id"]: a for a in (rob or {}).get("assessments", [])}
    head = ["Study", "Document", "Source"] + [f["label"] for f in ev["fields"]]
    if rob:
        head += [f"RoB 2 - {d['label']}" for d in rob["domains"]] + ["RoB 2 - Overall"]
    head.append("Cells needing review")
    w.writerow(head)
    for row in ev["rows"]:
        values = [_csv_safe(format_value(f["kind"], row["cells"].get(f["key"], {}).get("value"))) for f in ev["fields"]]
        review = [f["label"] for f in ev["fields"] if row["cells"].get(f["key"], {}).get("status") == "needs_review"]
        line = [study_label(row), row.get("document_title") or "", row["source_type"]] + values
        if rob:
            a = rob_by_doc.get(row["document_id"])
            line += [JUDGEMENT_LABEL.get(a["domains"][d["key"]]["judgement"], "") if a and d["key"] in a["domains"] else "" for d in rob["domains"]]
            line.append(JUDGEMENT_LABEL.get(a["overall"]["judgement"], "") if a else "")
        line.append("; ".join(review))
        w.writerow(line)
    w.writerow([])
    w.writerow([ev["disclaimer"]])
    return buf.getvalue()


def _cite_text(c: dict) -> str:
    return c["label"]


def to_xlsx(ev: dict, rob: dict | None = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Evidence table"
    head = ["Study", "Document", "Source"] + [f["label"] for f in ev["fields"]]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.alignment = Alignment(wrap_text=True, vertical="top")
    for row in ev["rows"]:
        values = [_csv_safe(format_value(f["kind"], row["cells"].get(f["key"], {}).get("value"))) for f in ev["fields"]]
        ws.append([study_label(row), row.get("document_title") or "", row["source_type"]] + values)
        r = ws.max_row
        for i, f in enumerate(ev["fields"], start=4):
            cell = row["cells"].get(f["key"], {})
            cur = ws.cell(row=r, column=i)
            cur.alignment = Alignment(wrap_text=True, vertical="top")
            fill = _FILL.get(cell.get("status", ""))
            if fill:
                cur.fill = fill
    ws.append([])
    ws.append([ev["disclaimer"]])
    ws.append(["Yellow cells need review; grey cells were not reported in the sources. Citations are on the 'Citations' sheet."])
    ws.freeze_panes = "D2"
    for i in range(1, len(head) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 22 if i > 3 else (28 if i == 1 else 40 if i == 2 else 10)

    cs = wb.create_sheet("Citations")
    cs.append(["Study", "Field", "Value", "Status", "Confidence", "Edited by a reviewer", "Citation", "Page", "Section", "Quote", "Chunk id", "Note"])
    for c in cs[1]:
        c.font = Font(bold=True)
    for row in ev["rows"]:
        for f in ev["fields"]:
            cell = row["cells"].get(f["key"])
            if not cell:
                continue
            base = [study_label(row), f["label"], _csv_safe(format_value(f["kind"], cell.get("value"))), cell.get("status"),
                    cell.get("confidence"), "yes" if cell.get("edited") else "no"]
            cites = cell.get("citations") or [None]
            for c in cites:
                if c is None:
                    cs.append(base + ["", "", "", "", "", cell.get("note") or ""])
                else:
                    page = f"{c['page_start']}-{c['page_end']}" if c["page_end"] not in (None, c["page_start"]) else c["page_start"]
                    cs.append(base + [_cite_text(c), page if c["paginated"] else "", c["section"] or "", c["quote"], c["chunk_id"], cell.get("note") or ""])
    cs.column_dimensions["C"].width = 40
    cs.column_dimensions["G"].width = 50
    cs.column_dimensions["J"].width = 70

    if rob:
        rs = wb.create_sheet("Risk of bias")
        rs.append(["Study"] + [d["label"] for d in rob["domains"]] + ["Overall"])
        for c in rs[1]:
            c.font = Font(bold=True)
            c.alignment = Alignment(wrap_text=True, vertical="top")
        for a in rob["assessments"]:
            rs.append([study_label(a)] + [JUDGEMENT_LABEL.get(a["domains"].get(d["key"], {}).get("judgement", ""), "") for d in rob["domains"]]
                      + [JUDGEMENT_LABEL.get(a["overall"]["judgement"], "")])
            for i, d in enumerate(rob["domains"] + [{"key": "overall"}], start=2):
                j = a["overall"]["judgement"] if d["key"] == "overall" else a["domains"].get(d["key"], {}).get("judgement")
                if j in _JFILL:
                    rs.cell(row=rs.max_row, column=i).fill = PatternFill("solid", fgColor=_JFILL[j])
        rs.append([])
        rs.append([rob["disclaimer"]])
        rs.append(["RoB 2 overall judgements are derived from the domain judgements by a simplified rule and need reviewer confirmation."])
        rs.column_dimensions["A"].width = 28
        for i in range(2, 8):
            rs.column_dimensions[get_column_letter(i)].width = 20
        ds = wb.create_sheet("RoB support")
        ds.append(["Study", "Domain", "Judgement", "Rationale", "Quote", "Citation", "Edited by a reviewer"])
        for c in ds[1]:
            c.font = Font(bold=True)
        for a in rob["assessments"]:
            for d in rob["domains"]:
                dom = a["domains"].get(d["key"])
                if not dom:
                    continue
                ev_items = dom["evidence"] or [None]
                for e in ev_items:
                    cit = e["citation"] if e else None
                    ds.append([study_label(a), d["label"], JUDGEMENT_LABEL.get(dom["judgement"], dom["judgement"]), dom["rationale"],
                               e["quote"] if e else "", _cite_text(cit) if cit else "", "yes" if dom.get("edited") else "no"])
        ds.column_dimensions["D"].width = 60
        ds.column_dimensions["E"].width = 60
        ds.column_dimensions["F"].width = 50

    notes = wb.create_sheet("About")
    notes.append(["TrialSight evidence table"])
    notes.append([ev["disclaimer"]])
    notes["A1"].font = Font(bold=True)
    notes.column_dimensions["A"].width = 120
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
