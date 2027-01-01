"""Run with MEM0_PGVECTOR_TEST_DSN against a PostgreSQL database with pgvector."""

import json
import os
from uuid import uuid4

import pytest

from mem0.vector_stores.pgvector import PGVector

DSN = os.environ.get("MEM0_PGVECTOR_TEST_DSN")


@pytest.mark.skipif(not DSN, reason="Set MEM0_PGVECTOR_TEST_DSN for PostgreSQL integration tests")
@pytest.mark.parametrize("zero_query", [False, True])
def test_cosine_scores_remain_json_serializable(zero_query):
    store = PGVector(
        dbname=None,
        collection_name=f"cosine_regression_{uuid4().hex}",
        embedding_model_dims=4,
        user=None,
        password=None,
        host=None,
        port=None,
        diskann=False,
        hnsw=False,
        minconn=1,
        maxconn=1,
        connection_string=DSN,
    )
    try:
        tags = ["same", "orthogonal", "opposite", "zero"]
        vectors = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.0], [0.0] * 4]
        store.insert(vectors, [{"tag": tag} for tag in tags], [str(uuid4()) for _ in tags])
        query = [0.0] * 4 if zero_query else [1.0, 0.0, 0.0, 0.0]
        rows = store.search(query="", vectors=query, top_k=10)
        scores = {row.payload["tag"]: row.score for row in rows}
        expected = dict.fromkeys(tags, 0.0) if zero_query else {
            "same": 1.0, "orthogonal": 0.0, "opposite": -1.0, "zero": 0.0
        }
        assert scores == expected
        json.dumps(scores, allow_nan=False)
    finally:
        store.delete_col()
        store.connection_pool.close()
