"""Retrieval evaluation: recall@5, recall@10 and MRR for several retrieval configurations on two question sets.

    python -m eval.retrieval              # all configurations incl. Voyage rerank (needs VOYAGE_API_KEY; ~21 s/query on its free tier)
    python -m eval.retrieval --no-voyage

A hit is a retrieved chunk from the expected document whose page range overlaps one of the expected pages.
All chunks of the eval project are candidates. Writes the `retrieval` section of eval/results.md."""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import sys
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
from eval.common import GOLD_PATH, PARAPHRASE_PATH, documents_by_key, get_or_create_context, write_section

CUTOFF = 10
N_CAND = 30
VOYAGE_CANDIDATES = 15  # 30 passages exceed Voyage's free-tier 10K tokens/minute
SETS = {"original": GOLD_PATH, "paraphrase": PARAPHRASE_PATH}
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("a an the of in on to and or for with was were is are be been by as at from that this which what how many much did do does".split())

FUSION_ROWS = [
    ("rrf", "Hybrid RRF (dense + BM25, k=60)", "equal weights"),
    ("wrrf_lex2", "Hybrid weighted RRF, BM25 x2", "w_dense=1, w_bm25=2"),
    ("wrrf_dense2", "Hybrid weighted RRF, dense x2", "w_dense=2, w_bm25=1"),
    ("norm_1_1", "Hybrid rank-normalised linear", "1 - (rank-1)/n per ranker, equal weights"),
    ("norm_lex2", "Hybrid rank-normalised linear, BM25 x2", "w_bm25=2"),
    ("rrf_d8", "Hybrid RRF, 8 candidates per ranker (current default)", "equal weights, lists cut to their top 8 before fusion"),
]


def rss_mb() -> float:
    return psutil.Process(os.getpid()).memory_info().rss / 1e6


@dataclass
class Question:
    id: str
    question: str
    doc_key: str
    pages: list[int]
    note: str = ""


def load_gold(path) -> list[Question]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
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


def fuse_variants(dense: list[int], lex: list[int]) -> dict[str, list[int]]:
    ids = lambda f: [i for i, _ in f]  # noqa: E731
    return {
        "rrf": ids(retrieval.rrf_fuse([dense, lex])),
        "wrrf_lex2": ids(retrieval.weighted_rrf_fuse([dense, lex], [1.0, 2.0])),
        "wrrf_dense2": ids(retrieval.weighted_rrf_fuse([dense, lex], [2.0, 1.0])),
        "norm_1_1": ids(retrieval.rank_norm_fuse([dense, lex], [1.0, 1.0])),
        "norm_lex2": ids(retrieval.rank_norm_fuse([dense, lex], [1.0, 2.0])),
        "rrf_d8": ids(retrieval.rrf_fuse([dense[:8], lex[:8]])),
    }


def main() -> None:
    s = get_settings()
    use_voyage = bool(s.voyage_api_key) and "--no-voyage" not in sys.argv
    db = new_session()
    ctx = get_or_create_context(db)
    docs = documents_by_key(db, ctx)
    sets = {name: load_gold(path) for name, path in SETS.items()}
    missing = {q.doc_key for qs in sets.values() for q in qs} - set(docs)
    if missing:
        raise SystemExit(f"gold files refer to documents that are not imported: {sorted(missing)} (run python -m eval.fetch_papers)")

    rows = db.execute(
        select(Chunk.id, Chunk.document_id, Chunk.page_start, Chunk.page_end, Chunk.text, Chunk.header, Chunk.chunk_type).where(
            Chunk.project_id == ctx.project.id, Chunk.user_id == ctx.user.id
        )
    ).all()
    meta = {r.id: (r.document_id, r.page_start, r.page_end) for r in rows}
    rerank_text = {r.id: f"{r.header}\n{r.text}" for r in rows}
    bm25 = BM25([r.id for r in rows], [r.text for r in rows])
    types = Counter(r.chunk_type for r in rows)
    print({k: len(v) for k, v in sets.items()}, f"{len(docs)} documents, {len(rows)} chunks {dict(types)}", flush=True)
    embedder = get_embedder()
    rss_before = rss_mb()
    embedder.embed_query("warm up")
    rss_embed = rss_mb()
    reranker = retrieval.get_reranker("voyage") if use_voyage else None

    all_results: dict[str, list[Result]] = {}
    for set_name, questions in sets.items():
        res: dict[str, Result] = {}

        def get(key: str, name: str, desc: str, res=res) -> Result:
            return res.setdefault(key, Result(name, desc))

        for q in questions:
            doc_id = docs[q.doc_key].id

            def timed(fn):
                t0 = time.perf_counter()
                out = fn()
                db.rollback()  # end the read transaction (SET LOCAL is transaction scoped)
                return out, (time.perf_counter() - t0) * 1000

            dense, t_dense = timed(lambda: retrieval.dense_ranking(db, ctx.user.id, ctx.project.id, q.question, N_CAND))
            lex, t_lex = timed(lambda: retrieval.lexical_ranking(db, ctx.user.id, ctx.project.id, q.question, N_CAND, impl="bm25"))
            tsr, t_ts = timed(lambda: retrieval.lexical_ranking(db, ctx.user.id, ctx.project.id, q.question, CUTOFF, impl="ts_rank_cd"))
            t0 = time.perf_counter()
            py = bm25.rank(q.question, CUTOFF)
            t_py = (time.perf_counter() - t0) * 1000
            rk = lambda ids, q=q, doc_id=doc_id: first_hit_rank(ids, meta, q, doc_id)  # noqa: E731
            get("ts", "Postgres full-text (ts_rank_cd, OR query)", "lexical only, no IDF").add(rk(tsr), t_ts, q.id)
            get("bm25sql", "Postgres full-text (BM25 computed in SQL)", "lexical only, IDF + length norm").add(rk(lex), t_lex, q.id)
            get("bm25py", "BM25 (in-process Okapi, reference)", "same chunks, Python tokenizer").add(rk(py), t_py, q.id)
            get("dense", "Dense only (bge-small, pgvector HNSW)", "cosine on 384-d embeddings").add(rk(dense), t_dense, q.id)
            fused = fuse_variants(dense, lex)
            for key, name, desc in FUSION_ROWS:
                get(key, name, desc).add(rk(fused[key]), t_dense + t_lex, q.id)
            if reranker is not None:
                pool = fused["rrf"][:VOYAGE_CANDIDATES]
                time.sleep(25)  # Voyage's free tier allows 3 requests/minute and 10K tokens/minute; pacing keeps the measured latency free of retry waits
                t0 = time.perf_counter()
                sc = reranker.scores(q.question, [rerank_text[i] for i in pool])
                ms = (time.perf_counter() - t0) * 1000
                order = [i for _, i in sorted(zip(sc, pool), key=lambda x: -x[0])]
                get("voyage", f"Hybrid RRF + Voyage rerank ({s.voyage_rerank_model})", "reranked via API").add(rk(order), t_dense + t_lex + ms, q.id)
                print(f"  [{set_name}] {q.id} reranked ({ms:.0f} ms)", flush=True)
        all_results[set_name] = list(res.values())
        for r in res.values():
            print(f"[{set_name}] {r.name}: R@5={r.hits_at[5]}/{r.n} R@10={r.hits_at[10]}/{r.n} MRR={statistics.mean(r.rr):.3f} "
                  f"latency={statistics.median(r.latency_ms):.0f}ms", flush=True)
    write_report(all_results, sets, docs, rows, types, rss_before, rss_embed, use_voyage)


