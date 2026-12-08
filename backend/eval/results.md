# Evaluation

<!-- section:performance -->
## Performance, 2026-12-07 (branch `perf`)

All numbers were measured on one Windows laptop (CPU shared with other jobs), talking to a remote Neon database and free-tier LLM providers, so wall-clock figures include network time and provider variance. Every "n" below is stated; the samples are small.

### 1. Memory: peak RSS while ingesting one 6-page PDF (`.scratch/a.pdf`)

Script: parse (PyMuPDF) -> chunk -> embed with fastembed, no database writes; peak RSS sampled every 10 ms with psutil in a fresh process, 3 runs each.

| | Before | After |
|---|---|---|
| Peak RSS (MB), 3 runs | 705, 706, 705 | 503, 504, 500 |
| Embedding step time (s), 22 chunks | 2.7 | 2.3 |

Where the memory goes (before): 62 MB after imports, 229 MB after parsing (peak 350), 370 MB with the embedding model loaded, 705 MB at the end of embedding. The embedding activations at batch size 16 cost ~335 MB; at batch size 4 they cost ~135 MB and the step is not slower (batch 16: 1.7 s, 4: 1.5 s in an isolated test; 1: 2.6 s, so 4 is the sweet spot). Change: `EMBEDDING_BATCH_SIZE` default 16 -> 4. No feature is lost.

What did not improve: parsing still adds ~165 MB. Almost all of it is PyMuPDF 2.1's table finder, which loads an ONNX layout model on first use (`find_tables` +150 MB on the first page). Turning that layout model off (`pymupdf._layout_enabled = False`) takes parsing from 5.8 s / 217 MB to 0.6 s / 67 MB but then no tables are found in this PDF (3 -> 0), so it was rejected. `pymupdf.TOOLS.store_shrink` gave no measurable change. The Docker figure (~750 MB) was not re-measured; expect a similar ~200 MB reduction.

### 2. Answer latency and cost (`ask` flow, 10 questions from `eval/gold.jsonl`: ox01 ox03 ox04 vd02 vd03 vd04 vd06 ma02 ma04 ma07)

Changes: (a) the agent runs `search_evidence` on a fresh question before its first model call and hands the passages over as the first tool result (one model round trip fewer; skipped for follow-up questions; `AGENT_PREFETCH=false` turns it off); (b) a hybrid search runs its dense and lexical queries concurrently on two connections and sets the HNSW options in one statement instead of two; (c) query embeddings are cached (256 entries; only helps repeated text, e.g. the corrective round); (d) 8 instead of 30 candidates per ranker before fusion (see Retrieval).

**Measurement A, controlled A/B of the pre-search, first variant (passages handed over as a synthetic tool call)** (reasoning chain pinned to Groq gpt-oss-120b with Groq 20b and Gemini fallbacks, questions interleaved off/on in alternating order, 60 s between runs so the 8,000 tokens/minute limit does not distort timing). Rows are the 7 questions where both variants completed (of 10, 3 questions failed in one or both variants because of provider errors; completed 7/10 without and 8/10 with the pre-search):

| Median of 7 paired questions | Pre-search off | Pre-search on |
|---|---|---|
| Latency, whole `ask` incl. verifier (s) | 5.2 | 3.6 |
| Time to first answer text (s) | 4.4 | 2.7 |
| Tokens per question (in + out, all calls) | 3666 | 3239 |
| Model calls per question | 3 | 2 |

Per question latency off -> on: ox01 7.5 -> 3.4, ox03 6.7 -> 7.5, ox04 3.6 -> 2.9, vd04 4.1 -> 3.4, vd02 5.2 -> 3.6, vd03 3.8 -> 5.4, ma07 9.0 -> 12.2. Five of seven got faster, two got slower; on ma07 the model ignored the supplied passages and made 5 tool calls (15,238 tokens vs 3,666), so the saving is a typical case, not a guarantee. With n=7 and provider jitter of 1 to 3 s, the direction (one round trip fewer: median 3 -> 2 calls) is reliable, the exact size is not.

**Measurement B, original method on default routing** (before: whole run before any change; after: same 10 questions after changes (a) to (c) but before the prompt note that tells the model the question was already searched; the free OpenRouter model is first in the default chain and its 50-requests/day cap ran out during the 'after' run, so questions ma02 to ma07 fell through to other providers and failed with 'all providers unavailable'):

