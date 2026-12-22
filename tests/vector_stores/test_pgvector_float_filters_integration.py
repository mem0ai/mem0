"""Run against PostgreSQL with MEM0_PGVECTOR_TEST_DSN set."""

import json
import os

import pytest

from mem0.vector_stores.pgvector import _build_filter_conditions

DSN = os.environ.get("MEM0_PGVECTOR_TEST_DSN")


@pytest.mark.skipif(not DSN, reason="Set MEM0_PGVECTOR_TEST_DSN for PostgreSQL integration tests")
@pytest.mark.parametrize("value", [1e-5, 1e20, -0.5, 0.0])
@pytest.mark.parametrize("operator", ["implicit", "eq", "ne", "not-implicit", "not-eq", "not-ne"])
def test_float_filters_preserve_sql_null(value, operator):
    psycopg = pytest.importorskip("psycopg")
    negated = operator.startswith("not-")
    comparison = operator.removeprefix("not-")
    filters = {"val": value if comparison == "implicit" else {comparison: value}}
    if negated:
        filters = {"$not": [filters]}
    conditions, params = _build_filter_conditions(filters)

    query = """
        WITH records(id, payload) AS (
            VALUES ('equal', %s::jsonb), ('other', %s::jsonb),
                   ('missing', '{{}}'::jsonb), ('null', '{{"val": null}}'::jsonb)
        )
        SELECT id, ({condition}) FROM records ORDER BY id
    """.format(condition=" AND ".join(conditions))
    with psycopg.connect(DSN) as conn:
        rows = dict(conn.execute(query, [json.dumps({"val": value}), json.dumps({"val": 3}), *params]).fetchall())

    equal_matches = (comparison != "ne") != negated
    assert rows == {"equal": equal_matches, "other": not equal_matches, "missing": None, "null": None}
