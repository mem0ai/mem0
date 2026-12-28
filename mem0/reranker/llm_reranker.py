import json
import logging
import math
import re
from typing import Any, Dict, List, Union

from mem0.configs.rerankers.base import BaseRerankerConfig
from mem0.configs.rerankers.llm import LLMRerankerConfig
from mem0.memory.utils import extract_json, remove_code_blocks
from mem0.reranker.base import BaseReranker
from mem0.utils.factory import LlmFactory

logger = logging.getLogger(__name__)


class LLMReranker(BaseReranker):
    """LLM-based reranker implementation."""

    def __init__(self, config: Union[BaseRerankerConfig, LLMRerankerConfig, Dict]):
        """
        Initialize LLM reranker.

        Args:
            config: Configuration object with reranker parameters
        """
        # Convert to LLMRerankerConfig if needed
        if isinstance(config, dict):
            config = LLMRerankerConfig(**config)
        elif isinstance(config, BaseRerankerConfig) and not isinstance(config, LLMRerankerConfig):
            # Convert BaseRerankerConfig to LLMRerankerConfig with defaults
            config = LLMRerankerConfig(
                provider=getattr(config, 'provider', 'openai'),
                model=getattr(config, 'model', 'gpt-6-luna'),
                api_key=getattr(config, 'api_key', None),
                top_k=getattr(config, 'top_k', None),
                temperature=0.0,  # Default for reranking
                max_tokens=100,   # Default for reranking
            )

        self.config = config

        effective_max_tokens = self.config.max_tokens
        if self.config.batch_scoring:
            effective_max_tokens = max(effective_max_tokens, min(4096, self.config.batch_size * 24 + 64))

        # If a nested ``llm`` dict is provided (e.g. for non-OpenAI providers
        # like Ollama that need provider-specific fields such as
        # ``ollama_base_url``), use it to configure the LLM factory.
        if self.config.llm:
            nested = self.config.llm
            llm_provider = nested.get("provider", self.config.provider)
            llm_config: dict = dict(nested.get("config") or {})
            llm_config.setdefault("model", self.config.model)
            llm_config.setdefault("temperature", self.config.temperature)
            llm_config.setdefault("max_tokens", effective_max_tokens)
            if self.config.api_key:
                llm_config.setdefault("api_key", self.config.api_key)
        else:
            llm_provider = self.config.provider
            llm_config = {
                "model": self.config.model,
                "temperature": self.config.temperature,
                "max_tokens": effective_max_tokens,
            }
            if self.config.api_key:
                llm_config["api_key"] = self.config.api_key

        # Initialize LLM using the factory
        self.llm = LlmFactory.create(llm_provider, llm_config)

        # Honor custom scoring_prompt from config if provided
        custom_prompt = getattr(self.config, 'scoring_prompt', None)
        if custom_prompt:
            import warnings
            warnings.warn(
                "LLMRerankerConfig.scoring_prompt is deprecated and will be removed in a future version. "
                "The prompt is now used as the system message.",
                DeprecationWarning,
                stacklevel=2,
            )
            self._system_prompt = custom_prompt
        else:
            self._system_prompt = self._SYSTEM_PROMPT

    _SYSTEM_PROMPT = (
        "You are a relevance scoring assistant. "
        "Given a query and a document, score how relevant the document is to the query.\n\n"
        "Score the relevance on a scale from 0.0 to 1.0, where:\n"
        "- 1.0 = Perfectly relevant and directly answers the query\n"
        "- 0.8-0.9 = Highly relevant with good information\n"
        "- 0.6-0.7 = Moderately relevant with some useful information\n"
        "- 0.4-0.5 = Slightly relevant with limited useful information\n"
        "- 0.0-0.3 = Not relevant or no useful information\n\n"
        "Respond with only a single numerical score between 0.0 and 1.0. "
        "Do not include any explanation or additional text."
    )

    _BATCH_SYSTEM_PROMPT = (
        "You are a relevance scoring assistant. "
        "Given a query and a numbered JSON list of candidate documents, score each document's relevance "
        "to the query on a scale from 0.0 (not relevant) to 1.0 (perfectly relevant).\n"
        'Return ONLY valid JSON: {"scores": [{"id": 0, "score": 0.85}, ...]} with one entry per document ID. '
        "Do not include explanations or extra text."
    )

    # Maximum character length for query and document inputs to prevent prompt flooding.
    _MAX_INPUT_LEN = 4000

    def _extract_doc_text(self, doc: Dict[str, Any]) -> str:
        """Extract scorable text content from a document dictionary."""
        if "memory" in doc:
            return doc["memory"]
        if "text" in doc:
            return doc["text"]
        if "content" in doc:
            return doc["content"]
        return str(doc)

    def _parse_batch_scores(self, response_text: str, count: int) -> Dict[int, float]:
        """Parse and clamp batch JSON scores keyed by document index."""
        cleaned = remove_code_blocks(response_text)
        payload = json.loads(extract_json(cleaned))
        raw_scores = payload.get("scores", []) if isinstance(payload, dict) else payload
        if not isinstance(raw_scores, list):
            raise ValueError("Batch reranker response missing 'scores' list")

        parsed: Dict[int, float] = {}
        for item in raw_scores:
            if not isinstance(item, dict) or "id" not in item or "score" not in item:
                continue
            try:
                idx = int(item["id"])
                score = float(item["score"])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(score):
                continue
            if 0 <= idx < count:
                parsed[idx] = min(max(score, 0.0), 1.0)

        if not parsed:
            raise ValueError("Batch reranker parsed zero valid scores")
        return parsed

    def _score_single(self, safe_query: str, doc: Dict[str, Any]) -> Dict[str, Any]:
        """Score a single candidate document via one LLM call."""
        doc_text = self._extract_doc_text(doc)
        try:
            safe_doc = doc_text[: self._MAX_INPUT_LEN]
            user_message = f"Query: {safe_query}\n\nDocument: {safe_doc}"

            response = self.llm.generate_response(
                messages=[
                    {"role": "system", "content": self._system_prompt},
                    {"role": "user", "content": user_message},
                ]
            )

            score = self._extract_score(response)
            scored_doc = doc.copy()
            scored_doc["rerank_score"] = score
            return scored_doc
        except Exception as e:
            logger.warning("LLM reranking failed for a document, assigning neutral score: %s", e)
            scored_doc = doc.copy()
            scored_doc["rerank_score"] = 0.5
            return scored_doc

    def _rerank_batch(self, safe_query: str, documents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Score documents in JSON batches, falling back to single-document scoring on errors or omitted IDs."""
        batch_size = max(1, int(getattr(self.config, "batch_size", 20) or 20))
        scored_docs: List[Dict[str, Any]] = []

        for start in range(0, len(documents), batch_size):
            chunk = documents[start : start + batch_size]
            candidate_payload = [
                {"id": idx, "text": self._extract_doc_text(doc)[: self._MAX_INPUT_LEN]}
                for idx, doc in enumerate(chunk)
            ]
            user_message = (
                f"Query: {safe_query}\n\n"
                f"Documents:\n{json.dumps(candidate_payload, ensure_ascii=False)}"
            )
            try:
                response = self.llm.generate_response(
                    messages=[
                        {"role": "system", "content": self._BATCH_SYSTEM_PROMPT},
                        {"role": "user", "content": user_message},
                    ],
                    response_format={"type": "json_object"},
                )
                score_map = self._parse_batch_scores(response, len(chunk))
                for idx, doc in enumerate(chunk):
                    if idx in score_map:
                        scored_doc = doc.copy()
                        scored_doc["rerank_score"] = score_map[idx]
                        scored_docs.append(scored_doc)
                    else:
                        scored_docs.append(self._score_single(safe_query, doc))
            except Exception as e:
                logger.warning(
                    "Batch LLM reranking failed for chunk of %d docs (%s); falling back to per-document scoring",
                    len(chunk),
                    e,
                )
                for doc in chunk:
                    scored_docs.append(self._score_single(safe_query, doc))

        return scored_docs

    def _extract_score(self, response_text: str) -> float:
        """Extract numerical score from LLM response."""
        # Prefer a decimal, fall back to an integer, then clamp: out-of-range outputs
        # like "2.0"/"5" become 1.0 instead of being mis-parsed into a stray 0/1 digit.
        matches = re.findall(r'-?\d+\.\d+', response_text) or re.findall(r'-?\d+', response_text)

        if matches:
            score = float(matches[0])
            return min(max(score, 0.0), 1.0)  # Clamp between 0.0 and 1.0

        # Fallback: return 0.5 if no valid score found
        return 0.5
    
    def rerank(self, query: str, documents: List[Dict[str, Any]], top_k: int = None) -> List[Dict[str, Any]]:
        """
        Rerank documents using LLM scoring.
        
        Args:
            query: The search query
            documents: List of documents to rerank
            top_k: Number of top documents to return
            
        Returns:
            List of reranked documents with rerank_score
        """
        if not documents:
            return documents

        safe_query = query[: self._MAX_INPUT_LEN]
        use_batch = (
            bool(getattr(self.config, "batch_scoring", False))
            and not getattr(self.config, "scoring_prompt", None)
            and len(documents) > 1
        )

        if use_batch:
            scored_docs = self._rerank_batch(safe_query, documents)
        else:
            scored_docs = [self._score_single(safe_query, doc) for doc in documents]

        # Sort by relevance score in descending order
        scored_docs.sort(key=lambda x: x['rerank_score'], reverse=True)
        
        # Apply top_k limit
        if top_k:
            scored_docs = scored_docs[:top_k]
        elif self.config.top_k:
            scored_docs = scored_docs[:self.config.top_k]
            
        return scored_docs