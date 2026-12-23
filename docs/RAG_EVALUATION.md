# RAG evaluation

The versioned benchmark lives at
`backend/tickets/evaluation_data/support_questions.jsonl`, with its expected
source passages in `gold_passages.json`. It currently has 52
support cases spanning direct questions, paraphrases, exact identifiers and
versions, category mistakes, multi-policy answers, misleading near matches,
outdated/conflicting guidance, and questions the knowledge base cannot answer.

Run retrieval-only evaluation from `backend/`:

```powershell
python manage.py evaluate_rag
```

To include Ollama generation and measure answer support, escalation accuracy,
citation correctness, and generation latency:

```powershell
python manage.py evaluate_rag --with-agent
```

The report is JSON so it can be stored as a CI artifact and compared before
changing thresholds, chunk sizes, routing, fusion, or reranking. Retrieval
reports recall at 3, 5, 10, and 20, returned-chunk precision, correct empty
results for unanswerable cases, and latency. Agent evaluation adds answer
support, correct escalation, citation correctness, and response time.

`baseline_static.json` reproduces the keyword fallback at fixed point `06c99ed`
(`--legacy-static`). Its low precision and 10% unanswerable-ticket escalation accuracy are
the reason it must remain development-only rather than silently masking an
index or embedding outage.

`expected_sources` values are matched case-insensitively against result IDs,
titles, document names, section names, and stable chunk identifiers. Replace
the starter identifiers with the stable source names from the production
knowledge base before using the scores as a release gate.
