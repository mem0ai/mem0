import pytest

from mem0.reranker.llm_reranker import LLMReranker


class TestExtractScore:
    @pytest.fixture
    def reranker(self, mock_llm):
        return LLMReranker({"provider": "openai"})

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("0.85", 0.85),
            ("0.0", 0.0),
            ("1.0", 1.0),
            ("The score is 0.72.", 0.72),
            ("Score: 0.9 out of 1.0", 0.9),
        ],
    )
    def test_valid_scores(self, reranker, text, expected):
        assert reranker._extract_score(text) == expected

    def test_no_score_returns_fallback(self, reranker):
        assert reranker._extract_score("no numbers here") == 0.5

    def test_clamps_to_1(self, reranker):
        assert reranker._extract_score("1.0") == 1.0

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("2.0", 1.0),
            ("5", 1.0),
            ("10", 1.0),
            ("-0.3", 0.0),
            ("-2", 0.0),
        ],
    )
    def test_out_of_range_scores_are_clamped(self, reranker, text, expected):
        assert reranker._extract_score(text) == expected

    def test_decimal_score_preferred_over_leading_integer(self, reranker):
        # A distractor integer before the score must not be picked up.
        assert reranker._extract_score("Confidence 100%. Relevance: 0.1") == 0.1


class TestRerank:
    def test_empty_documents(self, mock_llm):
        reranker = LLMReranker({"provider": "openai"})
        result = reranker.rerank("query", [])
        assert result == []

    def test_documents_sorted_by_score_descending(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = ["0.3", "0.9", "0.6"]

        reranker = LLMReranker({"provider": "openai"})
        docs = [
            {"memory": "low relevance"},
            {"memory": "high relevance"},
            {"memory": "mid relevance"},
        ]

        result = reranker.rerank("test query", docs)

        assert len(result) == 3
        assert result[0]["rerank_score"] == 0.9
        assert result[1]["rerank_score"] == 0.6
        assert result[2]["rerank_score"] == 0.3

    def test_top_k_limits_results(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = ["0.9", "0.5", "0.1"]

        reranker = LLMReranker({"provider": "openai"})
        docs = [{"memory": f"doc{i}"} for i in range(3)]

        result = reranker.rerank("query", docs, top_k=2)
        assert len(result) == 2

    def test_config_top_k_used_when_arg_not_provided(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = ["0.9", "0.5", "0.1"]

        reranker = LLMReranker({"provider": "openai", "top_k": 1})
        docs = [{"memory": f"doc{i}"} for i in range(3)]

        result = reranker.rerank("query", docs)
        assert len(result) == 1

    def test_text_field_extraction(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.return_value = "0.8"

        reranker = LLMReranker({"provider": "openai"})
        reranker.rerank("query", [{"text": "some text"}])

        user_msg = mock_llm_instance.generate_response.call_args[1]["messages"][1]["content"]
        assert "some text" in user_msg

    def test_content_field_extraction(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.return_value = "0.8"

        reranker = LLMReranker({"provider": "openai"})
        reranker.rerank("query", [{"content": "some content"}])

        user_msg = mock_llm_instance.generate_response.call_args[1]["messages"][1]["content"]
        assert "some content" in user_msg

    def test_fallback_score_on_llm_error(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = RuntimeError("API error")

        reranker = LLMReranker({"provider": "openai"})
        result = reranker.rerank("query", [{"memory": "doc"}])

        assert len(result) == 1
        assert result[0]["rerank_score"] == 0.5

    def test_custom_scoring_prompt(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.return_value = "0.7"

        custom_prompt = "Rate relevance on a scale of 0.0 to 1.0."
        reranker = LLMReranker({"provider": "openai", "scoring_prompt": custom_prompt})
        reranker.rerank("my query", [{"memory": "my doc"}])

        messages = mock_llm_instance.generate_response.call_args[1]["messages"]
        assert messages[0]["content"] == custom_prompt
        assert "my query" in messages[1]["content"]
        assert "my doc" in messages[1]["content"]

    def test_original_doc_not_mutated(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.return_value = "0.8"

        reranker = LLMReranker({"provider": "openai"})
        original_doc = {"memory": "test", "id": "123"}
        result = reranker.rerank("query", [original_doc])

        assert "rerank_score" not in original_doc
        assert "rerank_score" in result[0]


class TestBatchRerank:
    def test_batch_scoring_scores_all_docs_in_single_call(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.return_value = (
            '{"scores": [{"id": 0, "score": 0.2}, {"id": 1, "score": 0.95}, {"id": 2, "score": 0.6}]}'
        )

        reranker = LLMReranker({"provider": "openai", "batch_scoring": True})
        docs = [
            {"memory": "low relevance"},
            {"memory": "high relevance"},
            {"memory": "mid relevance"},
        ]

        result = reranker.rerank("test query", docs, top_k=2)

        assert mock_llm_instance.generate_response.call_count == 1
        call_kwargs = mock_llm_instance.generate_response.call_args[1]
        assert call_kwargs["response_format"] == {"type": "json_object"}
        assert len(result) == 2
        assert [d["memory"] for d in result] == ["high relevance", "mid relevance"]
        assert [d["rerank_score"] for d in result] == [0.95, 0.6]
        assert all("rerank_score" not in d for d in docs)

    def test_batch_scoring_chunks_by_batch_size(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = [
            '{"scores": [{"id": 0, "score": 0.1}, {"id": 1, "score": 0.8}]}',
            '{"scores": [{"id": 0, "score": 0.4}, {"id": 1, "score": 0.9}]}',
            '{"scores": [{"id": 0, "score": 0.6}]}',
        ]

        reranker = LLMReranker({"provider": "openai", "batch_scoring": True, "batch_size": 2})
        docs = [{"memory": f"doc-{i}"} for i in range(5)]

        result = reranker.rerank("query", docs)

        assert mock_llm_instance.generate_response.call_count == 3
        assert [d["memory"] for d in result] == ["doc-3", "doc-1", "doc-4", "doc-2", "doc-0"]

    def test_batch_scoring_falls_back_on_malformed_json(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = [
            "not valid json at all",
            "0.25",
            "0.85",
        ]

        reranker = LLMReranker({"provider": "openai", "batch_scoring": True})
        docs = [{"memory": "first"}, {"memory": "second"}]

        result = reranker.rerank("query", docs)

        assert mock_llm_instance.generate_response.call_count == 3
        assert result[0]["memory"] == "second"
        assert result[0]["rerank_score"] == 0.85
        assert result[1]["rerank_score"] == 0.25

    def test_batch_scoring_rescores_missing_ids_individually(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = [
            '{"scores": [{"id": 0, "score": 0.3}, {"id": 2, "score": 0.9}]}',
            "0.75",
        ]

        reranker = LLMReranker({"provider": "openai", "batch_scoring": True})
        docs = [{"memory": "doc0"}, {"memory": "doc1-omitted"}, {"memory": "doc2"}]

        result = reranker.rerank("query", docs)

        assert mock_llm_instance.generate_response.call_count == 2
        assert [(d["memory"], d["rerank_score"]) for d in result] == [
            ("doc2", 0.9),
            ("doc1-omitted", 0.75),
            ("doc0", 0.3),
        ]

    def test_batch_scoring_clamps_and_handles_fenced_json_and_non_finite(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = [
            '```json\n{"scores": [{"id": "0", "score": 2.5}, {"id": 1, "score": -0.4}, {"id": 2, "score": "NaN"}]}\n```',
            "0.42",
        ]

        reranker = LLMReranker({"provider": "openai", "batch_scoring": True})
        docs = [{"memory": "high"}, {"memory": "low"}, {"memory": "nan-fallback"}]

        result = reranker.rerank("query", docs)

        assert mock_llm_instance.generate_response.call_count == 2
        assert [(d["memory"], d["rerank_score"]) for d in result] == [
            ("high", 1.0),
            ("nan-fallback", 0.42),
            ("low", 0.0),
        ]

    def test_custom_scoring_prompt_keeps_single_doc_mode(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.side_effect = ["0.4", "0.9"]

        reranker = LLMReranker(
            {"provider": "openai", "batch_scoring": True, "scoring_prompt": "Custom prompt"}
        )
        result = reranker.rerank("query", [{"memory": "a"}, {"memory": "b"}])

        assert mock_llm_instance.generate_response.call_count == 2
        assert result[0]["memory"] == "b"

    def test_single_document_uses_single_doc_mode_even_with_batch_scoring(self, mock_llm):
        _, mock_llm_instance = mock_llm
        mock_llm_instance.generate_response.return_value = "0.7"

        reranker = LLMReranker({"provider": "openai", "batch_scoring": True})
        result = reranker.rerank("query", [{"memory": "only one"}])

        assert mock_llm_instance.generate_response.call_count == 1
        assert "response_format" not in mock_llm_instance.generate_response.call_args[1]
        assert result[0]["rerank_score"] == 0.7
