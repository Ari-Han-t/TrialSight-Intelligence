# Evaluation

<!-- section:retrieval -->
## Retrieval

Run date: 2026-11-25

### Setup

- Corpus: 5 open-access randomised-controlled-trial papers (PDF, imported through the app's own Europe PMC import), 174 chunks (13 figure, 30 table, 131 text).
- Question sets: **original** (30 questions, `eval/gold.jsonl`, written from the papers' text so they share its vocabulary) and **paraphrase** (20 questions, `eval/gold_paraphrase.jsonl`, same answer locations asked in different words, e.g. 'uterotonic drip rates', 'labour-inducing hormone', 'unusually big newborns' instead of the paper's terms).
- A retrieved chunk is a hit when it is from the expected document and its page range overlaps an expected page. Metrics use the top 10: recall@k = share of questions with a hit in the top k; MRR = mean of 1/rank of the first hit (0 if none in the top 10).
- Embeddings: `BAAI/bge-small-en-v1.5` (384-d, fastembed ONNX, CPU); chunks of ~300 words, 50-word overlap, contextual header prepended before embedding.
- Hybrid = pgvector cosine (HNSW) + Postgres full-text scored with Okapi BM25 computed in SQL, 30 candidates per ranker, fused with Reciprocal Rank Fusion (k=60) unless a row says otherwise. Fusion variants are computed from the same two candidate lists, so their latency is dense + BM25 query time. The rerank row reranks the top 15 fused candidates (30 passages exceed Voyage's free-tier limit of 10K tokens/minute; the free tier also allows 3 requests/minute, so those queries were paced at one per ~25 s).

### Original set (30 questions)

| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |
|---|---|---|---|---|
| Postgres full-text (ts_rank_cd, OR query) | 0.83 (25/30) | 0.93 (28/30) | 0.608 | 573 |
| Postgres full-text (BM25 computed in SQL) | 1.00 (30/30) | 1.00 (30/30) | 0.784 | 393 |
| BM25 (in-process Okapi, reference) | 1.00 (30/30) | 1.00 (30/30) | 0.836 | 1 |
| Dense only (bge-small, pgvector HNSW) | 0.87 (26/30) | 0.87 (26/30) | 0.665 | 676 |
| Hybrid RRF (dense + BM25, k=60) | 0.90 (27/30) | 0.93 (28/30) | 0.721 | 1115 |
| Hybrid weighted RRF, BM25 x2 | 0.90 (27/30) | 0.93 (28/30) | 0.725 | 1115 |
| Hybrid weighted RRF, dense x2 | 0.90 (27/30) | 0.93 (28/30) | 0.713 | 1115 |
| Hybrid rank-normalised linear | 0.90 (27/30) | 0.97 (29/30) | 0.716 | 1115 |
| Hybrid rank-normalised linear, BM25 x2 | 0.93 (28/30) | 1.00 (30/30) | 0.732 | 1115 |
| Hybrid RRF + Voyage rerank (rerank-2.5) | 0.93 (28/30) | 0.93 (28/30) | 0.811 | 33452 |

### Paraphrase set (20 questions)

| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |
|---|---|---|---|---|
| Postgres full-text (ts_rank_cd, OR query) | 0.65 (13/20) | 0.70 (14/20) | 0.360 | 294 |
| Postgres full-text (BM25 computed in SQL) | 0.55 (11/20) | 0.75 (15/20) | 0.315 | 300 |
| BM25 (in-process Okapi, reference) | 0.55 (11/20) | 0.65 (13/20) | 0.300 | 1 |
| Dense only (bge-small, pgvector HNSW) | 0.95 (19/20) | 0.95 (19/20) | 0.595 | 495 |
| Hybrid RRF (dense + BM25, k=60) | 0.80 (16/20) | 0.90 (18/20) | 0.469 | 861 |
| Hybrid weighted RRF, BM25 x2 | 0.80 (16/20) | 0.85 (17/20) | 0.425 | 861 |
| Hybrid weighted RRF, dense x2 | 0.85 (17/20) | 0.90 (18/20) | 0.498 | 861 |
| Hybrid rank-normalised linear | 0.80 (16/20) | 0.90 (18/20) | 0.458 | 861 |
| Hybrid rank-normalised linear, BM25 x2 | 0.80 (16/20) | 0.80 (16/20) | 0.421 | 861 |
| Hybrid RRF + Voyage rerank (rerank-2.5) | 0.90 (18/20) | 0.90 (18/20) | 0.817 | 32743 |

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
- [original] Hybrid RRF + Voyage rerank (rerank-2.5): vd07@>10, gd03@>10
- [paraphrase] Postgres full-text (ts_rank_cd, OR query): pox02@>10, pox03@>10, pox06@>10, pvd04@>10, pma04@>10, pma07@7, pgd04@>10
- [paraphrase] Postgres full-text (BM25 computed in SQL): pox02@>10, pox06@>10, pvd01@7, pvd04@6, pma03@6, pma04@>10, pgd04@>10, pst02@6, pst03@>10
- [paraphrase] BM25 (in-process Okapi, reference): pox02@>10, pox03@6, pox06@>10, pvd04@>10, pvd06@>10, pma04@>10, pgd01@7, pgd04@>10, pst03@>10
- [paraphrase] Dense only (bge-small, pgvector HNSW): pox02@>10
- [paraphrase] Hybrid RRF (dense + BM25, k=60): pox02@>10, pma04@>10, pgd04@8, pst03@6
- [paraphrase] Hybrid weighted RRF, BM25 x2: pox02@>10, pma04@>10, pgd04@8, pst03@>10
- [paraphrase] Hybrid weighted RRF, dense x2: pox02@>10, pma04@>10, pgd04@8
- [paraphrase] Hybrid rank-normalised linear: pox02@>10, pma04@>10, pgd04@8, pst03@7
- [paraphrase] Hybrid rank-normalised linear, BM25 x2: pox02@>10, pma04@>10, pgd04@>10, pst03@>10
- [paraphrase] Hybrid RRF + Voyage rerank (rerank-2.5): pox02@>10, pma04@>10

Latency is wall-clock per query from a laptop to a remote Neon database (network round trips dominate the database-backed rows; the Python BM25 row is in-process). It is not a production latency figure.

Memory (process RSS, MB): 88 before loading models, 265 after loading the embedding model and embedding one query. The local cross-encoder reranker needed ~2.2 GB RSS when it was measured earlier and is not part of this run; reranking here uses the Voyage API.
<!-- /section:retrieval -->

<!-- section:faithfulness -->
## Answer faithfulness

Run date: 2026-11-25

### Setup

- 15 answerable questions from `eval/gold.jsonl` (about three per paper) and 4 questions the corpus cannot answer (warfarin dosing, dapagliflozin, influenza vaccine, CBT for insomnia). Each question runs the full agent: tool loop on the `reasoning` role (Groq gpt-oss-120b, falling back to Gemini 2.5 Flash and OpenRouter on rate limits), then the citation verifier on the `fast` role and, when more than 30% of claims are unsupported, one corrective round.
- 'Supported' is the verifier's judgement of each cited claim against the text of the chunk it cites. The verifier is a model (gpt-oss-20b), so these figures are model-judged, not human-labelled. 'Cites an expected page' is a separate, label-based check: the answer cites at least one chunk whose pages overlap the gold pages.
- Calls served per model (role:provider:model; a call falls through to the next provider when the first is rate limited): fast:gemini:gemini-2.5-flash-lite x2, fast:groq:openai/gpt-oss-20b x9, fast:openrouter:openrouter/free x2, reasoning:gemini:gemini-2.5-flash x2, reasoning:groq:openai/gpt-oss-120b x33, reasoning:openrouter:openrouter/free x10.

### Results

| Metric | Value |
|---|---|
| Answerable questions completed | 87% (13/15) |
| Cited claims judged supported | 70% (14/20) |
| Cited claims judged supported or partially supported | 85% (17/20) |
| Cited claims judged unsupported | 15% (3/20) |
| Answerable answers with at least one citation | 100% (13/13) |
| Answerable answers citing an expected gold page | 85% (11/13) |
| False refusals on answerable questions | 0% (0/13) |
| Correct refusals on unanswerable questions | 25% (1/4) |
| Unanswerable questions that produced a citation | 0% (0/4) |
| Answers that needed a corrective round | 0% (0/13) |
| Median latency per question | 12.9 s |
| Median tokens per question (input + output, all calls) | 3704 |
| Median agent steps / tool calls | 2 / 1 |
| Time spent waiting out provider rate limits (total) | 983 s |

Latency includes waiting for provider rate limits and the verifier, and runs from a laptop over the public internet. Cited claims checked: 20 (verifier returned no verdict for 0); uncited factual-looking sentences: 1.

### Per question

| Id | Status | Cites | Supported/partial/unsupported | Refused | Cites gold page | Latency (s) | Tokens | Reasoning calls served by |
|---|---|---|---|---|---|---|---|---|
| ox01 | done | 1 | 1/0/0 | no | yes | 8 | 3477 | groq:openai/gpt-oss-120b x2 |
| ox03 | done | 2 | 0/1/1 | no | yes | 9 | 7387 | groq:openai/gpt-oss-120b x4 |
| ox04 | done | 1 | 0/1/0 | no | yes | 4 | 3779 | groq:openai/gpt-oss-120b x2 |
| vd02 | done | 1 | 1/0/0 | no | yes | 17 | 3063 | openrouter:openrouter/free x2 |
| vd03 | done | 1 | 1/0/0 | no | yes | 4 | 3628 | groq:openai/gpt-oss-120b x2 |
| vd04 | done | 1 | 1/0/0 | no | yes | 6 | 3445 | groq:openai/gpt-oss-120b x2 |
| vd06 | done | 1 | 0/0/1 | no | yes | 53 | 12046 | groq:openai/gpt-oss-120b x1, openrouter:openrouter/free x4 |
| ma02 | done | 1 | 3/0/0 | no | no | 42 | 9563 | openrouter:openrouter/free x4 |
| ma04 | done | 1 | 1/0/0 | no | yes | 33 | 10267 | gemini:gemini-2.5-flash x1, groq:openai/gpt-oss-120b x3 |
| ma07 | done | 1 | 2/1/1 | no | no | 97 | 3223 | groq:openai/gpt-oss-120b x1, gemini:gemini-2.5-flash x1 |
| gd02 | done | 1 | 1/0/0 | no | yes | 143 | 9645 | groq:openai/gpt-oss-120b x4 |
| gd04 | failed | 0 | 0/0/0 | no | no | 181 | 2985 | groq:openai/gpt-oss-120b x2 |
| gd06 | done | 1 | 1/0/0 | no | yes | 7 | 3433 | groq:openai/gpt-oss-120b x2 |
| st02 | failed | 0 | 0/0/0 | no | no | 125 | 968 | groq:openai/gpt-oss-120b x1 |
| st03 | done | 2 | 2/0/0 | no | yes | 62 | 3906 | groq:openai/gpt-oss-120b x2 |
| u1 | done | 0 | 0/0/0 | yes | n/a | 5 | 2861 | groq:openai/gpt-oss-120b x2 |
| u2 | failed | 0 | 0/0/0 | no | n/a | 181 | 983 | groq:openai/gpt-oss-120b x1 |
| u3 | failed | 0 | 0/0/0 | no | n/a | 130 | 963 | groq:openai/gpt-oss-120b x1 |
| u4 | failed | 0 | 0/0/0 | no | n/a | 180 | 961 | groq:openai/gpt-oss-120b x1 |
<!-- /section:faithfulness -->

<!-- section:extraction -->
## Extraction accuracy

Run date: 2026-11-25

### Setup

- 5 papers, three fields each (N randomised, primary outcome, primary result) = 15 cells per model role. Labels were written by reading the papers (`eval/extraction_gold.json`).
- Scoring is automatic: N randomised = integer equals the label; primary outcome = every phrase group of the label is present in the extracted text; primary result = every labelled number appears in the extracted text. A cell scored correct can still be worded poorly, and a cell scored wrong may be partly right (the table below lists which).
- Each field group is extracted from 7 retrieved passages, not from the whole paper. 'Cited' = at least one valid chunk citation; 'flagged' = status `needs_review` (the number was not found in the cited passage, no valid citation, or low confidence).

### Results

| Model role | N randomised | Primary outcome | Primary result | All fields | Cells flagged for review | Tokens | Seconds |
|---|---|---|---|---|---|---|---|
| fast | 4/5 | 2/5 | 1/5 | 7/15 (47%) | 0/15 | 38569 | 235 |
| reasoning | 3/5 | 4/5 | 1/5 | 8/15 (53%) | 0/15 | 37218 | 227 |

### Per paper (correct = Y, wrong = n; the status is in brackets)

| Paper | Role | N randomised | Primary outcome | Primary result |
|---|---|---|---|---|
| PMC6937915 | fast | Y (extracted) | n (extracted) | Y (extracted) |
| PMC9012360 | fast | n (not_reported) | n (extracted) | n (not_reported) |
| PMC9591057 | fast | Y (extracted) | Y (extracted) | n (extracted) |
| PMC9455881 | fast | Y (extracted) | Y (extracted) | n (not_reported) |
| PMC9255731 | fast | Y (extracted) | n (extracted) | n (extracted) |
| PMC6937915 | reasoning | Y (extracted) | n (extracted) | Y (extracted) |
| PMC9012360 | reasoning | n (not_reported) | Y (extracted) | n (extracted) |
| PMC9591057 | reasoning | n (not_reported) | Y (extracted) | n (not_reported) |
| PMC9455881 | reasoning | Y (extracted) | Y (extracted) | n (extracted) |
| PMC9255731 | reasoning | Y (extracted) | Y (extracted) | n (extracted) |

### Wrong cells (extracted value vs label)

- [fast] PMC6937915 primary_outcome: got `Adequacy of uterine tone (UT) during caesarean delivery, defined as adequate UT throughout the CD from initiation of the oxytocin infusion to closure of the per` (extracted); label [['ed95', '95% effective dose'], ['uterine tone', 'uterotonic', 'adequate']]
- [fast] PMC9012360 n_randomised: got `None` (not_reported); label 2300
- [fast] PMC9012360 primary_outcome: got `Maternal HIV progression or death from any cause, defined as an increase in WHO HIV disease stage from that assessed at randomization.` (extracted); label [['hiv progression'], ['small-for-gestational', 'small for gestational', 'sga'], ['stunting']]
- [fast] PMC9012360 primary_result: got `None` (not_reported); label ['1.21', '0.97', '1.52']
- [fast] PMC9591057 primary_result: got `9 primary outcome malaria events overall, yielding a clinical malaria event IR of 0.04 events/PPY at risk` (extracted); label ['3.05', '1.36']
- [fast] PMC9455881 primary_result: got `None` (not_reported); label ['0.96', '0.66', '1.40']
- [fast] PMC9255731 primary_outcome: got `door‑to‑needle time ≤60 minutes` (extracted); label [['door-to-needle', 'dnt'], ['60']]
- [fast] PMC9255731 primary_result: got `odds ratio, 1.66; 95% confidence interval (CI), 1.31 to 2.11; P = 0.007` (extracted); label ['82.0', '73.3', '1.77']
- [reasoning] PMC6937915 primary_outcome: got `Adequacy of uterine tone (UT) during the cesarean delivery, defined as adequate UT throughout the CD from initiation of the oxytocin infusion to closure of the ` (extracted); label [['ed95', '95% effective dose'], ['uterine tone', 'uterotonic', 'adequate']]
- [reasoning] PMC9012360 n_randomised: got `None` (not_reported); label 2300
- [reasoning] PMC9012360 primary_result: got `RR 1.17, 95% CI 1.00 to 1.36, p = 0.04` (extracted); label ['1.21', '0.97', '1.52']
- [reasoning] PMC9591057 n_randomised: got `None` (not_reported); label 246
- [reasoning] PMC9591057 primary_result: got `None` (not_reported); label ['3.05', '1.36']
- [reasoning] PMC9455881 primary_result: got `88 of 599 (14.7%) infants` (extracted); label ['0.96', '0.66', '1.40']
- [reasoning] PMC9255731 primary_result: got `odds ratio, 1.66; 95% confidence interval (CI), 1.31 to 2.11; P = 0.007` (extracted); label ['82.0', '73.3', '1.77']
<!-- /section:extraction -->
