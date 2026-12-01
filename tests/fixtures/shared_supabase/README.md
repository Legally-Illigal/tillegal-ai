# Portable shared-Supabase regressions

These fixtures contain public legal evidence and code-owned projections only. No provider response envelopes, credentials, runtime logs, or local workspace paths are included.

- `judge_case3.json`: the complete validated Judge input from Case 3, plus the previously measured whole-request count (8,203 tokens) and SHA-256 of its serialized user message. Preserving this input avoids changing the evidence or invalidating the recorded count. The count includes system/schema overhead; it is not a fresh offline token estimate. The offline provider-boundary test checks rejection at 8,000 and admission at 10,240 without network calls.
- `reported_validity.json`: only citation identifiers, native metadata, and the temporal fields consumed by API projection from the two successful live runs. Missing trusted proofs remain null; legal validity must stay unknown.
- `exact_lookup_corpus.json`: the two public source candidates numbered 103/2026/QD-UBND (original Vietnamese spelling retained in JSON) and the available structure, blocks, nodes, and chunks. Both candidates are needed to retain source-ambiguity coverage. Sparse/dense indexes, postings, unrelated documents, and raw document bodies are excluded. Original public source metadata is retained because Retrieval validates and propagates it.

Full live evidence remains local and is deliberately excluded from version control. Fixtures exercise application logic; they do not represent a new live run or independent legal proof.

`revision_case1.json` retains only the validated Summary, native Judge carrier and code-owned Verify report from live Case 1 (`multi-c8c3b301c1c74dec99b06e4eaaf52f24`). IDs/hashes are preserved for binding validation. Public legal metadata and semantic assessments are retained; provider wire envelopes, API keys and runtime logs are excluded. Offline mock Revision/reverification is not live acceptance or independent legal proof.
