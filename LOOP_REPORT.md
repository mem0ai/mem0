# Betterment loop report

Base: `cae3d8c` (2026-11-30T16:35:22) · Head: `37dad10` (2026-11-30T16:42:40) · Passes recorded: 10

| metric | baseline | final | ratio (lower is better) |
|---|---|---|---|
| ensure_json | 0.098 | 0.109 | 0.90x |
| extract_json | 0.407 | 0.169 | 2.41x |
| normalize_bm25 | 0.059 | 0.071 | 0.83x |
| normalize_facts | 0.26 | 0.259 | 1.00x |
| parse_messages200 | 27.121 | 14.762 | 1.84x |
| remove_code_blocks | 0.82 | 0.279 | 2.94x |
| remove_entities50 | 182.01 | 128.487 | 1.42x |
| sanitize_cypher | 2.973 | 1.842 | 1.61x |
| score_and_rank1k | 254.439 | 243.637 | 1.04x |

## Pass log

- `cae3d8c` baseline — tests: ok
- `cae3d8c` stable sigmoid in normalize_bm25 — tests: ok
- `671a550` partial selection in score_and_rank — tests: ok
- `7f14ffc` list-join in parse_messages — tests: ok
- `0c15151` single-pass translate in sanitize_relationship_for_cypher — tests: FAILED
- `ba010f9` fix sanitize test expectation (space unmapped) — tests: ok
- `4f5249a` storage indexes and batched message inserts — tests: ok
- `333a2b6` precompiled patterns and fast paths in LLM-output helpers — tests: ok
- `bf309ba` capped term count and partial-construction close — tests: ok
- `8266be9` invariant tests for hybrid scoring helpers — tests: ok
- `37dad10` format new hunks; wider suite at baseline parity — tests: ok
