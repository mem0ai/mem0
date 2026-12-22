import pytest

from mem0.utils.scoring import (
    ENTITY_BOOST_WEIGHT,
    get_bm25_params,
    normalize_bm25,
    score_and_rank,
)


class TestGetBm25Params:
    def test_short_query(self):
        midpoint, steepness = get_bm25_params("hello world", lemmatized="hello world")
        assert midpoint == 5.0
        assert steepness == 0.7

    def test_medium_query(self):
        midpoint, steepness = get_bm25_params("x", lemmatized="one two three four five")
        assert midpoint == 7.0
        assert steepness == 0.6

    def test_long_query(self):
        words = " ".join(f"word{i}" for i in range(20))
        midpoint, steepness = get_bm25_params("x", lemmatized=words)
        assert midpoint == 12.0
        assert steepness == 0.5

    def test_empty_lemmatized(self):
        midpoint, steepness = get_bm25_params("test", lemmatized="")
        # Empty string -> 1 term -> short query params
        assert midpoint == 5.0


class TestNormalizeBm25:
    def test_at_midpoint(self):
        score = normalize_bm25(5.0, 5.0, 0.7)
        assert abs(score - 0.5) < 0.01  # Should be ~0.5 at midpoint

    def test_high_score(self):
        score = normalize_bm25(20.0, 5.0, 0.7)
        assert score > 0.99  # Well above midpoint

    def test_low_score(self):
        score = normalize_bm25(0.0, 5.0, 0.7)
        assert score < 0.05  # Well below midpoint

    def test_range(self):
        for raw in [0, 1, 5, 10, 20, 50]:
            score = normalize_bm25(float(raw), 5.0, 0.7)
            assert 0.0 <= score <= 1.0