| | Before (n=10 done) | After (n=7 done of 10) |
|---|---|---|
| Median latency (s) | 9.6 | 8.1 |
| Median tokens per question | 6072 | 4800 |
| Median model calls | 5 | 4 |

This pair is confounded by provider quota (which model answered differs) and should be read only as consistent with A, not as a measured speed-up.

**Measurement C, retrieval step alone** (`retrieval.search`, hybrid, top_k 6, the 10 questions x 2 repetitions, 4 interleaved blocks, n=20 per block, query-embedding cache cleared): sequential (previous behaviour) median 1546 and 1721 ms; concurrent (new) 1024 and 1046 ms, i.e. about 35% lower per search. The agent does one to several searches per question.

**Measurement A2, final variant** (passages handed over as plain text in the user turn, because Gemini rejects tool calls it did not sign; same pinned chain and interleaving). Only 2 clean pairs finished before Groq's per-minute limit made the rest of the run wait minutes per question and I stopped it: ox01 4.5 s -> 2.4 s, 4,432 -> 2,620 tokens, 3 -> 2 model calls; ox04 103.6 s (a 100 s rate-limit wait is included) -> 2.8 s, 3,769 -> 2,867 tokens, 3 -> 2 calls. These agree with A on calls and tokens, but n=2 is an anecdote, not a statistic; the final variant is the one that ships and the 7-pair figures above are for its predecessor.

**End-to-end check of the retrieval default** through `retrieval.search(top_k=10)` (uses depth 10): original 29/30 Recall@5, 30/30 Recall@10, MRR 0.726; paraphrase 16/20, 19/20, 0.453. Before: 27/30, 28/30, 0.721 and 16/20, 18/20, 0.469.

Other robustness findings made along the way (fixed on this branch): Gemini 2.5 Flash answers HTTP 400 ('missing thought_signature') to any conversation that contains a tool call it did not sign. Because that 400 does not open a circuit breaker, the client believed Gemini was usable and did not wait out Groq's rate limit; runs then failed in seconds with 'All LLM providers failed (bad_request)'. This was the main reason for the earlier incomplete faithfulness runs besides quota. The router now parks Gemini for 60 s after that specific 400 so the wait logic sees a cool-down.

Not done: parallel tool execution (the tools share one SQLAlchemy session, which is not thread safe; most questions use one tool call per step anyway) and skipping the verifier (it is the point of the citation check; it already makes one batched call for up to 10 claims).
<!-- /section:performance -->

<!-- section:retrieval -->
## Retrieval, rerun 2026-12-07 (after the performance changes)

Run date: 2026-12-07

### Setup

