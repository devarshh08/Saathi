# Retrieval benchmark (cards)

Run 2026-12-24T02:59:50, index built 2026-12-16T14:21:48.533Z (23 cards, 667 passages), embedding model embeddinggemma. Queries: `eval/retrieval.json`, 64 on-topic (47 English, 12 Hinglish, 5 Hindi) and 10 off-topic. Each query was embedded once (74 embeddings) and scored under every strategy. Default thresholds: card 0.36, secondCardWithin 0.05, passage 0.45.

## Ranking quality (on-topic queries, card ranking)

HR@1: top card relevant. R@3: share of relevant cards in the top 3. MRR: 1 / rank of the first relevant card. nDCG@3: graded (2 = best card, 1 = also useful).

| strategy | HR@1 | R@3 | MRR | nDCG@3 |
|---|---|---|---|---|
| dense | 0.781 | 0.740 | 0.854 | 0.749 |
| bm25 | 0.406 | 0.349 | 0.506 | 0.358 |
| tfidf | 0.312 | 0.341 | 0.445 | 0.330 |
| weighted | 0.766 | 0.786 | 0.859 | 0.785 |
| rrf | 0.766 | 0.747 | 0.843 | 0.740 |

### By language: MRR

| strategy | English (n=47) | Hinglish (n=12) | Hindi (n=5) |
|---|---|---|---|
| dense | 0.853 | 0.795 | 1.000 |
| bm25 | 0.615 | 0.292 | 0.000 |
| tfidf | 0.521 | 0.333 | 0.000 |
| weighted | 0.866 | 0.772 | 1.000 |
| rrf | 0.845 | 0.771 | 1.000 |

### By language: nDCG@3

| strategy | English (n=47) | Hinglish (n=12) | Hindi (n=5) |
|---|---|---|---|
| dense | 0.751 | 0.643 | 0.990 |
| bm25 | 0.421 | 0.263 | 0.000 |
| tfidf | 0.375 | 0.293 | 0.000 |
| weighted | 0.789 | 0.683 | 0.990 |
| rrf | 0.728 | 0.683 | 0.990 |

### By language: HR@1

| strategy | English (n=47) | Hinglish (n=12) | Hindi (n=5) |
|---|---|---|---|
| dense | 0.766 | 0.750 | 1.000 |
| bm25 | 0.489 | 0.250 | 0.000 |
| tfidf | 0.340 | 0.333 | 0.000 |
| weighted | 0.766 | 0.667 | 1.000 |
| rrf | 0.766 | 0.667 | 1.000 |

### Difference from 'weighted' (paired bootstrap, 10000 resamples of the on-topic queries)

An interval that contains 0 means the difference is not clear on this set.

| strategy | dHR@1 [95% CI] | dMRR [95% CI] | dnDCG@3 [95% CI] | MRR better/worse queries |
|---|---|---|---|---|
| dense | +0.016 [-0.047, +0.078] | -0.005 [-0.044, +0.035] | -0.036 [-0.077, +0.004] | 4/9 |
| bm25 | -0.359 [-0.500, -0.219] | -0.352 [-0.466, -0.240] | -0.427 [-0.534, -0.320] | 4/36 |
| tfidf | -0.453 [-0.609, -0.297] | -0.414 [-0.527, -0.300] | -0.455 [-0.564, -0.344] | 5/43 |
| rrf | +0.000 [-0.078, +0.078] | -0.015 [-0.077, +0.044] | -0.045 [-0.112, +0.015] | 4/8 |

## Threshold behaviour of retrieve() with the default thresholds

card precision: correct cards / cards returned over all queries. coverage: on-topic queries with at least one relevant card. best card first: the first card returned is the grade-2 card. false triggers: off-topic queries that get any card. gate: what the thresholds are compared with ('cos' for strategies whose own scores are not cosine-scaled).

| strategy | gate | card precision | coverage | best card first | no card (on-topic) | false triggers | false triggers, 4+ words (n=8) | cards / on-topic query |
|---|---|---|---|---|---|---|---|---|
| dense | score | 96% | 34% | 31% | 66% | 0% | 0% | 0.36 |
| bm25 | cos | 94% | 27% | 25% | 73% | 0% | 0% | 0.28 |
| tfidf | cos | 94% | 27% | 23% | 73% | 0% | 0% | 0.28 |
| weighted | score | 88% | 55% | 48% | 42% | 0% | 0% | 0.64 |
| rrf | cos | 96% | 34% | 33% | 66% | 0% | 0% | 0.36 |

