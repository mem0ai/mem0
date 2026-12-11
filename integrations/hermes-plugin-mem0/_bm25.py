"""Zero-dependency bilingual BM25+ tokenizer, scorer, and dense+BM25 fusion.

Pure standard library, so this module imports cleanly into the Hermes plugin
venv without adding a single dependency and without re-indexing existing OSS
vector collections. All scoring is done in memory over the fetched corpus at
search time.
"""

from __future__ import annotations

import math
import re
from typing import Iterable

# CJK characters: unified ideographs + extensions + CJK punctuation / width forms.
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef]")
# CLI-style flags: ``--verbose``, ``-v``, ``--output-dir``, ``-f``.
_FLAG_RE = re.compile(r"-{1,2}[A-Za-z0-9][A-Za-z0-9_-]*")
# Runs of letters, digits and underscores (identifiers, words, error codes).
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")


def _split_camel(word: str) -> list[str]:
    """Split a camel/Pascal-case identifier into subwords (``filePath`` -> ``file path``)."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    return [part for part in spaced.split() if part]


def tokenize_for_bm25(text: str) -> list[str]:
    """Tokenize ``text`` for BM25+ indexing.

    Bilingual:
    * Latin: CLI flags (``--flag``, ``-v``), identifiers, error codes and
      camel-case subwords are preserved as whole tokens.
    * CJK: every character is a unigram and every adjacent pair is a bigram, so
      short CJK terms match even when the query contains only one of them.

    Tokens are lowercased and duplicates are kept so term frequency drives
    BM25+ scoring.
    """
    if not text:
        return []
    tokens: list[str] = []

    # CJK unigrams + bigrams of adjacent CJK pairs in the original text.
    prev_cjk: str | None = None
    for ch in text:
        if _CJK_RE.match(ch):
            tokens.append(ch.lower())
            if prev_cjk is not None:
                tokens.append((prev_cjk + ch).lower())
            prev_cjk = ch
        else:
            prev_cjk = None

    # Latin portion: pull out CLI flags first, then split the rest into words.
    latin = _CJK_RE.sub(" ", text)
    for match in _FLAG_RE.finditer(latin):
        tokens.append(match.group(0).lower())
    latin = _FLAG_RE.sub(" ", latin)
    for match in _WORD_RE.finditer(latin):
        tokens.extend(part.lower() for part in _split_camel(match.group(0)))

    return [token for token in tokens if token]


def bm25_score_corpus(
    query_tokens: Iterable[str],
    docs: Iterable[tuple[str, str]],
    k1: float = 1.5,
    b: float = 0.75,
    delta: float = 1.0,
) -> list[tuple[str, float]]:
    """Score ``docs`` against ``query_tokens`` with Okapi BM25+.

    ``docs`` is an iterable of ``(doc_id, text)`` pairs; each text is tokenised
    internally with :func:`tokenize_for_bm25`. Returns a list of
    ``(doc_id, score)`` sorted by score descending. Documents with a score of 0
    are omitted.

    BM25+ adds a constant ``delta`` floor per matched term so that a match can
    never score exactly zero (unlike vanilla BM25 on long documents).
    """
    query_tokens = [t for t in query_tokens if t]
    if not query_tokens:
        return []

    docs = [(doc_id, text) for doc_id, text in docs if doc_id]
    n_docs = len(docs)
    if n_docs == 0:
        return []

    doc_tokens = [tokenize_for_bm25(text) for _, text in docs]
    doc_lens = [len(toks) for toks in doc_tokens]
    avgdl = sum(doc_lens) / n_docs if n_docs else 0.0

    # Document frequency per query term (count a doc once per term).
    df: dict[str, int] = {}
    for toks in doc_tokens:
        for term in set(toks):
            if term in query_tokens:
                df[term] = df.get(term, 0) + 1

    def idf(term: str) -> float:
        n = df.get(term, 0)
        return math.log((n_docs - n + 0.5) / (n + 0.5) + 1.0)

    scores: dict[str, float] = {}
    for (doc_id, _), toks, length in zip(docs, doc_tokens, doc_lens):
        freq: dict[str, int] = {}
        for term in toks:
            freq[term] = freq.get(term, 0) + 1
        score = 0.0
        matched = False
        for term in query_tokens:
            tf = freq.get(term, 0)
            if tf == 0:
                continue
            matched = True
            denom = tf + k1 * (1.0 - b + b * (length / avgdl if avgdl else 1.0))
            score += idf(term) * (tf * (k1 + 1.0)) / denom
            score += delta  # BM25+ floor: a match always contributes > 0
        if matched:
            scores[doc_id] = score

    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def fuse_dense_and_bm25(
    dense_results: list[dict],
    bm25_entries: list[dict],
    top_k: int = 10,
    alpha: float = 0.6,
    bm25_floor: float = 0.15,
) -> list[dict]:
    """Fuse dense vector results with BM25+ lexical scores.

    ``dense_results`` are dicts with at least ``id`` (plus ``memory``/``score``).
    ``bm25_entries`` are dicts with at least ``id`` and ``memory`` plus a raw
    ``score`` from :func:`bm25_score_corpus`.

    Dense and BM25 scores are min-max normalised to [0, 1] within their own
    ranking, then combined as ``alpha * dense_norm + (1 - alpha) * bm25_norm``.
    Memories that match only lexically (absent from the dense results) are
    rescued when their normalised BM25 score clears ``bm25_floor``.
    """
    if not dense_results and not bm25_entries:
        return []

    def _normalise(pairs: list[tuple[str, float]]) -> dict[str, float]:
        if not pairs:
            return {}
        lo = min(score for _, score in pairs)
        hi = max(score for _, score in pairs)
        span = hi - lo
        if span <= 0:
            return {doc_id: 1.0 for doc_id, _ in pairs}
        return {doc_id: (score - lo) / span for doc_id, score in pairs}

    dense_pairs = [
        (r.get("id"), float(r.get("score", 0.0))) for r in dense_results if r.get("id")
    ]
    bm25_pairs = [
        (e.get("id"), float(e.get("score", 0.0))) for e in bm25_entries if e.get("id")
    ]

    dense_norm = _normalise(dense_pairs)
    bm25_norm = _normalise(bm25_pairs)

    dense_by_id = {r.get("id"): r for r in dense_results if r.get("id")}
    bm25_by_id = {e.get("id"): e for e in bm25_entries if e.get("id")}

    fused: dict[str, dict] = {}
    for doc_id, entry in dense_by_id.items():
        dn = dense_norm.get(doc_id, 0.0)
        bn = bm25_norm.get(doc_id, 0.0)
        fused[doc_id] = dict(
            entry,
            id=doc_id,
            score=alpha * dn + (1.0 - alpha) * bn,
            source="hybrid" if bn > 0 else "dense",
        )

    # Rescue strong lexical-only matches that dense search missed.
    for doc_id, entry in bm25_by_id.items():
        if doc_id in fused:
            continue
        bn = bm25_norm.get(doc_id, 0.0)
        if bn < bm25_floor:
            continue
        fused[doc_id] = dict(
            entry,
            id=doc_id,
            score=(1.0 - alpha) * bn,
            source="bm25",
        )

    ranked = sorted(fused.values(), key=lambda r: r["score"], reverse=True)
    return ranked[: max(1, int(top_k))]