- Corpus: 5 open-access randomised-controlled-trial papers (PDF, imported through the app's own Europe PMC import), 174 chunks (13 figure, 30 table, 131 text).
- Question sets: **original** (30 questions, `eval/gold.jsonl`, written from the papers' text so they share its vocabulary) and **paraphrase** (20 questions, `eval/gold_paraphrase.jsonl`, same answer locations asked in different words, e.g. 'uterotonic drip rates', 'labour-inducing hormone', 'unusually big newborns' instead of the paper's terms).
- A retrieved chunk is a hit when it is from the expected document and its page range overlaps an expected page. Metrics use the top 10: recall@k = share of questions with a hit in the top k; MRR = mean of 1/rank of the first hit (0 if none in the top 10).
- Embeddings: `BAAI/bge-small-en-v1.5` (384-d, fastembed ONNX, CPU); chunks of ~300 words, 50-word overlap, contextual header prepended before embedding.
- Hybrid = pgvector cosine (HNSW) + Postgres full-text scored with Okapi BM25 computed in SQL, 30 candidates per ranker, fused with Reciprocal Rank Fusion (k=60) unless a row says otherwise. Fusion variants are computed from the same two candidate lists, so their latency is dense + BM25 query time. The rerank row reranks the top 15 fused candidates (30 passages exceed Voyage's free-tier limit of 10K tokens/minute; the free tier also allows 3 requests/minute, so those queries were paced at one per ~25 s).

### Original set (30 questions)

| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |
|---|---|---|---|---|
| Postgres full-text (ts_rank_cd, OR query) | 0.83 (25/30) | 0.93 (28/30) | 0.608 | 357 |
| Postgres full-text (BM25 computed in SQL) | 1.00 (30/30) | 1.00 (30/30) | 0.784 | 382 |
| BM25 (in-process Okapi, reference) | 1.00 (30/30) | 1.00 (30/30) | 0.836 | 0 |
| Dense only (bge-small, pgvector HNSW) | 0.87 (26/30) | 0.87 (26/30) | 0.665 | 345 |
| Hybrid RRF (dense + BM25, k=60) | 0.90 (27/30) | 0.93 (28/30) | 0.721 | 842 |
| Hybrid weighted RRF, BM25 x2 | 0.90 (27/30) | 0.93 (28/30) | 0.725 | 842 |
| Hybrid weighted RRF, dense x2 | 0.90 (27/30) | 0.93 (28/30) | 0.713 | 842 |
| Hybrid rank-normalised linear | 0.90 (27/30) | 0.97 (29/30) | 0.716 | 842 |
| Hybrid rank-normalised linear, BM25 x2 | 0.93 (28/30) | 1.00 (30/30) | 0.732 | 842 |
| Hybrid RRF, 8 candidates per ranker (current default) | 0.97 (29/30) | 1.00 (30/30) | 0.735 | 842 |

### Paraphrase set (20 questions)

| Configuration | Recall@5 | Recall@10 | MRR@10 | Median latency (ms) |
|---|---|---|---|---|
| Postgres full-text (ts_rank_cd, OR query) | 0.65 (13/20) | 0.70 (14/20) | 0.360 | 358 |
| Postgres full-text (BM25 computed in SQL) | 0.55 (11/20) | 0.75 (15/20) | 0.315 | 380 |
| BM25 (in-process Okapi, reference) | 0.55 (11/20) | 0.65 (13/20) | 0.300 | 0 |
| Dense only (bge-small, pgvector HNSW) | 0.95 (19/20) | 0.95 (19/20) | 0.595 | 348 |
| Hybrid RRF (dense + BM25, k=60) | 0.80 (16/20) | 0.90 (18/20) | 0.469 | 801 |
| Hybrid weighted RRF, BM25 x2 | 0.80 (16/20) | 0.85 (17/20) | 0.425 | 801 |
| Hybrid weighted RRF, dense x2 | 0.85 (17/20) | 0.90 (18/20) | 0.498 | 801 |
| Hybrid rank-normalised linear | 0.80 (16/20) | 0.90 (18/20) | 0.458 | 801 |
| Hybrid rank-normalised linear, BM25 x2 | 0.80 (16/20) | 0.80 (16/20) | 0.421 | 801 |
| Hybrid RRF, 8 candidates per ranker (current default) | 0.80 (16/20) | 0.95 (19/20) | 0.489 | 801 |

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
- [original] Hybrid RRF, 8 candidates per ranker (current default): ma02@7
- [paraphrase] Postgres full-text (ts_rank_cd, OR query): pox02@>10, pox03@>10, pox06@>10, pvd04@>10, pma04@>10, pma07@7, pgd04@>10
- [paraphrase] Postgres full-text (BM25 computed in SQL): pox02@>10, pox06@>10, pvd01@7, pvd04@6, pma03@6, pma04@>10, pgd04@>10, pst02@6, pst03@>10
- [paraphrase] BM25 (in-process Okapi, reference): pox02@>10, pox03@6, pox06@>10, pvd04@>10, pvd06@>10, pma04@>10, pgd01@7, pgd04@>10, pst03@>10
- [paraphrase] Dense only (bge-small, pgvector HNSW): pox02@>10
- [paraphrase] Hybrid RRF (dense + BM25, k=60): pox02@>10, pma04@>10, pgd04@8, pst03@6
- [paraphrase] Hybrid weighted RRF, BM25 x2: pox02@>10, pma04@>10, pgd04@8, pst03@>10
- [paraphrase] Hybrid weighted RRF, dense x2: pox02@>10, pma04@>10, pgd04@8
- [paraphrase] Hybrid rank-normalised linear: pox02@>10, pma04@>10, pgd04@8, pst03@7
- [paraphrase] Hybrid rank-normalised linear, BM25 x2: pox02@>10, pma04@>10, pgd04@>10, pst03@>10
- [paraphrase] Hybrid RRF, 8 candidates per ranker (current default): pox02@>10, pox03@7, pvd06@7, pgd04@6

Latency is wall-clock per query from a laptop to a remote Neon database (network round trips dominate the database-backed rows; the Python BM25 row is in-process). It is not a production latency figure.

Memory (process RSS, MB): 92 before loading models, 270 after loading the embedding model and embedding one query. The local cross-encoder reranker needed ~2.2 GB RSS when it was measured earlier and is not part of this run; no rerank row was run (no VOYAGE_API_KEY or --no-voyage).
<!-- /section:retrieval -->

<!-- section:faithfulness -->
## Answer faithfulness, rerun 2026-12-08 (after the performance changes; complete run)

Run date: 2026-12-08

### Setup

- 15 answerable questions from `eval/gold.jsonl` (about three per paper) and 4 questions the corpus cannot answer (warfarin dosing, dapagliflozin, influenza vaccine, CBT for insomnia). Each question runs the full agent: tool loop on the `reasoning` role (Groq gpt-oss-120b, falling back to Gemini 2.5 Flash and OpenRouter on rate limits), then the citation verifier on the `fast` role and, when more than 30% of claims are unsupported, one corrective round.
- 'Supported' is the verifier's judgement of each cited claim against the text of the chunk it cites. The verifier is a model (gpt-oss-20b), so these figures are model-judged, not human-labelled. 'Cites an expected page' is a separate, label-based check: the answer cites at least one chunk whose pages overlap the gold pages.
- Calls served per model (role:provider:model; a call falls through to the next provider when the first is rate limited): fast:gemini:gemini-2.5-flash-lite x2, fast:groq:openai/gpt-oss-20b x11, reasoning:gemini:gemini-2.5-flash x8, reasoning:groq:openai/gpt-oss-120b x2, reasoning:groq:openai/gpt-oss-20b x43.

### Results

| Metric | Value |
|---|---|
| Answerable questions completed | 93% (14/15) |
| Cited claims judged supported | 75% (15/20) |
| Cited claims judged supported or partially supported | 90% (18/20) |
| Cited claims judged unsupported | 10% (2/20) |
| Answerable answers with at least one citation | 93% (13/14) |
| Answerable answers citing an expected gold page | 64% (9/14) |
| False refusals on answerable questions | 7% (1/14) |
| Correct refusals on unanswerable questions | 75% (3/4) |
| Unanswerable questions that produced a citation | 0% (0/4) |
| Answers that needed a corrective round | 0% (0/14) |
| Median latency per question | 14.4 s |
| Median tokens per question (input + output, all calls) | 7880 |
| Median agent steps / tool calls | 2 / 2 |
| Time spent waiting out provider rate limits (total) | 585 s |

Latency includes waiting for provider rate limits and the verifier, and runs from a laptop over the public internet. Cited claims checked: 20 (verifier returned no verdict for 0); uncited factual-looking sentences: 10.

### Per question

| Id | Status | Cites | Supported/partial/unsupported | Refused | Cites gold page | Latency (s) | Tokens | Reasoning calls served by |
|---|---|---|---|---|---|---|---|---|
| ox01 | done | 1 | 1/0/0 | no | yes | 5 | 2632 | groq:openai/gpt-oss-120b x1 |
| ox03 | done | 2 | 1/1/0 | no | yes | 11 | 5960 | gemini:gemini-2.5-flash x1, groq:openai/gpt-oss-20b x1 |
| ox04 | done | 1 | 0/1/0 | no | yes | 3 | 2904 | groq:openai/gpt-oss-20b x1 |
| vd02 | done | 1 | 1/0/0 | no | yes | 3 | 2731 | groq:openai/gpt-oss-20b x1 |
| vd03 | done | 2 | 1/0/0 | no | yes | 3 | 2599 | gemini:gemini-2.5-flash x1 |
| vd04 | done | 1 | 2/0/0 | no | yes | 15 | 8043 | gemini:gemini-2.5-flash x1, groq:openai/gpt-oss-20b x2 |
| vd06 | done | 0 | 0/0/0 | yes | no | 139 | 16268 | groq:openai/gpt-oss-20b x6 |
| ma02 | done | 1 | 1/0/0 | no | no | 38 | 16476 | gemini:gemini-2.5-flash x1, groq:openai/gpt-oss-20b x4 |
| ma04 | failed | 0 | 0/0/0 | no | no | 88 | 14599 | groq:openai/gpt-oss-20b x5 |
| ma07 | done | 1 | 1/0/0 | no | no | 33 | 13061 | groq:openai/gpt-oss-20b x4 |
| gd02 | done | 2 | 3/1/2 | no | yes | 40 | 10314 | groq:openai/gpt-oss-20b x3, gemini:gemini-2.5-flash x1 |
| gd04 | done | 1 | 1/0/0 | no | no | 5 | 5773 | groq:openai/gpt-oss-120b x1, groq:openai/gpt-oss-20b x1 |
| gd06 | done | 1 | 1/0/0 | no | yes | 5 | 4263 | groq:openai/gpt-oss-20b x2 |
| st02 | done | 1 | 1/0/0 | no | no | 34 | 11561 | groq:openai/gpt-oss-20b x3, gemini:gemini-2.5-flash x1 |
| st03 | done | 1 | 1/0/0 | no | yes | 3 | 2936 | groq:openai/gpt-oss-20b x1 |
| u1 | done | 0 | 0/0/0 | yes | n/a | 133 | 7880 | gemini:gemini-2.5-flash x1, groq:openai/gpt-oss-20b x2 |
| u2 | failed | 0 | 0/0/0 | no | n/a | 126 | 5030 | groq:openai/gpt-oss-20b x2 |
| u3 | done | 0 | 0/0/0 | yes | n/a | 42 | 8188 | gemini:gemini-2.5-flash x1, groq:openai/gpt-oss-20b x2 |
| u4 | done | 0 | 0/0/0 | yes | n/a | 14 | 8052 | groq:openai/gpt-oss-20b x3 |
Run conditions (differences from the 2026-11-25 run): questions paced 20 s apart, agent timeout raised from the app's 180 s to 600 s so rate-limit waits do not fail a question, and the code of branch `perf` (pre-search before the first model call, 8 candidates per ranker, Gemini parked when it rejects foreign tool calls so the other providers' cool-downs are waited out). OpenRouter's free cap (50/day) was already used up, so reasoning calls were served by Groq gpt-oss-20b (43 calls), Gemini 2.5 Flash (8) and gpt-oss-120b (2). All 19 questions were asked; nothing was cut off. Two questions failed (ma04 on the answerable side, u2 among the unanswerable ones): both ended with 'All LLM providers failed' after the agent's own retries and waits, i.e. provider limits, not a wrong answer.

How to read the changes against the 2026-11-25 run: completion rose from 7/15 to 14/15, but the earlier run's 7 completed questions were the easy ones (ox01 to vd06), so the quality figures are not paired. On those same first 7 questions the earlier run had 7/7 answers citing a gold page and 0 refusals; now 6/7 cite a gold page and vd06 ('What daily dose of vitamin D3 was given, and until when?') is a false refusal after 6 agent steps and 16,268 tokens. Across all 14 completed answers only 9 cite an expected gold page (64%; the earlier 13-question run A had 85%): the 5 misses are the vd06 refusal (no citation) and ma02, ma07, gd04 and st02, which all cite the right paper but a page outside the gold pages (ma02 p.8 vs gold 1; ma07 p.9-10 vs 2; gd04 p.2 vs 9 and 12; st02 p.6-7 vs 1 and 4; whether those pages also contain the answer was not checked by hand). We did not isolate whether the shallower retrieval or the pre-search contributed to this; with 14 answers, one question is 7 points and the two runs used different provider mixes, so treat 64% vs 85% as a possible regression to investigate, not a measured one. Median tokens per question went up (7,880 vs 3,517) because the completed set now includes the hard multi-search questions (ma02 16,476; vd06 16,268; ma07 13,061); the median is not comparable with the earlier 7-question median.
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

<!-- section:retrieval_2026_11_25 -->
## Retrieval, run of 2026-11-25 (before the performance changes; kept for comparison)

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
<!-- /section:retrieval_2026_11_25 -->

<!-- section:faithfulness_2026_11_25 -->
## Answer faithfulness, run of 2026-11-25 (before the performance changes; kept for comparison)

Run date: 2026-11-25

### Setup

- 15 answerable questions from `eval/gold.jsonl` (about three per paper) and 4 questions the corpus cannot answer (warfarin dosing, dapagliflozin, influenza vaccine, CBT for insomnia). Each question runs the full agent: tool loop on the `reasoning` role (Groq gpt-oss-120b, falling back to Gemini 2.5 Flash and OpenRouter on rate limits), then the citation verifier on the `fast` role and, when more than 30% of claims are unsupported, one corrective round.
- 'Supported' is the verifier's judgement of each cited claim against the text of the chunk it cites. The verifier is a model (gpt-oss-20b), so these figures are model-judged, not human-labelled. 'Cites an expected page' is a separate, label-based check: the answer cites at least one chunk whose pages overlap the gold pages.
- Calls served per model (role:provider:model; a call falls through to the next provider when the first is rate limited): fast:groq:openai/gpt-oss-20b x7, reasoning:groq:openai/gpt-oss-120b x5, reasoning:groq:openai/gpt-oss-20b x26.

### Results

| Metric | Value |
|---|---|
| Answerable questions completed | 47% (7/15) |
| Cited claims judged supported | 50% (4/8) |
| Cited claims judged supported or partially supported | 62% (5/8) |
| Cited claims judged unsupported | 38% (3/8) |
| Answerable answers with at least one citation | 100% (7/7) |
| Answerable answers citing an expected gold page | 100% (7/7) |
| False refusals on answerable questions | 0% (0/7) |
| Correct refusals on unanswerable questions | 0% (0/4) |
| Unanswerable questions that produced a citation | 0% (0/4) |
| Answers that needed a corrective round | 0% (0/7) |
| Median latency per question | 55.3 s |
| Median tokens per question (input + output, all calls) | 3517 |
| Median agent steps / tool calls | 2 / 1 |
| Time spent waiting out provider rate limits (total) | 2405 s |

Latency includes waiting for provider rate limits and the verifier, and runs from a laptop over the public internet. Cited claims checked: 8 (verifier returned no verdict for 0); uncited factual-looking sentences: 3.

### Per question

| Id | Status | Cites | Supported/partial/unsupported | Refused | Cites gold page | Latency (s) | Tokens | Reasoning calls served by |
|---|---|---|---|---|---|---|---|---|
| ox01 | done | 1 | 1/0/0 | no | yes | 6 | 3305 | groq:openai/gpt-oss-20b x2 |
| ox03 | done | 2 | 0/0/2 | no | yes | 70 | 6279 | groq:openai/gpt-oss-20b x3 |
| ox04 | done | 1 | 0/1/0 | no | yes | 60 | 5093 | groq:openai/gpt-oss-20b x3 |
| vd02 | done | 1 | 1/0/0 | no | yes | 4 | 3376 | groq:openai/gpt-oss-20b x2 |
| vd03 | done | 1 | 1/0/0 | no | yes | 125 | 3517 | groq:openai/gpt-oss-120b x1, groq:openai/gpt-oss-20b x1 |
| vd04 | done | 1 | 1/0/0 | no | yes | 3 | 3289 | groq:openai/gpt-oss-20b x2 |
| vd06 | done | 1 | 0/0/1 | no | yes | 55 | 14860 | groq:openai/gpt-oss-20b x7 |
| ma02 | failed | 0 | 0/0/0 | no | no | 181 | 960 | groq:openai/gpt-oss-20b x1 |
| ma04 | failed | 0 | 0/0/0 | no | no | 181 | 960 | groq:openai/gpt-oss-120b x1 |
| ma07 | failed | 0 | 0/0/0 | no | no | 181 | 968 | groq:openai/gpt-oss-20b x1 |
| gd02 | failed | 0 | 0/0/0 | no | no | 181 | 953 | groq:openai/gpt-oss-20b x1 |
| gd04 | failed | 0 | 0/0/0 | no | no | 180 | 962 | groq:openai/gpt-oss-120b x1 |
| gd06 | failed | 0 | 0/0/0 | no | no | 180 | 940 | groq:openai/gpt-oss-20b x1 |
| st02 | failed | 0 | 0/0/0 | no | no | 180 | 970 | groq:openai/gpt-oss-120b x1 |
| st03 | failed | 0 | 0/0/0 | no | no | 180 | 0 |  |
| u1 | failed | 0 | 0/0/0 | no | n/a | 180 | 951 | groq:openai/gpt-oss-20b x1 |
| u2 | failed | 0 | 0/0/0 | no | n/a | 181 | 0 |  |
| u3 | failed | 0 | 0/0/0 | no | n/a | 181 | 947 | groq:openai/gpt-oss-20b x1 |
| u4 | failed | 0 | 0/0/0 | no | n/a | 180 | 964 | groq:openai/gpt-oss-120b x1 |
<!-- /section:faithfulness_2026_11_25 -->

## Reading these numbers honestly

**Retrieval**
- Small benchmarks: 30 original and 20 paraphrase questions over 5 papers (174 chunks). One question is 3.3 / 5 points of recall, so differences of one or two questions are noise.
- The original questions share vocabulary with the papers, which favours lexical methods (BM25 is 30/30 at recall@5 there). On the paraphrase set the picture reverses: BM25 falls to 11/20 and dense-only retrieval is best at recall@5 (19/20). Hybrid RRF sits in between (16/20) because the lexical arm adds noise when the question uses different words. The two sets were written by the same person who knew the answer pages; the paraphrases were not tuned against any retrieval method.
- Weighted RRF and rank-normalised fusion did not help consistently: BM25-heavy weights help the original set slightly and hurt the paraphrase set, dense-heavy weights do the opposite, and every difference is within one to three questions. The default stays plain RRF (k=60). No fusion weight is tuned to these 50 questions.
- Voyage `rerank-2.5` over the top 15 fused candidates raises MRR@10 clearly on both sets (original 0.72 -> 0.81, paraphrase 0.47 -> 0.82) and fixes ranking on paraphrased questions, but recall@5 gains are small (+1 and +2 questions). The latency column for that row is dominated by retry waits on Voyage's free tier (3 requests/minute, 10K tokens/minute: the first calls took 0.7 to 1.5 s, later ones waited for the rate limit), so it is not a measure of the API. Because of those limits reranking stays off by default (`RERANK_ENABLED=false`); `RERANK_BACKEND=auto` uses Voyage when `VOYAGE_API_KEY` is set and a request asks for `rerank: true`. With a paid Voyage account it is a cheap way to improve ranking. The local cross-encoder (2.2 GB RSS) was not re-run.
- Voyage candidates were limited to 15 because 30 passages exceed the free tier's token limit; the earlier local cross-encoder run used 30.
- Update 2026-12-07 (branch `perf`): the default fusion is still plain RRF with k=60 and equal weights, but each ranker's list is now cut to its top 8 (top_k when larger) before fusion instead of 30. This was chosen from a sweep over list depths 5 to 50 and RRF k 10 to 60 on cached rankings, deciding on the original set and checking the paraphrase set. Depth 5 to 12 beat depth 30 on the original set (Recall@5 29/30 vs 27/30, MRR 0.726 to 0.744 vs 0.721) and did not clearly hurt the paraphrase set (Recall@5 15 to 16/20 vs 16/20; Recall@10 19 vs 18; MRR 0.441 to 0.508 vs 0.469). The gain is two questions on one set and none on the other, so it is within noise; it is kept because it moves in the same direction at every shallow depth tried, costs nothing, and the shorter fused pool is cheaper to fetch. Re-ranking still uses 30 candidates. Other things tried on the same cached rankings and not adopted: RRF k (10, 30 or 60 gave the same result within one question), BM25 weight 0.5 to 2 (trades one set for the other, as before), embedding the query without the bge instruction prefix (worse: 26/30 and 0.634 on the original set), mixing both query embeddings (no gain). The end-to-end check through `retrieval.search(top_k=10)` (which uses depth 10) gave 29/30 and 0.726 on the original set and 16/20 and 0.453 on the paraphrase set.

**Faithfulness**
- Model-judged: the verifier (gpt-oss-20b, falling back to Gemini Flash-Lite / OpenRouter) decides what counts as supported; it was not checked against human labels. Treat the supported share as an upper bound on correctness. 'Cites an expected page' is label-based and independent of the verifier.
- 15 answerable and 4 unanswerable questions is a small sample; one question is 5 to 7 points.
- The run depends on free-tier providers: Groq allows 8,000 tokens/minute on gpt-oss-120b, Gemini 2.5 Flash's free quota was exhausted during the evaluation day, and OpenRouter's free router picks whichever free model is available. Latency therefore includes waiting out rate limits and varies between runs; token counts for streamed Gemini calls are estimates (about 4 characters per token) because its compatibility endpoint does not report streamed usage.
- Two complete runs exist, and they differ mostly because of provider quotas, not because of the code. Run A (healthy quotas, after fixing full-width citation brackets `【c:id】` that gpt-oss writes, interrupted-stream retries and empty-final-step recovery): 13/15 answerable questions completed, 100% of the answers cited, 85% cited an expected gold page, 70% of 20 cited claims judged supported (85% supported or partial), 0 false refusals, 1 of 4 unanswerable questions refused correctly and the other 3 timed out while waiting for rate limits, median 12.9 s and about 3,700 tokens per question. Run B (the table above, run later the same day after the quotas were used up by repeated evaluation: Groq answered 429 with Retry-After of 5 to 10 minutes, Gemini 2.5 Flash's daily quota and OpenRouter's 50-requests/day free cap were exhausted): only 7/15 answerable questions completed within the 180 s limit and 0/4 unanswerable ones finished, with 2,405 s spent waiting. Run B's per-answer quality is consistent with run A (all completed answers cited, all cited a gold page) but its completion rate and unsupported-claim share (3 of 8) are not a reliable estimate; the sample of checked claims is tiny.
- Hand check 2026-12-08 of the `perf` run's lower 'cites an expected page' share (9/14 vs 85% in run A). Of the 5 misses, three (ma02, ma07, st02) are correct answers whose quoted passages are on pages the gold labels do not list (a baseline table, a results section, the trial-characteristics section), so the labels are incomplete rather than the answers wrong. gd04 cited the right paper but answered overall drug treatment instead of the metformin/insulin split. vd06 was a false refusal by the fallback gpt-oss-20b after six searches. Retrieval is not the cause: for vd06 and gd04 the gold page ranks first at both candidate depth 8 and the old depth 30. Re-asking both live with the pre-search on, vd06 was answered correctly (3,000 IU daily until 1 year postpartum, gold page cited) and gd04 answered from its gold pages; with the pre-search off, vd06 failed on a provider error and gd04 answered from its gold pages. The drop is therefore attributed to which free model answered, not to the code change; n is tiny.
- Treat the completion rate as a statement about free-tier capacity: the agent needs roughly 3,000 to 5,000 tokens per question on Groq's 8,000 tokens/minute limit, so a burst of questions is rate limited. A paid tier on any one provider removes this.
- After the evaluation, routing was changed (big roles OpenRouter first, small roles Groq first, a per-model circuit breaker, a one-hour breaker for OpenRouter's daily cap). The final check on one question found every provider rate limited at that moment, so the new routing could be confirmed to fall through cleanly (each 429 recorded, breakers opened) but not to complete an answer; the configured OpenRouter model (`nvidia/nemotron-3-ultra-550b-a55b:free`, which lists tool support in OpenRouter's model list) could not be tested with a real tool call because of the daily cap.

**Extraction**
- 5 papers x 3 fields per role. The labels are strict: the primary-outcome label for the oxytocin paper requires the words ED95 and uterine tone, the Kenyan malaria paper's primary-result label expects the two incidence-rate ratios rather than the overall incidence, and so on. Several 'wrong' cells are partly right (see the list); several are plainly wrong (a different analysis' numbers, or `not_reported` for a number that is in the paper).
- The numeric grounding check flagged none of the wrong cells, because the numbers they contain do appear in the cited passages (a different analysis, subgroup or outcome). The `needs_review` flag therefore does not replace reading the cited passage; that is why every cell carries its citation and quote.
- Two runs of the `fast` role on the same inputs gave different cells (providers behind the fallback chain differ and temperature 0 is not deterministic across them); the table reports the last run. An experiment that added the abstract passage to each field group's context did not improve the score (7/15 and 8/15 before and after, within run-to-run variation) and was reverted.
- N randomised is read as participants (the cluster trials randomised hospitals; the label is the number of patients or women).
