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

## Reading these numbers honestly

**Retrieval**
- Small benchmarks: 30 original and 20 paraphrase questions over 5 papers (174 chunks). One question is 3.3 / 5 points of recall, so differences of one or two questions are noise.
- The original questions share vocabulary with the papers, which favours lexical methods (BM25 is 30/30 at recall@5 there). On the paraphrase set the picture reverses: BM25 falls to 11/20 and dense-only retrieval is best at recall@5 (19/20). Hybrid RRF sits in between (16/20) because the lexical arm adds noise when the question uses different words. The two sets were written by the same person who knew the answer pages; the paraphrases were not tuned against any retrieval method.
- Weighted RRF and rank-normalised fusion did not help consistently: BM25-heavy weights help the original set slightly and hurt the paraphrase set, dense-heavy weights do the opposite, and every difference is within one to three questions. The default stays plain RRF (k=60). No fusion weight is tuned to these 50 questions.
- Voyage `rerank-2.5` over the top 15 fused candidates raises MRR@10 clearly on both sets (original 0.72 -> 0.81, paraphrase 0.47 -> 0.82) and fixes ranking on paraphrased questions, but recall@5 gains are small (+1 and +2 questions). The latency column for that row is dominated by retry waits on Voyage's free tier (3 requests/minute, 10K tokens/minute: the first calls took 0.7 to 1.5 s, later ones waited for the rate limit), so it is not a measure of the API. Because of those limits reranking stays off by default (`RERANK_ENABLED=false`); `RERANK_BACKEND=auto` uses Voyage when `VOYAGE_API_KEY` is set and a request asks for `rerank: true`. With a paid Voyage account it is a cheap way to improve ranking. The local cross-encoder (2.2 GB RSS) was not re-run.
- Voyage candidates were limited to 15 because 30 passages exceed the free tier's token limit; the earlier local cross-encoder run used 30.

**Faithfulness**
- Model-judged: the verifier (gpt-oss-20b, falling back to Gemini Flash-Lite / OpenRouter) decides what counts as supported; it was not checked against human labels. Treat the supported share as an upper bound on correctness. 'Cites an expected page' is label-based and independent of the verifier.
- 15 answerable and 4 unanswerable questions is a small sample; one question is 5 to 7 points.
- The run depends on free-tier providers: Groq allows 8,000 tokens/minute on gpt-oss-120b, Gemini 2.5 Flash's free quota was exhausted during the evaluation day, and OpenRouter's free router picks whichever free model is available. Latency therefore includes waiting out rate limits and varies between runs; token counts for streamed Gemini calls are estimates (about 4 characters per token) because its compatibility endpoint does not report streamed usage.
- Two complete runs exist, and they differ mostly because of provider quotas, not because of the code. Run A (healthy quotas, after fixing full-width citation brackets `【c:id】` that gpt-oss writes, interrupted-stream retries and empty-final-step recovery): 13/15 answerable questions completed, 100% of the answers cited, 85% cited an expected gold page, 70% of 20 cited claims judged supported (85% supported or partial), 0 false refusals, 1 of 4 unanswerable questions refused correctly and the other 3 timed out while waiting for rate limits, median 12.9 s and about 3,700 tokens per question. Run B (the table above, run later the same day after the quotas were used up by repeated evaluation: Groq answered 429 with Retry-After of 5 to 10 minutes, Gemini 2.5 Flash's daily quota and OpenRouter's 50-requests/day free cap were exhausted): only 7/15 answerable questions completed within the 180 s limit and 0/4 unanswerable ones finished, with 2,405 s spent waiting. Run B's per-answer quality is consistent with run A (all completed answers cited, all cited a gold page) but its completion rate and unsupported-claim share (3 of 8) are not a reliable estimate; the sample of checked claims is tiny.
- Treat the completion rate as a statement about free-tier capacity: the agent needs roughly 3,000 to 5,000 tokens per question on Groq's 8,000 tokens/minute limit, so a burst of questions is rate limited. A paid tier on any one provider removes this.
- After the evaluation, routing was changed (big roles OpenRouter first, small roles Groq first, a per-model circuit breaker, a one-hour breaker for OpenRouter's daily cap). The final check on one question found every provider rate limited at that moment, so the new routing could be confirmed to fall through cleanly (each 429 recorded, breakers opened) but not to complete an answer; the configured OpenRouter model (`nvidia/nemotron-3-ultra-550b-a55b:free`, which lists tool support in OpenRouter's model list) could not be tested with a real tool call because of the daily cap.

**Extraction**
- 5 papers x 3 fields per role. The labels are strict: the primary-outcome label for the oxytocin paper requires the words ED95 and uterine tone, the Kenyan malaria paper's primary-result label expects the two incidence-rate ratios rather than the overall incidence, and so on. Several 'wrong' cells are partly right (see the list); several are plainly wrong (a different analysis' numbers, or `not_reported` for a number that is in the paper).
- The numeric grounding check flagged none of the wrong cells, because the numbers they contain do appear in the cited passages (a different analysis, subgroup or outcome). The `needs_review` flag therefore does not replace reading the cited passage; that is why every cell carries its citation and quote.
- Two runs of the `fast` role on the same inputs gave different cells (providers behind the fallback chain differ and temperature 0 is not deterministic across them); the table reports the last run. An experiment that added the abstract passage to each field group's context did not improve the score (7/15 and 8/15 before and after, within run-to-run variation) and was reverted.
- N randomised is read as participants (the cluster trials randomised hospitals; the label is the number of patients or women).
