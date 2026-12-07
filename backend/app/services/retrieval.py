"""Hybrid retrieval: pgvector cosine (HNSW) + Postgres full-text, fused with Reciprocal Rank Fusion,
with an optional cross-encoder rerank. Every query is scoped by user_id AND project_id."""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Protocol

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import new_session
from app.core.errors import UpstreamError
from app.models.orm import Chunk, Document
from app.services.embeddings import get_embedder

log = logging.getLogger(__name__)

RRF_K = 60
_TOKEN = re.compile(r"[A-Za-z0-9]+")


@dataclass
class Filters:
    document_ids: Sequence[uuid.UUID] | None = None
    sections: Sequence[str] | None = None
    chunk_types: Sequence[str] | None = None


@dataclass
class Hit:
    chunk_id: int
    document_id: uuid.UUID
    document_title: str | None
    source_type: str
    page_start: int | None
    page_end: int | None
    paginated: bool
    section: str | None
    chunk_type: str
    text: str
    score: float
    ranks: dict[str, int] = field(default_factory=dict)  # per-ranker 1-based rank (diagnostics)


def rrf_fuse(rankings: Sequence[Sequence[int]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Reciprocal Rank Fusion: score(d) = sum over rankers of 1 / (k + rank(d)), rank starting at 1.
    Ties break by first appearance so the result is deterministic."""
    scores: dict[int, float] = defaultdict(float)
    first_seen: dict[int, int] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] += 1.0 / (k + rank)
            first_seen.setdefault(item, len(first_seen))
    return sorted(scores.items(), key=lambda kv: (-kv[1], first_seen[kv[0]]))


def to_or_query(question: str) -> str:
    """Natural-language question -> websearch_to_tsquery text with OR semantics. Stop words are
    removed by the 'english' text-search config; ANDing every word of a question matches nothing."""
    tokens = [t for t in _TOKEN.findall(question) if len(t) > 1 or t.isdigit()]
    return " or ".join(dict.fromkeys(t.lower() for t in tokens))


def weighted_rrf_fuse(rankings: Sequence[Sequence[int]], weights: Sequence[float], k: int = RRF_K) -> list[tuple[int, float]]:
    """Weighted RRF: score(d) = sum_r w_r / (k + rank_r(d)). Equal weights give plain RRF (up to a constant factor)."""
    scores: dict[int, float] = defaultdict(float)
    first_seen: dict[int, int] = {}
    for ranking, w in zip(rankings, weights):
        for rank, item in enumerate(ranking, start=1):
            scores[item] += w / (k + rank)
            first_seen.setdefault(item, len(first_seen))
    return sorted(scores.items(), key=lambda kv: (-kv[1], first_seen[kv[0]]))


def rank_norm_fuse(rankings: Sequence[Sequence[int]], weights: Sequence[float]) -> list[tuple[int, float]]:
    """Rank-normalised linear fusion: each ranker gives 1 - (rank-1)/n to the items it returned (n = its list length),
    0 to the others; scores are summed with the ranker weights."""
    scores: dict[int, float] = defaultdict(float)
    first_seen: dict[int, int] = {}
    for ranking, w in zip(rankings, weights):
        n = max(1, len(ranking))
        for rank, item in enumerate(ranking, start=1):
            scores[item] += w * (1 - (rank - 1) / n)
            first_seen.setdefault(item, len(first_seen))
    return sorted(scores.items(), key=lambda kv: (-kv[1], first_seen[kv[0]]))


# ---------------------------------------------------------------------------- rerankers

class Reranker(Protocol):
    name: str

    def scores(self, query: str, passages: Sequence[str]) -> list[float]: ...


class LocalCrossEncoder:
    name = "cross-encoder"

    def __init__(self, model_name: str):
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder

                    self._model = TextCrossEncoder(model_name=self.model_name)
        return [float(x) for x in self._model.rerank(query, list(passages))]


class VoyageReranker:
    name = "voyage"

    def __init__(self, api_key: str, model: str):
        self._key, self._model = api_key, model

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        for attempt in range(4):
            try:
                resp = httpx.post(
                    "https://api.voyageai.com/v1/rerank",
                    headers={"Authorization": f"Bearer {self._key}"},
                    json={"query": query, "documents": list(passages), "model": self._model, "top_k": len(passages)},
                    timeout=30,
                )
            except httpx.HTTPError as exc:
                raise UpstreamError("Voyage rerank is unreachable") from exc
            if resp.status_code != 429 or attempt == 3:
                break
            time.sleep(30)  # the free tier allows 3 requests per minute
        if resp.status_code >= 400:
            raise UpstreamError(f"Voyage rerank returned HTTP {resp.status_code}")
        out = [0.0] * len(passages)
        for item in resp.json()["data"]:
            out[item["index"]] = float(item["relevance_score"])
        return out


_rerankers: dict[str, Reranker] = {}


def get_reranker(backend: str | None = None) -> Reranker | None:
    s = get_settings()
    backend = backend or s.rerank_backend
    if backend == "auto":
        backend = "voyage" if s.voyage_api_key else "local"
    if backend not in _rerankers:
        if backend == "voyage":
            if not s.voyage_api_key:
                return None
            _rerankers[backend] = VoyageReranker(s.voyage_api_key, s.voyage_rerank_model)
        else:
            _rerankers[backend] = LocalCrossEncoder(s.rerank_model)
    return _rerankers[backend]


# ---------------------------------------------------------------------------- search

def _scope(project_id: uuid.UUID, user_id: uuid.UUID, filters: Filters | None) -> list:
    conds = [Chunk.user_id == user_id, Chunk.project_id == project_id]
    if filters:
        if filters.document_ids:
            conds.append(Chunk.document_id.in_(list(filters.document_ids)))
        if filters.sections:
            conds.append(Chunk.section.in_(list(filters.sections)))
        if filters.chunk_types:
            conds.append(Chunk.chunk_type.in_(list(filters.chunk_types)))
    return conds


def dense_ranking(db: Session, user_id: uuid.UUID, project_id: uuid.UUID, query: str, limit: int, filters: Filters | None = None) -> list[int]:
    qvec = get_embedder().embed_query(query)
    # Filtered HNSW search can return too few rows (the filter applies after the index scan);
    # pgvector >= 0.8 iterative scans keep scanning until `limit` rows pass the filter.
    # one statement instead of two SET LOCALs: each statement is a network round trip to the (remote) database
    db.execute(text("SELECT set_config('hnsw.ef_search', '100', true), set_config('hnsw.iterative_scan', 'relaxed_order', true)"))
    stmt = (
        select(Chunk.id)
        .where(*_scope(project_id, user_id, filters), Chunk.embedding.is_not(None))
        .order_by(Chunk.embedding.cosine_distance(qvec))
        .limit(limit)
    )
    return list(db.scalars(stmt))


BM25_K1 = 1.2
BM25_B = 0.75

_BM25_SQL = """
WITH q AS (SELECT DISTINCT lexeme FROM unnest(to_tsvector('english', :query)) AS t(lexeme)),
scope AS (
    SELECT id, tsv, length(tsv) AS dl FROM chunks
    WHERE user_id = :user_id AND project_id = :project_id {extra}
),
stats AS (SELECT count(*)::float8 AS n, greatest(avg(dl), 1)::float8 AS avgdl FROM scope),
terms AS (
    SELECT s.id, u.lexeme, coalesce(array_length(u.positions, 1), 1)::float8 AS tf, s.dl
    FROM scope s, unnest(s.tsv) AS u(lexeme, positions, weights)
    WHERE u.lexeme IN (SELECT lexeme FROM q)
),
df AS (SELECT lexeme, count(*)::float8 AS df FROM terms GROUP BY lexeme)
SELECT t.id
FROM terms t JOIN df USING (lexeme) CROSS JOIN stats st
GROUP BY t.id
ORDER BY sum(
    ln(1 + (st.n - df.df + 0.5) / (df.df + 0.5))
    * t.tf * (:k1 + 1) / (t.tf + :k1 * (1 - :b + :b * t.dl / st.avgdl))
) DESC, t.id
LIMIT :limit
"""


def lexical_ranking(
    db: Session,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    query: str,
    limit: int,
    filters: Filters | None = None,
    impl: str = "bm25",
) -> list[int]:
    """Full-text ranking inside Postgres. `bm25` (default) scores the query's lexemes with Okapi BM25
    computed from the tsvector (IDF over the scoped chunks, term frequency from lexeme positions);
    `ts_rank_cd` is Postgres' built-in cover-density rank, which has no IDF term."""
    if impl == "ts_rank_cd":
        q = to_or_query(query)
        if not q:
            return []
        tsq = func.websearch_to_tsquery("english", q)
        stmt = (
            select(Chunk.id)
            .where(*_scope(project_id, user_id, filters), Chunk.tsv.op("@@")(tsq))
            .order_by(func.ts_rank_cd(Chunk.tsv, tsq).desc(), Chunk.id)
            .limit(limit)
        )
        return list(db.scalars(stmt))
    extra, params = "", {}
    if filters:
        if filters.document_ids:
            extra += " AND document_id = ANY(:doc_ids)"
            params["doc_ids"] = list(filters.document_ids)
        if filters.sections:
            extra += " AND section = ANY(:sections)"
            params["sections"] = list(filters.sections)
        if filters.chunk_types:
            extra += " AND chunk_type = ANY(:chunk_types)"
            params["chunk_types"] = list(filters.chunk_types)
    rows = db.execute(
        text(_BM25_SQL.format(extra=extra)),
        {"query": query, "user_id": user_id, "project_id": project_id, "k1": BM25_K1, "b": BM25_B, "limit": limit, **params},
    )
    return [r[0] for r in rows]


_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="retrieval")


def _lexical_own_session(*args, **kwargs) -> list[int]:
    """lexical_ranking on its own session so it can overlap the dense query (a Session is not thread safe)."""
    db = new_session()
    try:
        return lexical_ranking(db, *args, **kwargs)
    finally:
        db.close()


def search(
    db: Session,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    query: str,
    *,
    top_k: int = 10,
    mode: str = "hybrid",  # hybrid | dense | lexical
    rerank: bool | None = None,
    rerank_backend: str | None = None,
    filters: Filters | None = None,
    candidates: int | None = None,
    fusion: str = "rrf",  # rrf | weighted_rrf | rank_norm
    weights: dict[str, float] | None = None,  # per ranker: {"dense": w, "lexical": w}; default 1.0 each
    parallel: bool = True,  # hybrid: run the lexical query on a second connection concurrently with the dense one
) -> list[Hit]:
    s = get_settings()
    use_rerank = rerank if rerank is not None else s.rerank_enabled
    # Candidate depth per ranker. A reranker needs a wide pool; without one, shallow lists fuse better: each ranker's weak tail
    # only adds noise to RRF (measured on the eval corpus: depth 8 beats depth 30 on both question sets, see eval/results.md).
    n = candidates or (max(s.rerank_candidates, top_k * 3) if use_rerank else max(s.retrieval_depth, top_k))
    rankings: dict[str, list[int]] = {}
    if mode not in ("hybrid", "dense", "lexical"):
        raise ValueError(f"unknown mode {mode}")
    if mode == "hybrid" and parallel:
        # the two rankers are independent queries: run the lexical one on a second connection while the dense one
        # embeds the query and runs here, so a hybrid search costs one database round trip of latency, not two
        lex_future = _pool.submit(_lexical_own_session, user_id, project_id, query, n, filters)
        try:
            dense = dense_ranking(db, user_id, project_id, query, n, filters)
        finally:
            lex = lex_future.result()
        rankings["dense"], rankings["lexical"] = dense, lex
    else:
        if mode in ("hybrid", "dense"):
            rankings["dense"] = dense_ranking(db, user_id, project_id, query, n, filters)
        if mode in ("hybrid", "lexical"):
            rankings["lexical"] = lexical_ranking(db, user_id, project_id, query, n, filters)

    w = [(weights or {}).get(name, 1.0) for name in rankings]
    if len(rankings) > 1 and fusion == "weighted_rrf":
        fused = weighted_rrf_fuse(list(rankings.values()), w)
    elif len(rankings) > 1 and fusion == "rank_norm":
        fused = rank_norm_fuse(list(rankings.values()), w)
    elif len(rankings) > 1:
        fused = rrf_fuse(list(rankings.values()))
    else:
        fused = None
    fused = fused if fused is not None else [(i, 1.0 / (RRF_K + r)) for r, i in enumerate(next(iter(rankings.values())), 1)]
    pool = fused[: (s.rerank_candidates if use_rerank else top_k)]
    if not pool:
        return []

    rows = db.execute(
        select(Chunk, Document.title, Document.source_type, Document.paginated)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_([i for i, _ in pool]), Chunk.user_id == user_id)
    ).all()
    by_id = {c.id: (c, title, st, pag) for c, title, st, pag in rows}

    hits: list[Hit] = []
    for cid, score in pool:
        if cid not in by_id:
            continue
        c, title, st, pag = by_id[cid]
        ranks = {name: r.index(cid) + 1 for name, r in rankings.items() if cid in r}
        hits.append(Hit(cid, c.document_id, title, st, c.page_start, c.page_end, pag, c.section, c.chunk_type, c.text, score, ranks))

    if use_rerank:
        reranker = get_reranker(rerank_backend)
        if reranker is not None and hits:
            sc = reranker.scores(query, [f"{by_id[h.chunk_id][0].header}\n{h.text}" for h in hits])
            for h, v in zip(hits, sc):
                h.score = v
            hits.sort(key=lambda h: -h.score)
            for r, h in enumerate(hits, 1):
                h.ranks["rerank"] = r
    return hits[:top_k]