## Card-threshold sweep for 'weighted' (secondCardWithin 0.05)

J = coverage - false-trigger rate (Youden's J); ties go to higher precision, then the threshold nearest the current one.

| card threshold | precision | coverage | best card first | false triggers | false triggers 4+ words | J |
|---|---|---|---|---|---|---|
| 0.30 | 79% | 67% | 59% | 10% | 12% | 0.572 |
| 0.31 | 80% | 64% | 56% | 10% | 12% | 0.541 |
| 0.32 (best J) | 83% | 64% | 56% | 0% | 0% | 0.641 |
| 0.33 | 86% | 62% | 55% | 0% | 0% | 0.625 |
| 0.34 | 85% | 62% | 55% | 0% | 0% | 0.625 |
| 0.35 | 85% | 59% | 53% | 0% | 0% | 0.594 |
| 0.36 (current) | 88% | 55% | 48% | 0% | 0% | 0.547 |
| 0.37 | 89% | 52% | 47% | 0% | 0% | 0.516 |
| 0.38 | 89% | 47% | 44% | 0% | 0% | 0.469 |
| 0.39 | 93% | 42% | 41% | 0% | 0% | 0.422 |
| 0.40 | 96% | 34% | 34% | 0% | 0% | 0.344 |
| 0.41 | 95% | 30% | 30% | 0% | 0% | 0.297 |
| 0.42 | 95% | 27% | 27% | 0% | 0% | 0.266 |
| 0.43 | 100% | 25% | 25% | 0% | 0% | 0.250 |
| 0.44 | 100% | 22% | 22% | 0% | 0% | 0.219 |
| 0.45 | 100% | 17% | 17% | 0% | 0% | 0.172 |

Best trade-off: card threshold 0.32 (J 0.641, coverage 64%, false triggers 0%, precision 83%); current 0.36 has J 0.547. Highest off-topic top-card score: 0.3198, so the best-J threshold clears it by 0.0002 and the current one by 0.0402.

### Operating points (each strategy at its own best card threshold)

The default 0.36 was calibrated for 'weighted', whose scores include a keyword bonus of up to +0.08, so 'dense' is also swept (0.20 to 0.45; full table in results.json) to compare the two fairly.

| operating point | precision | coverage | false triggers | J | coverage English (n=47) | coverage Hinglish (n=12) | coverage Hindi (n=5) |
|---|---|---|---|---|---|---|---|
| weighted @ 0.36 (current) | 88% | 55% | 0% | 0.547 | 57% | 33% | 80% |
| weighted @ 0.32 (best J) | 83% | 64% | 0% | 0.641 | 70% | 33% | 80% |
| dense @ 0.32 (best J) | 82% | 55% | 0% | 0.547 | 60% | 25% | 80% |

Top card score under 'weighted': on-topic minimum 0.201, 10th percentile 0.233, median 0.384. Off-topic: none-09 0.320, none-01 0.282, none-10 0.256, none-08 0.229, none-06 0.212, none-04 0.197, none-02 0.194, none-07 0.140, none-03 0.135, none-05 0.063.

## Caveats

- Small set: 64 on-topic and 10 off-topic queries. One off-topic query is 10 points of false-trigger rate; one on-topic query is 1.6 points of coverage.
- Queries and labels were written by an AI from the card texts (and reviewed by a second AI), so they are closer to the cards than real messages and scores are likely optimistic. Grade-1 labels are judgement calls.
- Cards only: manual passages and the passage threshold are not evaluated.
- Single messages: the app joins short and medium messages with the previous turn before searching.
- The keyword tokenizer only reads Latin letters, so 'bm25' and 'tfidf' cannot match Devanagari Hindi at all.
- The default thresholds were calibrated for cosine-scaled scores; for 'bm25', 'tfidf' and 'rrf' they are applied to cosine similarity (the retriever default), so their threshold rows mostly reflect the dense gate.
