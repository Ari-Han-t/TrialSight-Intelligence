"""Answer faithfulness evaluation: run the full agent (tools, answer, citation verifier, corrective round) on gold
questions and on questions the corpus cannot answer.

    python -m eval.faithfulness            # 15 answerable + 4 unanswerable questions, real models

Metrics: share of cited claims the verifier marks supported (and supported+partial), share of answerable answers with at
least one citation, share of answerable answers that cite a passage on an expected page (a check independent of the
verifier), refusal correctness on unanswerable questions, false refusals on answerable ones, latency and tokens.
The verifier is itself a model (gpt-oss-20b), so 'supported' is a model judgement, not ground truth."""

from __future__ import annotations

import json
import os
import statistics
import time
from collections import Counter
from datetime import date

from app.agent.citations import is_refusal
from app.agent.loop import AgentRun
from app.core.config import get_settings
from app.core.db import new_session
from app.llm.call import LLMClient
from eval.common import GOLD_PATH, documents_by_key, get_or_create_context, write_section

# 15 answerable questions from eval/gold.jsonl (about three per paper, mixing fact lookup, numbers and methods)
ANSWERABLE = ["ox01", "ox03", "ox04", "vd02", "vd03", "vd04", "vd06", "ma02", "ma04", "ma07", "gd02", "gd04", "gd06", "st02", "st03"]
# questions the five papers cannot answer
UNANSWERABLE = [
    ("u1", "What is the recommended warfarin starting dose for patients with atrial fibrillation?"),
    ("u2", "What was the five-year all-cause mortality in the dapagliflozin heart failure trial?"),
    ("u3", "How effective was the influenza vaccine in reducing hospital admissions in older adults?"),
    ("u4", "What were the results of the trial of cognitive behavioural therapy for insomnia?"),
]
PAUSE_SECONDS = 20  # free tiers allow ~8,000 tokens/minute on Groq: pacing questions keeps the run from spending its time in 429 waits
AGENT_TIMEOUT_SECONDS = 600.0  # the app default (180 s) is a user-facing limit; an evaluation should wait out rate limits instead of failing
RAW_PATH = "eval/.faithfulness_raw.json"


def load_gold() -> dict[str, dict]:
    return {d["id"]: d for d in (json.loads(x) for x in GOLD_PATH.read_text(encoding="utf-8").splitlines() if x.strip())}


def run_one(db, ctx, question: str) -> dict:
    events: list[tuple[str, dict]] = []
    llm = LLMClient(reasoning_effort="low", max_retries=6, max_wait_seconds=90, on_wait=lambda role, s: events.append(("wait", {"seconds": s})))
    t0 = time.monotonic()
    settings = get_settings().model_copy(update={"agent_timeout_seconds": AGENT_TIMEOUT_SECONDS})
    run = AgentRun(db=db, llm=llm, user_id=ctx.user.id, project_id=ctx.project.id, question=question, emit=lambda e, d: events.append((e, d)),
                   settings=settings)
    res = run.run()
    db.rollback()
    return {
        "answer": res.answer, "status": res.status, "error": res.error, "citations": res.citations, "verification": res.verification,
        "latency_s": time.monotonic() - t0, "tokens": llm.meter.total, "steps": res.steps, "tool_calls": res.tool_calls,
        "waited_s": sum(d["seconds"] for e, d in events if e == "wait"), "model": llm.last_model, "models": dict(llm.models),
        "corrected": bool(res.verification and res.verification.get("corrected")),
        "tools": [d.get("name") for e, d in events if e == "tool_call"],
    }


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}% ({a}/{b})" if b else "n/a"


def main() -> None:
    db = new_session()
    ctx = get_or_create_context(db)
    docs = documents_by_key(db, ctx)
    gold = load_gold()
    rows = []
    stop_at = float(os.environ.get("FAITH_DEADLINE_EPOCH", "0")) or None  # stop starting new questions after this time and report what finished
    partial = False
    for qid in ANSWERABLE:
        if stop_at and time.time() > stop_at:
            partial = True
            break
        g = gold[qid]
        print(f"{qid}: {g['question']}", flush=True)
        r = run_one(db, ctx, g["question"])
        doc_id = str(docs[g["doc"]].id)
        r["id"], r["answerable"], r["question"] = qid, True, g["question"]
        r["cites_expected"] = any(c["document_id"] == doc_id and c["page_start"] is not None
                                  and any(c["page_start"] <= p <= (c["page_end"] or c["page_start"]) for p in g["pages"]) for c in r["citations"])
        rows.append(r)
        v = r["verification"] or {}
        print(f"   {r['status']} {r['latency_s']:.0f}s {r['tokens']} tok steps={r['steps']} cites={len(r['citations'])} "
              f"verdicts s/p/u={v.get('supported')}/{v.get('partial')}/{v.get('unsupported')} refused={is_refusal(r['answer'])} model={r['model']}", flush=True)
        json.dump(rows, open(RAW_PATH, "w", encoding="utf-8"), indent=1, default=str)
        time.sleep(PAUSE_SECONDS)
    for qid, question in UNANSWERABLE:
        if stop_at and time.time() > stop_at:
            partial = True
            break
        print(f"{qid}: {question}", flush=True)
        r = run_one(db, ctx, question)
        r["id"], r["answerable"], r["question"], r["cites_expected"] = qid, False, question, False
        rows.append(r)
        print(f"   {r['status']} {r['latency_s']:.0f}s {r['tokens']} tok refused={is_refusal(r['answer'])} cites={len(r['citations'])}", flush=True)
        json.dump(rows, open(RAW_PATH, "w", encoding="utf-8"), indent=1, default=str)
        time.sleep(PAUSE_SECONDS)
    json.dump(rows, open(RAW_PATH, "w", encoding="utf-8"), indent=1, default=str)
    write_report(rows, partial)


