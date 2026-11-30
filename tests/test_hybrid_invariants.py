"""Invariant tests for the hybrid-scoring and message-helper hot paths.

Deterministic (seeded) checks that optimizations preserve the exact
public contracts: ordering, ranges, idempotence, and round-trips.
"""
import random

import pytest

from mem0.memory.utils import (
    parse_messages,
    remove_code_blocks,
    sanitize_relationship_for_cypher,
)
from mem0.utils.scoring import get_bm25_params, normalize_bm25, score_and_rank

_rng = random.Random(20261130)


def test_normalize_bm25_monotonic_and_bounded():
    previous = -1.0
    for raw in range(-5000, 5001, 250):
        value = normalize_bm25(float(raw), 7.0, 0.6)
        assert 0.0 <= value <= 1.0
        assert value >= previous
        previous = value


def test_score_and_rank_matches_full_sort_reference():
    results = [
        {"id": str(i), "score": _rng.random(), "payload": {"i": i}} for i in range(300)
    ]
    bm25 = {str(i): _rng.random() for i in range(0, 300, 2)}
    entity = {str(i): _rng.random() / 2 for i in range(0, 300, 5)}
    expected = score_and_rank(results, bm25, entity, threshold=0.05, top_k=300)
    got = score_and_rank(results, bm25, entity, threshold=0.05, top_k=7)
    assert [r["id"] for r in got] == [r["id"] for r in expected[:7]]
    scores = [r["score"] for r in expected]
    assert scores == sorted(scores, reverse=True)


def test_sanitize_idempotent():
    samples = [
        "works at (main) office!",
        "a...b…c。d",
        "x/y\\z|w&v=u",
        "__already__underscored__",
        "plain",
        "",
    ]
    for text in samples:
        once = sanitize_relationship_for_cypher(text)
        assert sanitize_relationship_for_cypher(once) == once


def test_parse_messages_skips_unknown_roles_and_none():
    messages = [
        {"role": "system", "content": "s"},
        {"role": "tool", "content": "ignored"},
        {"role": "user", "content": None},
        {"role": "assistant", "tool_calls": [{"id": "1"}]},
        {"role": "user", "content": "u"},
    ]
    assert parse_messages(messages) == "system: s\nuser: u\n"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("plain text", "plain text"),
        ("```json\n{\"a\": 1}\n```", '{"a": 1}'),
        ("<think>hidden</think>shown", "shown"),
        ("  padded  ", "padded"),
    ],
)
def test_remove_code_blocks_cases(raw, expected):
    assert remove_code_blocks(raw) == expected


def test_bm25_params_buckets_at_boundaries():
    def words(n):
        return " ".join("w" for _ in range(n))

    assert get_bm25_params("q", lemmatized=words(3)) == (5.0, 0.7)
    assert get_bm25_params("q", lemmatized=words(4)) == (7.0, 0.6)
    assert get_bm25_params("q", lemmatized=words(9)) == (9.0, 0.5)
    assert get_bm25_params("q", lemmatized=words(15)) == (10.0, 0.5)
    assert get_bm25_params("q", lemmatized=words(5000)) == (12.0, 0.5)
