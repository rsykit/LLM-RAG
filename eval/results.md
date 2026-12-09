# Evaluation results

Model: `gpt-4o-mini` · Embeddings: `text-embedding-3-small` · Questions: 30

**Router accuracy: 100%**

| Configuration | SQL accuracy | Precision@k | Faithfulness | Answered (answerable Qs) | Correct refusals |
|---|---|---|---|---|---|
| 1. Baseline (similarity search, plain prompt) | 93% | 86% | 100% | 92% | 80% |
| 2. + MMR (diverse results) | 93% | 74% | 100% | 92% | 80% |
| 3. + Portuguese query + metadata filters | 93% | 81% | 100% | 88% | 100% |
| 4. + Grounded prompt (cite / refuse) | 93% | 78% | 100% | 88% | 100% |

SQL is generated once and shared by all configurations, so SQL accuracy is the same in every row.
