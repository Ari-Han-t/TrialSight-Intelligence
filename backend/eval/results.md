# Evaluation

<!-- section:retrieval -->
## Retrieval

Run date: 2026-11-25

### Setup

- Corpus: 5 open-access randomised-controlled-trial papers (PDF, imported through the app's own Europe PMC import), 174 chunks (13 figure, 30 table, 131 text).
- Question sets: **original** (30 questions, `eval/gold.jsonl`, written from the papers' text so they share its vocabulary) and **paraphrase** (20 questions, `eval/gold_paraphrase.jsonl`, same answer locations asked in different words, e.g. 'uterotonic drip rates', 'labour-inducing hormone', 'unusually big newborns' instead of the paper's terms).
- A retrieved chunk is a hit when it is from the expected document and its page range overlaps an expected page. Metrics use the top 10: recall@k = share of questions with a hit in the top k; MRR = mean of 1/rank of the first hit (0 if none in the top 10).
- Embeddings: `BAAI/bge-small-en-v1.5` (384-d, fastembed ONNX, CPU); chunks of ~300 words, 50-word overlap, contextual header prepended before embedding.
- Hybrid = pgvector cosine (HNSW) + Postgres full-text scored with Okapi BM25 computed in SQL, 30 candidates per ranker, fused with Reciprocal Rank Fusion (k=60) unless a row says otherwise. Fusion variants are computed from the same two candidate lists, so their latency is dense + BM25 query time. The rerank row reranks the top 30 fused candidates.

### Original set (30 questions)

| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |
|---|---|---|---|---|
| Postgres full-text (ts_rank_cd, OR query) | 0.83 (25/30) | 0.93 (28/30) | 0.608 | 335 |
| Postgres full-text (BM25 computed in SQL) | 1.00 (30/30) | 1.00 (30/30) | 0.784 | 417 |
| BM25 (in-process Okapi, reference) | 1.00 (30/30) | 1.00 (30/30) | 0.836 | 0 |
| Dense only (bge-small, pgvector HNSW) | 0.87 (26/30) | 0.87 (26/30) | 0.665 | 612 |
| Hybrid RRF (dense + BM25, k=60) | 0.90 (27/30) | 0.93 (28/30) | 0.721 | 1068 |
| Hybrid weighted RRF, BM25 x2 | 0.90 (27/30) | 0.93 (28/30) | 0.725 | 1068 |
| Hybrid weighted RRF, dense x2 | 0.90 (27/30) | 0.93 (28/30) | 0.713 | 1068 |
| Hybrid rank-normalised linear | 0.90 (27/30) | 0.97 (29/30) | 0.716 | 1068 |
| Hybrid rank-normalised linear, BM25 x2 | 0.93 (28/30) | 1.00 (30/30) | 0.732 | 1068 |

### Paraphrase set (20 questions)

| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |
|---|---|---|---|---|
| Postgres full-text (ts_rank_cd, OR query) | 0.65 (13/20) | 0.70 (14/20) | 0.360 | 348 |
| Postgres full-text (BM25 computed in SQL) | 0.55 (11/20) | 0.75 (15/20) | 0.315 | 415 |
| BM25 (in-process Okapi, reference) | 0.55 (11/20) | 0.65 (13/20) | 0.300 | 0 |
| Dense only (bge-small, pgvector HNSW) | 0.95 (19/20) | 0.95 (19/20) | 0.595 | 667 |
| Hybrid RRF (dense + BM25, k=60) | 0.80 (16/20) | 0.90 (18/20) | 0.469 | 1202 |
| Hybrid weighted RRF, BM25 x2 | 0.80 (16/20) | 0.85 (17/20) | 0.425 | 1202 |
| Hybrid weighted RRF, dense x2 | 0.85 (17/20) | 0.90 (18/20) | 0.498 | 1202 |
| Hybrid rank-normalised linear | 0.80 (16/20) | 0.90 (18/20) | 0.458 | 1202 |
| Hybrid rank-normalised linear, BM25 x2 | 0.80 (16/20) | 0.80 (16/20) | 0.421 | 1202 |

Questions not answered in the top 5 (`question_id@rank of first hit`, `>10` = not retrieved):

- [original] Postgres full-text (ts_rank_cd, OR query): ox02@>10, vd06@7, vd07@>10, ma06@6, gd06@9
- [original] Postgres full-text (BM25 computed in SQL): none
- [original] BM25 (in-process Okapi, reference): none
- [original] Dense only (bge-small, pgvector HNSW): vd07@>10, ma02@>10, ma06@>10, gd03@>10
- [original] Hybrid RRF (dense + BM25, k=60): vd07@>10, ma02@7, gd03@>10
- [original] Hybrid weighted RRF, BM25 x2: vd07@>10, ma02@7, gd03@>10
- [original] Hybrid weighted RRF, dense x2: vd07@>10, ma02@10, gd03@>10
- [original] Hybrid rank-normalised linear: vd07@>10, ma02@10, gd03@9
- [original] Hybrid rank-normalised linear, BM25 x2: vd07@6, ma02@7
- [paraphrase] Postgres full-text (ts_rank_cd, OR query): pox02@>10, pox03@>10, pox06@>10, pvd04@>10, pma04@>10, pma07@7, pgd04@>10
- [paraphrase] Postgres full-text (BM25 computed in SQL): pox02@>10, pox06@>10, pvd01@7, pvd04@6, pma03@6, pma04@>10, pgd04@>10, pst02@6, pst03@>10
- [paraphrase] BM25 (in-process Okapi, reference): pox02@>10, pox03@6, pox06@>10, pvd04@>10, pvd06@>10, pma04@>10, pgd01@7, pgd04@>10, pst03@>10
- [paraphrase] Dense only (bge-small, pgvector HNSW): pox02@>10
- [paraphrase] Hybrid RRF (dense + BM25, k=60): pox02@>10, pma04@>10, pgd04@8, pst03@6
- [paraphrase] Hybrid weighted RRF, BM25 x2: pox02@>10, pma04@>10, pgd04@8, pst03@>10
- [paraphrase] Hybrid weighted RRF, dense x2: pox02@>10, pma04@>10, pgd04@8
- [paraphrase] Hybrid rank-normalised linear: pox02@>10, pma04@>10, pgd04@8, pst03@7
- [paraphrase] Hybrid rank-normalised linear, BM25 x2: pox02@>10, pma04@>10, pgd04@>10, pst03@>10

Latency is wall-clock per query from a laptop to a remote Neon database (network round trips dominate the database-backed rows; the Python BM25 row is in-process). It is not a production latency figure.

Memory (process RSS, MB): 87 before loading models, 266 after loading the embedding model and embedding one query. The local cross-encoder reranker needed ~2.2 GB RSS when it was measured earlier and is not part of this run; no rerank row was run (no VOYAGE_API_KEY or --no-voyage).
<!-- /section:retrieval -->
