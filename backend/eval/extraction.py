"""Extraction accuracy: run the evidence-table extraction on the five eval papers and compare three fields
(N randomised, primary outcome, primary result) with hand labels in eval/extraction_gold.json.

    python -m eval.extraction                 # roles: fast (gpt-oss-20b chain) and reasoning (gpt-oss-120b chain)
    python -m eval.extraction fast

Scoring (automatic, deliberately simple and stated in the report):
- N randomised: the extracted integer equals the label.
- Primary outcome: every phrase group of the label has at least one phrase in the extracted text.
- Primary result: every labelled number appears in the extracted text.
A cell also counts as 'cited' when it has at least one valid citation, and 'flagged' when its status is needs_review."""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import date

from app.core.db import new_session
from app.extraction import pipeline
from app.llm.call import LLMClient
from eval.common import EXTRACTION_GOLD_PATH, documents_by_key, get_or_create_context, write_section

FIELDS = ("n_randomised", "primary_outcome", "primary_result")
GROUPS = ("design", "pico", "results")  # the three groups that contain the scored fields


def score(field: str, value, gold: dict) -> bool:
    if value is None:
        return False
    if field == "n_randomised":
        return isinstance(value, int) and value == gold["n_randomised"]
    text = str(value).lower()
    if field == "primary_outcome":
        return all(any(p in text for p in group) for group in gold["primary_outcome_all"])
    nums = set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))
    return all(n in nums for n in gold["primary_result_numbers"])


def run_role(db, ctx, docs, gold, role: str) -> dict:
    out: dict = {}
    llm = LLMClient(reasoning_effort="low", max_retries=10, max_wait_seconds=150)
    t0 = time.monotonic()
    for pmcid, g in gold.items():
        if pmcid.startswith("_"):
            continue
        doc = docs[pmcid]
        cells = {}
        for grp in GROUPS:
            cells.update(pipeline.extract_group(db, llm, ctx.user.id, ctx.project.id, doc, grp, role=role))
            time.sleep(2)
        out[pmcid] = {f: cells[f].model_dump() for f in FIELDS}
        print(f"[{role}] {pmcid}: " + ", ".join(f"{f}={'ok' if score(f, cells[f].value, g) else 'MISS'}({cells[f].status})" for f in FIELDS), flush=True)
    return {"cells": out, "tokens": llm.meter.total, "calls": llm.meter.calls, "seconds": time.monotonic() - t0}


def main() -> None:
    roles = [a for a in sys.argv[1:]] or ["fast", "reasoning"]
    gold = json.loads(EXTRACTION_GOLD_PATH.read_text(encoding="utf-8"))
    db = new_session()
    ctx = get_or_create_context(db)
    docs = documents_by_key(db, ctx)
    raw_path = EXTRACTION_GOLD_PATH.parent / ".extraction_raw.json"  # earlier runs of other roles are kept and reported together
    runs = json.loads(raw_path.read_text(encoding="utf-8")) if raw_path.exists() else {}
    for role in roles:
        runs[role] = run_role(db, ctx, docs, gold, role)
        raw_path.write_text(json.dumps(runs, default=str), encoding="utf-8")
    write_report(runs, gold)


def write_report(runs: dict, gold: dict) -> None:
    papers = [k for k in gold if not k.startswith("_")]
    lines = [
        "## Extraction accuracy",
        "",
        f"Run date: {date.today().isoformat()}",
        "",
        "### Setup",
        "",
        f"- {len(papers)} papers, three fields each (N randomised, primary outcome, primary result) = {len(papers) * 3} cells per model role. "
        "Labels were written by reading the papers (`eval/extraction_gold.json`).",
        "- Scoring is automatic: N randomised = integer equals the label; primary outcome = every phrase group of the label is present in the extracted text; "
        "primary result = every labelled number appears in the extracted text. A cell scored correct can still be worded poorly, and a cell scored wrong "
        "may be partly right (the table below lists which).",
        "- Each field group is extracted from 7 retrieved passages, not from the whole paper. 'Cited' = at least one valid chunk citation; "
        "'flagged' = status `needs_review` (the number was not found in the cited passage, no valid citation, or low confidence).",
        "",
        "### Results",
        "",
        "| Model role | N randomised | Primary outcome | Primary result | All fields | Cells flagged for review | Tokens | Seconds |",
        "|---|---|---|---|---|---|---|---|",
    ]
    detail = ["", "### Per paper (correct = Y, wrong = n; the status is in brackets)", "", "| Paper | Role | N randomised | Primary outcome | Primary result |", "|---|---|---|---|---|"]
    for role, run in runs.items():
        hits = {f: 0 for f in FIELDS}
        flagged = 0
        for p in papers:
            cells = run["cells"][p]
            row = []
            for f in FIELDS:
                ok = score(f, cells[f]["value"], gold[p])
                hits[f] += ok
                flagged += cells[f]["status"] == "needs_review"
                row.append(f"{'Y' if ok else 'n'} ({cells[f]['status']})")
            detail.append(f"| {p} | {role} | " + " | ".join(row) + " |")
        n = len(papers)
        total = sum(hits.values())
        lines.append(f"| {role} | {hits['n_randomised']}/{n} | {hits['primary_outcome']}/{n} | {hits['primary_result']}/{n} | "
                     f"{total}/{n * 3} ({100 * total / (n * 3):.0f}%) | {flagged}/{n * 3} | {run['tokens']} | {run['seconds']:.0f} |")
    miss = ["", "### Wrong cells (extracted value vs label)", ""]
    for role, run in runs.items():
        for p in papers:
            for f in FIELDS:
                c = run["cells"][p][f]
                if not score(f, c["value"], gold[p]):
                    want = gold[p]["n_randomised"] if f == "n_randomised" else (gold[p]["primary_outcome_all"] if f == "primary_outcome" else gold[p]["primary_result_numbers"])
                    miss.append(f"- [{role}] {p} {f}: got `{str(c['value'])[:160]}` ({c['status']}); label {want}")
    write_section("extraction", "\n".join(lines + detail + miss))
    print("wrote extraction section")


if __name__ == "__main__":
    main()