class TestScoreAndRank:
    def test_semantic_only(self):
        candidates = {
            "a": {"semantic_score": 0.9, "bm25_score": 0.0, "payload": {"data": "mem a"}},
            "b": {"semantic_score": 0.5, "bm25_score": 0.0, "payload": {"data": "mem b"}},
        }
        scored = score_and_rank(candidates, {}, has_bm25=False, threshold=0.1, top_k=10)
        assert len(scored) == 2
        # With no BM25/entity, max_possible=1.0, so scores stay the same
        assert scored[0]["score"] == pytest.approx(0.9)
        assert scored[1]["score"] == pytest.approx(0.5)

    def test_semantic_plus_bm25(self):
        candidates = {
            "a": {"semantic_score": 0.8, "bm25_score": 0.3, "payload": {"data": "mem a"}},
            "b": {"semantic_score": 0.6, "bm25_score": 0.9, "payload": {"data": "mem b"}},
        }
        scored = score_and_rank(candidates, {}, has_bm25=True, threshold=0.1, top_k=10)
        # max_possible = 2.0 (semantic + bm25)
        # a: (0.8 + 0.3) / 2.0 = 0.55
        # b: (0.6 + 0.9) / 2.0 = 0.75
        assert scored[0]["id"] == "b"  # b should rank higher due to BM25
        assert scored[0]["score"] == pytest.approx(0.75)
        assert scored[1]["id"] == "a"
        assert scored[1]["score"] == pytest.approx(0.55)

    def test_all_three_signals(self):
        candidates = {"a": {"semantic_score": 0.8, "bm25_score": 0.6, "payload": {"data": "mem a"}}}
        entity = {"a": 0.3}
        scored = score_and_rank(candidates, entity, has_bm25=True, threshold=0.1, top_k=10)
        # max_possible = 2.5
        expected = (0.8 + 0.6 + 0.3) / 2.5
        assert scored[0]["score"] == pytest.approx(expected)

    def test_threshold_accepts_any_individual_signal(self):
        candidates = {
            "a": {"semantic_score": 0.05, "bm25_score": 0.99, "payload": {"data": "mem a"}},
            "b": {"semantic_score": 0.5, "bm25_score": 0.0, "payload": {"data": "mem b"}},
            "c": {"semantic_score": None, "bm25_score": 0.0, "payload": {"data": "mem c"}},
            "d": {"semantic_score": 0.05, "bm25_score": 0.09, "payload": {"data": "mem d"}},
        }
        entity = {"c": 0.1, "d": 0.09}
        scored = score_and_rank(candidates, entity, has_bm25=True, threshold=0.1, top_k=10)
        assert [hit["id"] for hit in scored] == ["a", "b", "c"]

    def test_top_k_limit(self):
        candidates = {str(i): {"semantic_score": 0.5, "bm25_score": 0.0, "payload": {}} for i in range(20)}
        scored = score_and_rank(candidates, {}, has_bm25=False, threshold=0.1, top_k=5)
        assert len(scored) == 5

    def test_adaptive_divisor_semantic_only(self):
        candidates = {"a": {"semantic_score": 0.8, "bm25_score": 0.0, "payload": {}}}
        scored = score_and_rank(candidates, {}, has_bm25=False, threshold=0.1, top_k=10)
        # max_possible = 1.0 (no bm25, no entity)
        assert scored[0]["score"] == pytest.approx(0.8)

    def test_adaptive_divisor_semantic_plus_entity(self):
        candidates = {"a": {"semantic_score": 0.8, "bm25_score": 0.0, "payload": {}}}
        entity = {"a": 0.3}
        scored = score_and_rank(candidates, entity, has_bm25=False, threshold=0.1, top_k=10)
        # max_possible = 1.5 (semantic + entity)
        expected = (0.8 + 0.3) / 1.5
        assert scored[0]["score"] == pytest.approx(expected)

    def test_empty_results(self):
        scored = score_and_rank({}, {}, has_bm25=False, threshold=0.1, top_k=10)
        assert scored == []

    def test_none_score_treated_as_zero(self):
        """Defensive: score=None must not crash on None < threshold comparison."""
        candidates = {"a": {"semantic_score": None, "bm25_score": 0.0, "payload": {"data": "mem a"}}}
        # Should not raise TypeError; None score is treated as 0.0 and filtered out
        scored = score_and_rank(candidates, {}, has_bm25=False, threshold=0.1, top_k=10)
        assert scored == []

    @pytest.mark.parametrize(
        ("bm25_score", "entity_boosts", "expected_score"),
        [(0.8, {}, 0.4), (0.0, {"a": 0.5}, 1 / 3)],
    )
    def test_negative_similarity_preserves_independent_signal(self, bm25_score, entity_boosts, expected_score):
        candidates = {"a": {"semantic_score": -1.0, "bm25_score": bm25_score, "payload": {"data": "memory"}}}
        scored = score_and_rank(
            candidates, entity_boosts, has_bm25=bool(bm25_score), threshold=0.1, top_k=1, explain=True
        )
        assert scored[0]["score"] == pytest.approx(expected_score)
        details = scored[0]["score_details"]
        assert details["semantic_score"] == -1.0
        assert details["raw_score"] == pytest.approx(bm25_score + entity_boosts.get("a", 0.0))
        assert details["final_score"] == scored[0]["score"]

    def test_negative_similarity_alone_fails_even_at_zero_threshold(self):
        candidates = {"a": {"semantic_score": -1.0, "bm25_score": 0.0, "payload": {"data": "memory"}}}
        assert score_and_rank(candidates, {}, has_bm25=False, threshold=0.0, top_k=1) == []

    def test_score_clamped_to_1(self):
        candidates = {"a": {"semantic_score": 1.0, "bm25_score": 1.0, "payload": {}}}
        entity = {"a": 0.5}
        scored = score_and_rank(candidates, entity, has_bm25=True, threshold=0.1, top_k=10)
        assert scored[0]["score"] <= 1.0

    def test_explain_includes_score_details(self):
        candidates = {"a": {"semantic_score": 0.8, "bm25_score": 0.6, "payload": {"data": "mem a"}}}
        entity = {"a": 0.3}
        scored = score_and_rank(candidates, entity, has_bm25=True, threshold=0.1, top_k=10, explain=True)

        details = scored[0]["score_details"]
        assert details == {
            "semantic_score": 0.8,
            "bm25_score": 0.6,
            "entity_boost": 0.3,
            "raw_score": pytest.approx(1.7),
            "max_possible_score": 2.5,
            "final_score": pytest.approx(0.68),
            "threshold": 0.1,
        }

    def test_score_details_are_omitted_by_default(self):
        candidates = {"a": {"semantic_score": 0.8, "bm25_score": 0.0, "payload": {"data": "mem a"}}}
        scored = score_and_rank(candidates, {}, has_bm25=False, threshold=0.1, top_k=10)
        assert "score_details" not in scored[0]


class TestEntityBoostWeight:
    def test_weight_value(self):
        assert ENTITY_BOOST_WEIGHT == 0.5
