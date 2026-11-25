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

<!-- section:faithfulness -->
## Answer faithfulness

Run date: 2026-11-25

### Setup

- 15 answerable questions from `eval/gold.jsonl` (about three per paper) and 4 questions the corpus cannot answer (warfarin dosing, dapagliflozin, influenza vaccine, CBT for insomnia). Each question runs the full agent: tool loop on the `reasoning` role (Groq gpt-oss-120b, falling back to Gemini 2.5 Flash and OpenRouter on rate limits), then the citation verifier on the `fast` role and, when more than 30% of claims are unsupported, one corrective round.
- 'Supported' is the verifier's judgement of each cited claim against the text of the chunk it cites. The verifier is a model (gpt-oss-20b), so these figures are model-judged, not human-labelled. 'Cites an expected page' is a separate, label-based check: the answer cites at least one chunk whose pages overlap the gold pages.
- Models that served the final call of a question: groq:openai/gpt-oss-20b x4, groq:openai/gpt-oss-120b x7, gemini:gemini-2.5-flash-lite x2, openrouter:openrouter/free x6.

### Results

| Metric | Value |
|---|---|
| Answerable questions completed | 80% (12/15) |
| Cited claims judged supported | 77% (10/13) |
| Cited claims judged supported or partially supported | 85% (11/13) |
| Cited claims judged unsupported | 15% (2/13) |
| Answerable answers with at least one citation | 75% (9/12) |
| Answerable answers citing an expected gold page | 67% (8/12) |
| False refusals on answerable questions | 0% (0/12) |
| Correct refusals on unanswerable questions | 75% (3/4) |
| Unanswerable questions that produced a citation | 0% (0/4) |
| Answers that needed a corrective round | 8% (1/12) |
| Median latency per question | 9.9 s |
| Median tokens per question (input + output, all calls) | 4757 |
| Median agent steps / tool calls | 2 / 2 |
| Time spent waiting out provider rate limits (total) | 0 s |

Latency includes waiting for provider rate limits and the verifier, and runs from a laptop over the public internet. Cited claims checked: 13 (verifier returned no verdict for 1); uncited factual-looking sentences: 8.

### Per question

| Id | Status | Cites | Supported/partial/unsupported | Refused | Cites gold page | Latency (s) | Tokens | Model |
|---|---|---|---|---|---|---|---|---|
| ox01 | done | 1 | 0/1/0 | no | yes | 5 | 3466 | groq:openai/gpt-oss-20b |
| ox03 | done | 0 | 0/0/0 | no | no | 4 | 4757 | groq:openai/gpt-oss-120b |
| ox04 | done | 0 | 0/0/0 | no | no | 4 | 4644 | groq:openai/gpt-oss-120b |
| vd02 | done | 1 | 2/0/0 | no | yes | 10 | 5632 | gemini:gemini-2.5-flash-lite |
| vd03 | done | 1 | 1/0/0 | no | yes | 8 | 3003 | gemini:gemini-2.5-flash-lite |
| vd04 | done | 0 | 0/0/0 | no | no | 3 | 4531 | groq:openai/gpt-oss-120b |
| vd06 | done | 1 | 0/0/1 | no | yes | 33 | 23468 | openrouter:openrouter/free |
| ma02 | failed | 0 | 0/0/0 | no | no | 3 | 973 | groq:openai/gpt-oss-120b |
| ma04 | done | 1 | 1/0/1 | no | yes | 28 | 7508 | openrouter:openrouter/free |
| ma07 | failed | 0 | 0/0/0 | no | no | 17 | 10861 | openrouter:openrouter/free |
| gd02 | done | 2 | 2/0/0 | no | yes | 7 | 7988 | groq:openai/gpt-oss-20b |
| gd04 | done | 1 | 1/0/0 | no | no | 25 | 23378 | groq:openai/gpt-oss-20b |
| gd06 | failed | 0 | 0/0/0 | no | no | 3 | 956 | groq:openai/gpt-oss-120b |
| st02 | done | 2 | 0/0/0 | no | yes | 48 | 2994 | openrouter:openrouter/free |
| st03 | done | 2 | 3/0/0 | no | yes | 39 | 3496 | groq:openai/gpt-oss-20b |
| u1 | done | 0 | 0/0/0 | yes | n/a | 3 | 2863 | groq:openai/gpt-oss-120b |
| u2 | failed | 0 | 0/0/0 | no | n/a | 6 | 976 | groq:openai/gpt-oss-120b |
| u3 | done | 0 | 0/0/0 | yes | n/a | 18 | 12209 | openrouter:openrouter/free |
| u4 | done | 0 | 0/0/0 | yes | n/a | 29 | 22808 | openrouter:openrouter/free |
<!-- /section:faithfulness -->
