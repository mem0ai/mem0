"""Scoped, transactional memory-to-symbol index stored alongside the write ledger."""

import json


def setup(connection):
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS writes (
            key TEXT PRIMARY KEY, state TEXT NOT NULL, memory_id TEXT,
            user_id TEXT, repo_key TEXT);
        CREATE TABLE IF NOT EXISTS indexed_memories (
            user_id TEXT, repo_key TEXT, memory_id TEXT, error TEXT,
            PRIMARY KEY (user_id, repo_key, memory_id));
        CREATE TABLE IF NOT EXISTS anchor_links (
            user_id TEXT, repo_key TEXT, memory_id TEXT, fact_id TEXT,
            repo_label TEXT, body_hash TEXT,
            PRIMARY KEY (user_id, repo_key, memory_id, fact_id, repo_label, body_hash));
        CREATE INDEX IF NOT EXISTS anchor_fact ON anchor_links (user_id, repo_key, fact_id);
        CREATE INDEX IF NOT EXISTS anchor_body ON anchor_links (user_id, repo_key, repo_label, body_hash);
        CREATE TABLE IF NOT EXISTS index_state (
            user_id TEXT, repo_key TEXT, complete INTEGER, revision INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, repo_key));
    """)
    # Upgrade the prototype's three-column ledger without losing pending writes.
    connection.execute("BEGIN IMMEDIATE")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(writes)")}
    for column in ("user_id", "repo_key"):
        if column not in columns:
            connection.execute(f"ALTER TABLE writes ADD COLUMN {column} TEXT")
    connection.execute("COMMIT")


def status(connection, scope):
    row = connection.execute(
        "SELECT complete, revision FROM index_state WHERE user_id=? AND repo_key=?", scope
    ).fetchone()
    count = connection.execute(
        "SELECT COUNT(*) FROM indexed_memories WHERE user_id=? AND repo_key=?", scope
    ).fetchone()[0]
    pending = connection.execute(
        """SELECT COUNT(*) FROM writes WHERE state='pending'
        AND ((user_id=? AND repo_key=?) OR user_id IS NULL)""",
        scope,
    ).fetchone()[0]
    pending_keys = [
        row[0]
        for row in connection.execute(
            """SELECT key FROM writes WHERE state='pending'
        AND ((user_id=? AND repo_key=?) OR user_id IS NULL) ORDER BY key LIMIT 100""",
            scope,
        )
    ]
    errors = [
        {"id": row[0], "error": row[1]}
        for row in connection.execute(
            """
        SELECT memory_id, error FROM indexed_memories WHERE user_id=? AND repo_key=? AND error IS NOT NULL
        ORDER BY memory_id""",
            scope,
        )
    ]
    return {
        "complete": bool(row and row[0]),
        "revision": row[1] if row else 0,
        "indexed_memories": count,
        "pending_writes": pending,
        "pending_keys": pending_keys,
        "unverified_memories": errors,
    }


def record(connection, scope, item):
    memory_id = item["id"]
    connection.execute("DELETE FROM anchor_links WHERE user_id=? AND repo_key=? AND memory_id=?", (*scope, memory_id))
    error = None
    stamps = []
    try:
        metadata = item["metadata"]
        if metadata.get("enola_schema") != 1:
            raise ValueError("unsupported anchor schema")
        anchors = json.loads(metadata["enola_anchors"])
        if not isinstance(anchors, list) or not anchors:
            raise ValueError("missing anchors")
        for anchor in anchors:
            stamp = anchor["stamp"]
            if not all(isinstance(stamp.get(k), str) and stamp[k] for k in ("id", "repo", "body_hash", "name")):
                raise ValueError("incomplete stamp")
            stamps.append(stamp)
    except (ValueError, TypeError, KeyError, AttributeError) as exception:
        error = str(exception)
        stamps = []
    for stamp in stamps:
        connection.execute(
            "INSERT OR IGNORE INTO anchor_links VALUES (?, ?, ?, ?, ?, ?)",
            (*scope, memory_id, stamp["id"], stamp["repo"], stamp["body_hash"]),
        )
    connection.execute("INSERT OR REPLACE INTO indexed_memories VALUES (?, ?, ?, ?)", (*scope, memory_id, error))
    connection.execute("UPDATE index_state SET revision=revision+1 WHERE user_id=? AND repo_key=?", scope)


def candidates(connection, scope, nodes, limit, after=None):
    connection.execute("DROP TABLE IF EXISTS temp.wanted_nodes")
    connection.execute("CREATE TEMP TABLE wanted_nodes (fact_id TEXT, repo_label TEXT, body_hash TEXT, depth INTEGER)")
    rows = []
    for node in nodes:
        for body_hash in node.get("body_hashes") or [""]:
            rows.append((node["id"], node.get("repo", ""), body_hash, node["depth"]))
    connection.executemany("INSERT INTO wanted_nodes VALUES (?, ?, ?, ?)", rows)
    after_depth, after_id = after if after is not None else (-1, "")
    # Separate indexed joins preserve the fast fact-ID path and also find memories
    # whose symbol moved (same repo/body). Enola verifies each candidate afterwards.
    return connection.execute(
        """
        WITH matches AS (
            SELECT a.memory_id, n.depth FROM wanted_nodes n
            JOIN anchor_links a INDEXED BY anchor_fact
              ON a.user_id=? AND a.repo_key=? AND a.fact_id=n.fact_id
            UNION ALL
            SELECT a.memory_id, n.depth FROM wanted_nodes n
            JOIN anchor_links a INDEXED BY anchor_body
              ON a.user_id=? AND a.repo_key=? AND a.repo_label=n.repo_label
             AND a.body_hash=n.body_hash WHERE n.body_hash<>''
        ), ranked AS (
            SELECT memory_id, MIN(depth) AS depth FROM matches GROUP BY memory_id
        )
        SELECT memory_id, depth FROM ranked
        WHERE depth>? OR (depth=? AND memory_id>?)
        ORDER BY depth, memory_id LIMIT ?
    """,
        (*scope, *scope, after_depth, after_depth, after_id, limit + 1),
    ).fetchall()
