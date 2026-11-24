# Retrieval evaluation

Run date: 2026-11-25

## Setup

- Corpus: 5 open-access randomised-controlled-trial papers (PDF, imported through the app's own Europe PMC import), 174 chunks (13 figure, 30 table, 131 text).
- Gold set: 30 questions, each mapped to one document and the page(s) that contain the answer (`eval/gold.jsonl`, labelled by reading the extracted text).
- A retrieved chunk is a hit when it is from the expected document and its page range overlaps an expected page. Metrics use the top 10 chunks: recall@k = share of questions with a hit in the top k; MRR = mean of 1/rank of the first hit (0 if none in the top 10).
- Embeddings: `BAAI/bge-small-en-v1.5` (384-d, fastembed ONNX, CPU), chunks of ~300 words with 50-word overlap, contextual header prepended before embedding.
- Hybrid = pgvector cosine (HNSW) + Postgres full-text (lexemes of the question scored with Okapi BM25 computed in SQL from the tsvector; the built-in `ts_rank_cd` with an OR-joined `websearch_to_tsquery` is reported separately) fused with Reciprocal Rank Fusion (k=60). Rerank candidates: top 30 of the fused list.
- `ts_rank_cd` has no inverse-document-frequency term, which is why the hybrid's lexical arm uses BM25 computed in SQL; a Python Okapi BM25 over the same chunks is included as a reference implementation.

## Results

| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |
|---|---|---|---|---|
| Postgres full-text (ts_rank_cd, OR query) | 0.83 (25/30) | 0.93 (28/30) | 0.608 | 418 |
| Postgres full-text (BM25 computed in SQL) | 1.00 (30/30) | 1.00 (30/30) | 0.784 | 437 |
| BM25 (in-process Okapi, reference) | 1.00 (30/30) | 1.00 (30/30) | 0.836 | 0 |
| Dense only (bge-small, pgvector HNSW) | 0.87 (26/30) | 0.87 (26/30) | 0.665 | 1442 |
| Hybrid RRF (dense + full-text) | 0.90 (27/30) | 0.93 (28/30) | 0.721 | 1712 |
| Hybrid + rerank (ms-marco-MiniLM-L-6-v2) | 0.97 (29/30) | 1.00 (30/30) | 0.910 | 9206 |

Latency is wall-clock per query from a laptop to a remote Neon database (network round trips dominate the database-backed rows; the BM25 row is in-process). It is not a production latency figure.

## Memory (process RSS, MB)

- Before loading models: 86
- After loading the embedding model and embedding one query: 263
- After additionally loading the cross-encoder reranker: 2226

## Questions not answered in the top 5 (per configuration)

- Postgres full-text (ts_rank_cd, OR query): ox02@>10, vd06@7, vd07@>10, ma06@6, gd06@9
- Postgres full-text (BM25 computed in SQL): none
- BM25 (in-process Okapi, reference): none
- Dense only (bge-small, pgvector HNSW): vd07@>10, ma02@>10, ma06@>10, gd03@>10
- Hybrid RRF (dense + full-text): vd07@>10, ma02@7, gd03@>10
- Hybrid + rerank (ms-marco-MiniLM-L-6-v2): vd07@7

Format: `question_id@rank of first hit` (`>10` = not retrieved).

## Reading these numbers honestly

- Small benchmark: 30 questions over 5 papers (174 chunks). One question is 3.3 points of recall, so differences of one or two questions are noise. The questions were written from the papers' text and share vocabulary with it, which favours lexical methods.
- BM25 is already at 30/30 recall@5 here, so hybrid fusion with a weak dense arm (quantized bge-small) does not beat it on recall; hybrid is kept because it is more robust to paraphrased questions, which this set barely contains.
- The cross-encoder rerank gives the largest gain in ranking quality (MRR 0.72 -> 0.91) but costs ~9 s per query on this laptop (30 candidates, CPU, 2.2 GB RSS after load). It is therefore OFF by default (`RERANK_ENABLED=false`) and does not fit a 512 MB host. It can be requested per query (`rerank: true`).
- Not evaluated: Gemini / OpenRouter / Voyage paths (no keys at evaluation time), answer faithfulness (Phase B).
