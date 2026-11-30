"""Micro-benchmarks for the scoped betterment loop (scoring + memory utils).

Prints `name value` lines (us/op, best of 5).
"""
import sys
import timeit

sys.path.insert(0, ".")
from mem0.memory.utils import (  # noqa: E402
    ensure_json_instruction,
    extract_json,
    normalize_facts,
    parse_messages,
    remove_code_blocks,
    remove_spaces_from_entities,
    sanitize_relationship_for_cypher,
)
from mem0.utils.scoring import normalize_bm25, score_and_rank  # noqa: E402

MSGS = [
    {"role": "user" if i % 2 else "assistant", "content": f"message number {i} with some text"}
    for i in range(200)
]
RESULTS = [
    {"id": str(i), "score": (i % 97) / 97.0, "payload": {"data": f"memory {i}"}}
    for i in range(1000)
]
BM25 = {str(i): (i % 53) / 53.0 for i in range(0, 1000, 3)}
ENTS = [
    {"source": "John Smith", "relationship": "works at (main) office!", "destination": "New York"}
    for _ in range(50)
]

CASES = [
    ("parse_messages200", "parse_messages(MSGS)", 2000),
    ("score_and_rank1k", "score_and_rank(RESULTS, BM25, {}, 0.1, 10)", 2000),
    ("normalize_bm25", "normalize_bm25(8.5, 7.0, 0.6)", 200000),
    ("sanitize_cypher", "sanitize_relationship_for_cypher('works at (main) office!')", 20000),
    ("remove_entities50", "remove_spaces_from_entities([dict(e) for e in ENTS])", 2000),
    ("remove_code_blocks", "remove_code_blocks('```json\\n{\"a\": 1}\\n```')", 50000),
    ("extract_json", "extract_json('prefix {\"facts\": [\"x\"]} suffix')", 50000),
    ("ensure_json", "ensure_json_instruction('You extract facts.', 'Input: hello')", 50000),
    ("normalize_facts", "normalize_facts(FACTS)", 50000),
]
GLOBALS = {
    "parse_messages": parse_messages,
    "score_and_rank": score_and_rank,
    "normalize_bm25": normalize_bm25,
    "sanitize_relationship_for_cypher": sanitize_relationship_for_cypher,
    "remove_spaces_from_entities": remove_spaces_from_entities,
    "remove_code_blocks": remove_code_blocks,
    "extract_json": extract_json,
    "ensure_json_instruction": ensure_json_instruction,
    "normalize_facts": normalize_facts,
    "MSGS": MSGS,
    "RESULTS": RESULTS,
    "BM25": BM25,
    "ENTS": ENTS,
    "FACTS": ["a fact", {"fact": "another"}, {"text": "third"}, 42],
}


def main() -> None:
    for name, stmt, number in CASES:
        best = min(timeit.repeat(stmt, globals=GLOBALS, number=number, repeat=5))
        print(f"{name} {best / number * 1e6:.3f}")


if __name__ == "__main__":
    main()