def table(results: list[Result]) -> list[str]:
    out = ["| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |", "|---|---|---|---|---|"]
    for r in results:
        out.append(f"| {r.name} | {r.hits_at[5] / r.n:.2f} ({r.hits_at[5]}/{r.n}) | {r.hits_at[10] / r.n:.2f} ({r.hits_at[10]}/{r.n}) | "
                   f"{statistics.mean(r.rr):.3f} | {statistics.median(r.latency_ms):.0f} |")
    return out


def write_report(all_results, sets, docs, rows, types, rss_before, rss_embed, used_voyage) -> None:
    s = get_settings()
    lines = [
        "## Retrieval",
        "",
        f"Run date: {date.today().isoformat()}",
        "",
        "### Setup",
        "",
        f"- Corpus: {len(docs)} open-access randomised-controlled-trial papers (PDF, imported through the app's own Europe PMC import), "
        f"{len(rows)} chunks ({', '.join(f'{v} {k}' for k, v in sorted(types.items()))}).",
        f"- Question sets: **original** ({len(sets['original'])} questions, `eval/gold.jsonl`, written from the papers' text so they share its vocabulary) and "
        f"**paraphrase** ({len(sets['paraphrase'])} questions, `eval/gold_paraphrase.jsonl`, same answer locations asked in different words, e.g. "
        "'uterotonic drip rates', 'labour-inducing hormone', 'unusually big newborns' instead of the paper's terms).",
        "- A retrieved chunk is a hit when it is from the expected document and its page range overlaps an expected page. Metrics use the top 10: "
        "recall@k = share of questions with a hit in the top k; MRR = mean of 1/rank of the first hit (0 if none in the top 10).",
        f"- Embeddings: `{s.embedding_model}` ({s.embedding_dim}-d, fastembed ONNX, CPU); chunks of ~{s.chunk_target_words} words, "
        f"{s.chunk_overlap_words}-word overlap, contextual header prepended before embedding.",
        "- Hybrid = pgvector cosine (HNSW) + Postgres full-text scored with Okapi BM25 computed in SQL, 30 candidates per ranker, fused with Reciprocal Rank "
        "Fusion (k=60) unless a row says otherwise. Fusion variants are computed from the same two candidate lists, so their latency is dense + BM25 query time. "
        f"The rerank row reranks the top {VOYAGE_CANDIDATES} fused candidates (30 passages exceed Voyage's free-tier limit of 10K tokens/minute; the free tier also allows 3 requests/minute, so those queries were paced at one per ~25 s).",
        "",
    ]
    for set_name in ("original", "paraphrase"):
        lines += [f"### {set_name.capitalize()} set ({len(sets[set_name])} questions)", ""] + table(all_results[set_name]) + [""]
    lines += ["Questions not answered in the top 5 (`question_id@rank of first hit`, `>10` = not retrieved):", ""]
    for set_name in ("original", "paraphrase"):
        for r in all_results[set_name]:
            lines.append(f"- [{set_name}] {r.name}: {', '.join(r.misses) if r.misses else 'none'}")
    lines += [
        "",
        "Latency is wall-clock per query from a laptop to a remote Neon database (network round trips dominate the database-backed rows; the Python BM25 row is "
        "in-process). It is not a production latency figure.",
        "",
        f"Memory (process RSS, MB): {rss_before:.0f} before loading models, {rss_embed:.0f} after loading the embedding model and embedding one query. "
        "The local cross-encoder reranker needed ~2.2 GB RSS when it was measured earlier and is not part of this run; "
        + ("reranking here uses the Voyage API." if used_voyage else "no rerank row was run (no VOYAGE_API_KEY or --no-voyage)."),
    ]
    write_section("retrieval", "\n".join(lines))
    print("wrote retrieval section")


if __name__ == "__main__":
    main()