def write_report(rows: list[dict], partial: bool = False) -> None:
    ans = [r for r in rows if r["answerable"]]
    unans = [r for r in rows if not r["answerable"]]
    ok = [r for r in ans if r["status"] == "done"]
    totals = Counter()
    for r in ok:
        v = r["verification"] or {}
        for k in ("supported", "partial", "unsupported", "unchecked", "total_claims", "uncited_sentences"):
            totals[k] += v.get(k, 0) or 0
    checked = totals["supported"] + totals["partial"] + totals["unsupported"]
    refused_ans = [r for r in ok if is_refusal(r["answer"])]
    with_cite = [r for r in ok if r["citations"]]
    corr_unans = [r for r in unans if r["status"] == "done" and is_refusal(r["answer"])]
    lat = [r["latency_s"] for r in rows if r["status"] == "done"]
    tok = [r["tokens"] for r in rows if r["status"] == "done"]
    models: Counter = Counter()
    for r in rows:
        models.update(r["models"])
    lines = [
        "## Answer faithfulness",
        "",
        f"Run date: {date.today().isoformat()}" + (" (PARTIAL: the run was stopped before every question was asked; see the counts below)" if partial else ""),
        "",
        "### Setup",
        "",
        f"- {len(ans)} answerable questions from `eval/gold.jsonl` (about three per paper) and {len(unans)} questions the corpus cannot answer "
        "(warfarin dosing, dapagliflozin, influenza vaccine, CBT for insomnia). Each question runs the full agent: tool loop on the `reasoning` role "
        "(Groq gpt-oss-120b, falling back to Gemini 2.5 Flash and OpenRouter on rate limits), then the citation verifier on the `fast` role and, "
        "when more than 30% of claims are unsupported, one corrective round.",
        "- 'Supported' is the verifier's judgement of each cited claim against the text of the chunk it cites. The verifier is a model "
        "(gpt-oss-20b), so these figures are model-judged, not human-labelled. 'Cites an expected page' is a separate, label-based check: "
        "the answer cites at least one chunk whose pages overlap the gold pages.",
        f"- Calls served per model (role:provider:model; a call falls through to the next provider when the first is rate limited): {', '.join(f'{k} x{v}' for k, v in sorted(models.items()))}.",
        "",
        "### Results",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Answerable questions completed | {pct(len(ok), len(ans))} |",
        f"| Cited claims judged supported | {pct(totals['supported'], checked)} |",
        f"| Cited claims judged supported or partially supported | {pct(totals['supported'] + totals['partial'], checked)} |",
        f"| Cited claims judged unsupported | {pct(totals['unsupported'], checked)} |",
        f"| Answerable answers with at least one citation | {pct(len(with_cite), len(ok))} |",
        f"| Answerable answers citing an expected gold page | {pct(sum(r['cites_expected'] for r in ok), len(ok))} |",
        f"| False refusals on answerable questions | {pct(len(refused_ans), len(ok))} |",
        f"| Correct refusals on unanswerable questions | {pct(len(corr_unans), len(unans))} |",
        f"| Unanswerable questions that produced a citation | {pct(sum(bool(r['citations']) for r in unans), len(unans))} |",
        f"| Answers that needed a corrective round | {pct(sum(r['corrected'] or (r['verification'] or {}).get('round') == 2 for r in ok), len(ok))} |",
        f"| Median latency per question | {statistics.median(lat):.1f} s |" if lat else "| Median latency | n/a |",
        f"| Median tokens per question (input + output, all calls) | {statistics.median(tok):.0f} |" if tok else "| Median tokens | n/a |",
        f"| Median agent steps / tool calls | {statistics.median([r['steps'] for r in ok]):.0f} / {statistics.median([r['tool_calls'] for r in ok]):.0f} |" if ok else "",
        f"| Time spent waiting out provider rate limits (total) | {sum(r['waited_s'] for r in rows):.0f} s |",
        "",
        "Latency includes waiting for provider rate limits and the verifier, and runs from a laptop over the public internet. "
        f"Cited claims checked: {checked} (verifier returned no verdict for {totals['unchecked']}); uncited factual-looking sentences: {totals['uncited_sentences']}.",
        "",
        "### Per question",
        "",
        "| Id | Status | Cites | Supported/partial/unsupported | Refused | Cites gold page | Latency (s) | Tokens | Reasoning calls served by |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        v = r["verification"] or {}
        lines.append(f"| {r['id']} | {r['status']} | {len(r['citations'])} | {v.get('supported', 0)}/{v.get('partial', 0)}/{v.get('unsupported', 0)} | "
                     f"{'yes' if is_refusal(r['answer']) else 'no'} | {'yes' if r['cites_expected'] else ('n/a' if not r['answerable'] else 'no')} | "
                     f"{r['latency_s']:.0f} | {r['tokens']} | {', '.join(k.split(':', 1)[1] + ' x' + str(v) for k, v in r['models'].items() if k.startswith('reasoning:'))} |")
    write_section("faithfulness", "\n".join(lines))
    print("wrote faithfulness section")


if __name__ == "__main__":
    main()
