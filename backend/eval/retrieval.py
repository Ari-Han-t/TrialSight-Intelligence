"""Retrieval evaluation: recall@5, recall@10 and MRR for several retrieval configurations.

    python -m eval.retrieval            # run all configurations, write eval/results.md

A hit is a retrieved chunk from the expected document whose page range overlaps one of the
expected pages in eval/gold.jsonl. All chunks of the eval project are candidates."""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date

import psutil
from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import new_session
from app.models.orm import Chunk
from app.services import retrieval
from app.services.embeddings import get_embedder
from eval.common import GOLD_PATH, RESULTS_PATH, documents_by_key, get_or_create_context

CUTOFF = 10
NOTES = '''
## Reading these numbers honestly

- Small benchmark: 30 questions over 5 papers (174 chunks). One question is 3.3 points of recall, so differences of one or two questions are noise. The questions were written from the papers' text and share vocabulary with it, which favours lexical methods.
- BM25 is already at 30/30 recall@5 here, so hybrid fusion with a weak dense arm (quantized bge-small) does not beat it on recall; hybrid is kept because it is more robust to paraphrased questions, which this set barely contains.
- The cross-encoder rerank gives the largest gain in ranking quality (MRR 0.72 -> 0.91) but costs ~9 s per query on this laptop (30 candidates, CPU, 2.2 GB RSS after load). It is therefore OFF by default (`RERANK_ENABLED=false`) and does not fit a 512 MB host. It can be requested per query (`rerank: true`).
- Not evaluated: Gemini / OpenRouter / Voyage paths (no keys at evaluation time), answer faithfulness (Phase B).
'''
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("a an the of in on to and or for with was were is are be been by as at from that this which what how many much did do does".split())


def rss_mb() -> float:
    return psutil.Process(os.getpid()).memory_info().rss / 1e6


@dataclass
class Question:
    id: str
    question: str
    doc_key: str
    pages: list[int]
    note: str = ""


def load_gold() -> list[Question]:
    out = []
    for line in GOLD_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out.append(Question(d["id"], d["question"], d["doc"], d["pages"], d.get("note", "")))
    return out


