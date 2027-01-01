"""Offline unit tests for the zero-dependency Dense + BM25+ hybrid search layer.

Loads ``_bm25.py`` and ``_backend.py`` directly from file so no Hermes host
packages (``agent``, ``tools``, ``utils``, ``hermes_constants``) are required.
"""

import sys
from contextlib import nullcontext
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    spec = spec_from_file_location(name, str(ROOT / filename))
    mod = module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


bm25 = _load("test_bm25_standalone", "_bm25.py")
backend_mod = _load("test_backend_standalone", "_backend.py")

tokenize_for_bm25 = bm25.tokenize_for_bm25
bm25_score_corpus = bm25.bm25_score_corpus
fuse_dense_and_bm25 = bm25.fuse_dense_and_bm25
OSSBackend = backend_mod.OSSBackend
PlatformBackend = backend_mod.PlatformBackend
SelfHostedBackend = backend_mod.SelfHostedBackend
Mem0Backend = backend_mod.Mem0Backend


def _make_oss_backend(memory):
    backend = object.__new__(OSSBackend)
    backend._memory = memory
    backend._lock = nullcontext()
    backend._closed = False
    return backend


# ---------------------------------------------------------------- tokenizer


def test_tokenize_preserves_cli_flags():
    assert "--verbose" in tokenize_for_bm25("use --verbose flag")
    assert "-v" in tokenize_for_bm25("run -v --output-dir /tmp")


def test_tokenize_preserves_error_codes_and_identifiers():
    toks = tokenize_for_bm25("ERR_404 not found in config_key")
    assert "err_404" in toks
    assert "config_key" in toks


def test_tokenize_splits_camel_subwords():
    toks = tokenize_for_bm25("filePath and HTTPServer")
    assert "file" in toks and "path" in toks
    assert "http" in toks and "server" in toks


def test_tokenize_cjk_unigrams_and_bigrams():
    toks = tokenize_for_bm25("你好世界")
    assert "你" in toks and "好" in toks and "世" in toks and "界" in toks
    assert "你好" in toks and "好世" in toks and "世界" in toks


def test_tokenize_mixed_bilingual():
    toks = tokenize_for_bm25("debug --flag ERR_404 你好世界")
    assert "--flag" in toks
    assert "err_404" in toks
    assert "你好" in toks


def test_tokenize_empty():
    assert tokenize_for_bm25("") == []
    assert tokenize_for_bm25("   ") == []


# ---------------------------------------------------------------- BM25+ scoring


def test_bm25_ranks_matching_docs_higher():
    docs = [
        ("a", "the user prefers python"),
        ("b", "javascript is great"),
        ("c", "python python python"),  # term frequency boost
    ]
    scored = dict(bm25_score_corpus(["python"], docs))
    assert scored["c"] > scored["a"]
    assert "b" not in scored  # no query term -> score 0 -> omitted


def test_bm25_empty_query_and_no_docs():
    assert bm25_score_corpus([], [("a", "x")]) == []
    assert bm25_score_corpus(["python"], []) == []


# ------------------------------------------------------------------ fusion


def test_fusion_boosts_dense_hit_that_also_matches_bm25():
    dense = [{"id": "a", "memory": "prefers python", "score": 0.9}]
    bm25 = [{"id": "a", "memory": "prefers python", "score": 10.0}]
    fused = fuse_dense_and_bm25(dense, bm25, top_k=5)
    assert fused[0]["id"] == "a"
    assert fused[0]["source"] == "hybrid"


def test_fusion_rescues_lexical_only_match():
    dense = [{"id": "a", "memory": "unrelated dense result", "score": 0.9}]
    bm25 = [{"id": "b", "memory": "ERR_404 exit code", "score": 100.0}]
    fused = fuse_dense_and_bm25(dense, bm25, top_k=5)
    ids = [r["id"] for r in fused]
    assert "b" in ids  # lexical-only match rescued
    bm25_only = [r for r in fused if r["id"] == "b"][0]
    assert bm25_only["source"] == "bm25"


def test_fusion_respects_top_k():
    dense = [{"id": str(i), "memory": f"d{i}", "score": float(i)} for i in range(20)]
    fused = fuse_dense_and_bm25(dense, [], top_k=5)
    assert len(fused) == 5