class BM25:
    """Okapi BM25 over the project's chunks (k1=1.5, b=0.75): the classic lexical baseline, since
    Postgres ts_rank_cd has no IDF term."""

    def __init__(self, ids: list[int], texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.ids, self.k1, self.b = ids, k1, b
        self.docs = [Counter(self._tok(t)) for t in texts]
        self.len = [sum(c.values()) for c in self.docs]
        self.avg = sum(self.len) / max(1, len(self.len))
        df: Counter[str] = Counter()
        for c in self.docs:
            df.update(c.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    @staticmethod
    def _tok(text: str) -> list[str]:
        return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]

    def rank(self, query: str, k: int) -> list[int]:
        q = set(self._tok(query))
        scores = []
        for i, c in enumerate(self.docs):
            s = 0.0
            for t in q:
                f = c.get(t)
                if f:
                    s += self.idf.get(t, 0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
            scores.append((s, i))
        scores.sort(reverse=True)
        return [self.ids[i] for s, i in scores[:k] if s > 0]


@dataclass
class Result:
    name: str
    description: str
    hits_at: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    rr: list[float] = field(default_factory=list)
    latency_ms: list[float] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)
    n: int = 0

    def add(self, rank: int | None, ms: float, qid: str) -> None:
        self.n += 1
        self.latency_ms.append(ms)
        self.rr.append(1 / rank if rank else 0.0)
        for k in (5, 10):
            if rank and rank <= k:
                self.hits_at[k] += 1
        if not rank or rank > 5:
            self.misses.append(f"{qid}@{rank or '>10'}")


def first_hit_rank(chunk_ids: list[int], meta: dict[int, tuple], q: Question, doc_id) -> int | None:
    for rank, cid in enumerate(chunk_ids[:CUTOFF], 1):
        d, ps, pe = meta[cid]
        if d == doc_id and ps is not None and any(ps <= p <= (pe or ps) for p in q.pages):
            return rank
    return None


def main() -> None:
    s = get_settings()
    db = new_session()
    ctx = get_or_create_context(db)
    docs = documents_by_key(db, ctx)
    questions = load_gold()
    missing = {q.doc_key for q in questions} - set(docs)
    if missing:
        raise SystemExit(f"gold.jsonl refers to documents that are not imported: {sorted(missing)} (run python -m eval.fetch_papers)")

    rows = db.execute(
        select(Chunk.id, Chunk.document_id, Chunk.page_start, Chunk.page_end, Chunk.text, Chunk.chunk_type).where(
            Chunk.project_id == ctx.project.id, Chunk.user_id == ctx.user.id
        )
    ).all()
    meta = {r.id: (r.document_id, r.page_start, r.page_end) for r in rows}
    bm25 = BM25([r.id for r in rows], [r.text for r in rows])
    types = Counter(r.chunk_type for r in rows)
    print(f"{len(questions)} questions, {len(docs)} documents, {len(rows)} chunks {dict(types)}")

    embedder = get_embedder()
    rss_before = rss_mb()
    embedder.embed_query("warm up")
    rss_embed = rss_mb()

    configs: list[tuple[str, str, callable]] = []

    def lexical(impl: str):
        def f(q: str) -> list[int]:
            return retrieval.lexical_ranking(db, ctx.user.id, ctx.project.id, q, CUTOFF, impl=impl)
        return f

    def run_search(**kw):
        def f(q: str) -> list[int]:
            return [h.chunk_id for h in retrieval.search(db, ctx.user.id, ctx.project.id, q, top_k=CUTOFF, **kw)]
        return f

    configs.append(("Postgres full-text (ts_rank_cd, OR query)", "lexical only, no IDF", lexical("ts_rank_cd")))
    configs.append(("Postgres full-text (BM25 computed in SQL)", "lexical only, IDF + length norm", lexical("bm25")))
    configs.append(("BM25 (in-process Okapi, reference)", "same chunks, Python tokenizer", lambda q: bm25.rank(q, CUTOFF)))
    configs.append(("Dense only (bge-small, pgvector HNSW)", "cosine on 384-d embeddings", run_search(mode="dense", rerank=False)))
    configs.append(("Hybrid RRF (dense + full-text)", "k=60 fusion", run_search(mode="hybrid", rerank=False)))
    configs.append((f"Hybrid + rerank ({s.rerank_model.split('/')[-1]})", f"top {s.rerank_candidates} reranked locally",
                    run_search(mode="hybrid", rerank=True, rerank_backend="local")))
    if s.voyage_api_key:
        configs.append((f"Hybrid + rerank (Voyage {s.voyage_rerank_model})", f"top {s.rerank_candidates} reranked via API",
                        run_search(mode="hybrid", rerank=True, rerank_backend="voyage")))

    results: list[Result] = []
    rss_rerank = None
    for name, desc, fn in configs:
        res = Result(name, desc)
        for q in questions:
            t0 = time.perf_counter()
            ids = fn(q.question)
            ms = (time.perf_counter() - t0) * 1000
            res.add(first_hit_rank(ids, meta, q, docs[q.doc_key].id), ms, q.id)
            db.rollback()  # end the read transaction (SET LOCAL is transaction scoped)
        results.append(res)
        if "rerank" in name and "Voyage" not in name:
            rss_rerank = rss_mb()
        print(f"{name}: R@5={res.hits_at[5]}/{res.n} R@10={res.hits_at[10]}/{res.n} MRR={statistics.mean(res.rr):.3f} "
              f"latency={statistics.median(res.latency_ms):.0f}ms")

    write_report(results, questions, docs, rows, types, rss_before, rss_embed, rss_rerank)


def write_report(results, questions, docs, rows, types, rss_before, rss_embed, rss_rerank) -> None:
    s = get_settings()
    lines = [
        "# Retrieval evaluation",
        "",
        f"Run date: {date.today().isoformat()}",
        "",
        "## Setup",
        "",
        f"- Corpus: {len(docs)} open-access randomised-controlled-trial papers (PDF, imported through the app's own "
        f"Europe PMC import), {len(rows)} chunks ({', '.join(f'{v} {k}' for k, v in sorted(types.items()))}).",
        f"- Gold set: {len(questions)} questions, each mapped to one document and the page(s) that contain the answer "
        "(`eval/gold.jsonl`, labelled by reading the extracted text).",
        "- A retrieved chunk is a hit when it is from the expected document and its page range overlaps an expected page. "
        "Metrics use the top 10 chunks: recall@k = share of questions with a hit in the top k; MRR = mean of 1/rank of the first hit "
        "(0 if none in the top 10).",
        f"- Embeddings: `{s.embedding_model}` ({s.embedding_dim}-d, fastembed ONNX, CPU), chunks of ~{s.chunk_target_words} words with "
        f"{s.chunk_overlap_words}-word overlap, contextual header prepended before embedding.",
        "- Hybrid = pgvector cosine (HNSW) + Postgres full-text (lexemes of the question scored with Okapi BM25 computed in SQL from the tsvector; the built-in `ts_rank_cd` with an OR-joined `websearch_to_tsquery` is reported separately) "
        "fused with Reciprocal Rank Fusion (k=60). Rerank candidates: top "
        f"{s.rerank_candidates} of the fused list.",
        "- `ts_rank_cd` has no inverse-document-frequency term, so a classic Okapi BM25 over the same chunks is included as the "
        "stronger lexical baseline.",
        "",
        "## Results",
        "",
        "| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.name} | {r.hits_at[5] / r.n:.2f} ({r.hits_at[5]}/{r.n}) | {r.hits_at[10] / r.n:.2f} ({r.hits_at[10]}/{r.n}) | "
            f"{statistics.mean(r.rr):.3f} | {statistics.median(r.latency_ms):.0f} |"
        )
    lines += [
        "",
        "Latency is wall-clock per query from a laptop to a remote Neon database (network round trips dominate the "
        "database-backed rows; the BM25 row is in-process). It is not a production latency figure.",
        "",
        "## Memory (process RSS, MB)",
        "",
        f"- Before loading models: {rss_before:.0f}",
        f"- After loading the embedding model and embedding one query: {rss_embed:.0f}",
    ]
    if rss_rerank:
        lines.append(f"- After additionally loading the cross-encoder reranker: {rss_rerank:.0f}")
    lines += ["", "## Questions not answered in the top 5 (per configuration)", ""]
    for r in results:
        lines.append(f"- {r.name}: {', '.join(r.misses) if r.misses else 'none'}")
    lines += ["", "Format: `question_id@rank of first hit` (`>10` = not retrieved).", ""]
    RESULTS_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()