def test_fusion_empty():
    assert fuse_dense_and_bm25([], [], top_k=5) == []


# ---------------------------------------------------------------- backend


def _memory_2x(search_results, all_results):
    mem = Mock()
    mem.search.return_value = search_results
    mem.get_all.return_value = {"results": all_results}
    return mem


def _memory_1x(all_results):
    mem = Mock()

    def get_all(user_id=None):
        return all_results

    mem.get_all = get_all
    mem.search = Mock(return_value=[])
    return mem


def test_oss_get_all_mem0ai_2x():
    backend = _make_oss_backend(_memory_2x([], [{"id": "a", "memory": "alpha"}]))
    out = backend._get_all_for_user("u", limit=2000)
    assert out == [{"id": "a", "memory": "alpha"}]
    backend._memory.get_all.assert_called_once_with(filters={"user_id": "u"}, top_k=2000)


def test_oss_get_all_mem0ai_1x():
    backend = _make_oss_backend(_memory_1x([{"id": "a", "memory": "alpha"}]))
    out = backend._get_all_for_user("u", limit=2000)
    assert out == [{"id": "a", "memory": "alpha"}]


def test_oss_get_all_empty_user_id():
    backend = _make_oss_backend(Mock())
    assert backend._get_all_for_user("", limit=2000) == []
    assert backend._get_all_for_user(None, limit=2000) == []


def test_oss_hybrid_falls_back_to_dense_on_error():
    dense = [{"id": "a", "memory": "dense hit", "score": 0.9}]
    mem = Mock()
    mem.search.return_value = dense
    mem.get_all.side_effect = RuntimeError("corpus unavailable")
    backend = _make_oss_backend(mem)
    out = backend.search("query", filters={"user_id": "u"}, top_k=5, hybrid=True)
    assert out == dense


def test_oss_hybrid_fuses_and_rescues():
    dense = [{"id": "a", "memory": "unrelated dense", "score": 0.9}]
    corpus = [{"id": "b", "memory": "ERR_404 exit code"}, {"id": "c", "memory": "prefers python"}]
    mem = Mock()
    mem.search.return_value = dense
    mem.get_all.return_value = {"results": corpus}
    backend = _make_oss_backend(mem)
    out = backend.search("error code", filters={"user_id": "u"}, top_k=5, hybrid=True)
    ids = [r["id"] for r in out]
    assert "b" in ids  # lexical-only rescue
    assert any(r.get("source") in ("hybrid", "bm25") for r in out)


def test_oss_plain_search_unchanged_when_hybrid_false():
    dense = [{"id": "a", "memory": "x", "score": 0.9}]
    mem = Mock()
    mem.search.return_value = dense
    backend = _make_oss_backend(mem)
    out = backend.search("query", filters={"user_id": "u"}, top_k=5, hybrid=False)
    assert out == dense
    mem.get_all.assert_not_called()


def test_search_signature_accepts_hybrid():
    import inspect

    sig = inspect.signature(Mem0Backend.search)
    assert "hybrid" in sig.parameters
    assert sig.parameters["hybrid"].default is False


def test_platform_backend_ignores_hybrid():
    client = Mock()
    client.search.return_value = [{"id": "a", "memory": "m", "score": 0.5}]
    backend = object.__new__(PlatformBackend)
    backend._client = client
    a = backend.search("q", filters={"user_id": "u"}, hybrid=False)
    b = backend.search("q", filters={"user_id": "u"}, hybrid=True)
    assert a == b
    assert all(call.kwargs.get("hybrid") is None for call in client.search.call_args_list)


def test_selfhosted_backend_ignores_hybrid():
    client = Mock()
    client.request.return_value = Mock(content=b'{"results": [{"id": "a", "memory": "m"}]}', json=Mock(return_value={"results": [{"id": "a", "memory": "m"}]}))
    backend = object.__new__(SelfHostedBackend)
    backend._client = client
    a = backend.search("q", filters={"user_id": "u"}, hybrid=False)
    b = backend.search("q", filters={"user_id": "u"}, hybrid=True)
    assert a == b
