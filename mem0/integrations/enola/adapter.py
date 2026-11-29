"""Code-linked Mem0 OSS memories over Enola HTTP or CLI contracts."""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
from collections import deque
from pathlib import Path
from typing import Any

from . import anchor_index


class IntegrationError(RuntimeError):
    pass


def encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: Any) -> str:
    return hashlib.sha256(encoded(value).encode()).hexdigest()


STAMP_FIELDS = (
    "id",
    "repo",
    "name",
    "symbol_kind",
    "body_hash",
    "inner_hash",
    "decl_hash",
    "cited_hash",
    "cited_lines",
)
STATUSES = {"current", "rewritten", "moved", "present", "gone", "ambiguous"}


def add_graph_fact(nodes: dict, fact: dict) -> dict:
    node = nodes.setdefault(
        fact["id"],
        {
            "id": fact["id"],
            "name": fact["name"],
            "kind": fact["kind"],
            "repo": fact.get("repo", ""),
            "locations": [],
            "body_hashes": [],
        },
    )
    location = {key: fact[key] for key in ("file", "line", "end_line") if key in fact}
    if location and location not in node["locations"]:
        node["locations"].append(location)
    body = fact.get("props", {}).get("body_hash")
    if body and body not in node["body_hashes"]:
        node["body_hashes"].append(body)
    return node


class Enola:
    backend = "cli"

    def __init__(self, repo: str | Path, executable: str | None = None, timeout: int = 300):
        self.repo = Path(repo).resolve()
        if not self.repo.is_dir():
            raise IntegrationError(f"Repository does not exist: {self.repo}")
        # A declared override is authoritative: never fall back from a broken one.
        override = executable or os.environ.get("ENOLA_PATH")
        if override:
            candidate = shutil.which(override)
        else:
            scripts = Path(sysconfig.get_path("scripts")) / ("enola.exe" if os.name == "nt" else "enola")
            candidate = str(scripts) if scripts.is_file() else shutil.which("enola")
        if not candidate:
            raise IntegrationError("Enola CLI not found; install the pinned enola-cli or set ENOLA_PATH.")
        self.executable = candidate
        self.timeout = timeout
        self.env = dict(os.environ, ENOLA_NO_UPDATE_CHECK="1", ENOLA_NO_PROMPTS="1")
        self.directory: Path | None = None
        self.receipt: dict = {}

    def run(self, *args: str, payload: str | None = None) -> subprocess.CompletedProcess:
        try:
            result = subprocess.run(
                [self.executable, *args],
                cwd=self.repo,
                env=self.env,
                input=payload,
                text=True,
                capture_output=True,
                timeout=self.timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise IntegrationError(f"Enola command could not complete: {error}") from error
        if result.returncode:
            raise IntegrationError(f"Enola exited {result.returncode}: {result.stderr.strip()}")
        return result

    def refresh(self) -> dict:
        # Force writes the artifact location even for an unchanged tree. Extractor
        # caches remain available; no caller has to guess a configured output.dir.
        result = self.run("--generate", "--force", str(self.repo))
        outputs = re.findall(r"^\s*Output:\s+(.+)$", result.stderr, re.MULTILINE)
        if len(outputs) != 1:
            raise IntegrationError("Enola did not report one output directory; no old snapshot was used.")
        self.directory = Path(outputs[0]).resolve()
        self.receipt = self._read_snapshot()
        if Path(self.receipt.get("repo_path", "")).resolve() != self.repo:
            raise IntegrationError("This example supports one repository, not a cluster snapshot.")
        return self.receipt

    def _read_snapshot(self) -> dict:
        if self.directory is None:
            raise IntegrationError("Refresh Enola before resolving memories.")
        try:
            receipt = json.loads((self.directory / "receipt.json").read_text(encoding="utf-8"))
            if receipt.get("format_version") != 1 or not receipt.get("snapshot_id"):
                raise IntegrationError("Unsupported or missing Enola receipt format; update this adapter.")
            for filename, count_key, jsonl in (
                ("facts.jsonl", "fact_count", True),
                ("insights.json", "insight_count", False),
            ):
                checksum = hashlib.sha256()
                count = 0
                if jsonl:
                    # Validate large code graphs without materializing every fact.
                    with (self.directory / filename).open("rb") as stream:
                        for line in stream:
                            checksum.update(line)
                            if line.strip():
                                if not isinstance(json.loads(line), dict):
                                    raise IntegrationError("Expected a JSON object per fact.")
                                count += 1
                else:
                    data = (self.directory / filename).read_bytes()
                    checksum.update(data)
                    records = json.loads(data)
                    if not isinstance(records, list):
                        raise IntegrationError("Expected an array of insights.")
                    count = len(records)
                expected = receipt.get("output_hashes", {}).get(filename)
                if expected != "sha256:" + checksum.hexdigest():
                    raise IntegrationError(f"{filename} does not match its receipt; retry after generation finishes.")
                if count != receipt.get(count_key):
                    raise IntegrationError(f"{filename} count does not match its receipt.")
            return receipt
        except (OSError, ValueError, TypeError) as error:
            raise IntegrationError(f"Cannot validate Enola artifacts: {error}") from error

    def locate(self, *, locations=None, stamps=None, names=None) -> dict:
        before = self._read_snapshot()
        if before["snapshot_id"] != self.receipt["snapshot_id"]:
            raise IntegrationError("Snapshot changed during this operation; retry.")
        args = ["locate", "--json", "--facts", str(self.directory)]
        payload = None
        if stamps is not None:
            args += ["--stamps", "-"]
            payload = "".join(encoded(stamp) + "\n" for stamp in stamps)
        if names:
            if any("," in name for name in names):
                raise IntegrationError("CLI symbol names cannot contain commas; use the HTTP backend.")
            args += ["--names", ",".join(names)]
        args += locations or []
        try:
            response = json.loads(self.run(*args, payload=payload).stdout)
        except ValueError as error:
            raise IntegrationError("Enola locate returned invalid JSON.") from error
        after = self._read_snapshot()
        if after["snapshot_id"] != before["snapshot_id"]:
            raise IntegrationError("Snapshot changed during lookup; retry.")
        return response

    def anchor(self, locations: list[str]) -> list[dict]:
        results = self.locate(locations=locations).get("locations", [])
        if len(results) != len(locations):
            raise IntegrationError("Enola returned an incomplete location lookup.")
        anchors = []
        for location, result in zip(locations, results):
            symbols = result.get("symbols", [])
            if result.get("match") != "span" or len(symbols) != 1:
                raise IntegrationError(f"{location}: not one exact symbol; choose an unambiguous source line.")
            symbol = symbols[0]
            if not all(symbol.get(key) for key in ("id", "repo", "name", "body_hash")):
                raise IntegrationError(f"{location}: symbol has no complete version stamp.")
            stamp = {key: symbol[key] for key in STAMP_FIELDS if key in symbol}
            anchors.append({"at": location, "file": symbol["file"], "stamp": stamp})
        return anchors

    def anchor_symbols(self, names: list[str], *, symbol_ids: list[str] | None = None) -> list[dict]:
        """Resolve names without silently choosing a declaration from a family."""
        if not names or any(not isinstance(name, str) or not name.strip() for name in names):
            raise IntegrationError("Provide nonempty symbol names.")
        names = [name.strip() for name in names]
        rows = self.locate(names=names).get("names", [])
        if len(rows) != len(names) or [row.get("name") for row in rows] != names:
            raise IntegrationError("Enola returned incomplete symbol-name results.")
        selected, used, anchors = set(symbol_ids or []), set(), []
        for name, row in zip(names, rows):
            symbols = row.get("symbols") or []
            candidates = [symbol for symbol in symbols if symbol.get("id") in selected]
            if not candidates:
                candidates = symbols
            if len(candidates) != 1:
                choices = [
                    {key: symbol.get(key) for key in ("id", "name", "file", "line", "decl_hash")} for symbol in symbols
                ]
                raise IntegrationError(
                    f"{name}: choose one declaration with --symbol-id, or use --at for shared IDs. Candidates: {encoded(choices)}"
                )
            symbol = candidates[0]
            if not all(symbol.get(key) for key in ("id", "repo", "name", "body_hash", "file", "line")):
                raise IntegrationError(f"{name}: symbol has no complete version stamp or location.")
            if symbol["id"] in selected:
                used.add(symbol["id"])
            anchors.append(
                {
                    "at": f"{symbol['file']}:{symbol['line']}",
                    "file": symbol["file"],
                    "stamp": {key: symbol[key] for key in STAMP_FIELDS if key in symbol},
                }
            )
        if selected != used:
            raise IntegrationError("Some --symbol-id selections did not match any requested name.")
        return anchors

    def neighborhood(
        self,
        locations: list[str],
        *,
        max_depth: int = 2,
        max_nodes: int = 100,
        direction: str = "both",
        relations: tuple[str, ...] = ("calls",),
    ) -> dict:
        """Walk the resolved edges Enola wrote; never infer an edge from a name."""
        if not locations or not 1 <= max_depth <= 10 or not 1 <= max_nodes <= 500:
            raise IntegrationError("Provide source locations, max_depth 1-10 and max_nodes 1-500.")
        if direction not in {"incoming", "outgoing", "both"} or not relations or any(not r for r in relations):
            raise IntegrationError("Choose incoming, outgoing or both, and at least one relation kind.")
        before = self._read_snapshot()
        if before["snapshot_id"] != self.receipt["snapshot_id"]:
            raise IntegrationError("Snapshot changed before graph lookup; retry.")
        anchors = self.anchor(locations)
        seeds = sorted({anchor["stamp"]["id"] for anchor in anchors})
        if len(seeds) > max_nodes:
            raise IntegrationError("max_nodes must accommodate every requested seed symbol.")

        nodes, edges, unresolved = {}, {}, {}
        unidentified_facts = 0
        # Several fact records can share an ID. Union their locations and edges;
        # do not let the last record silently replace the earlier ones.
        with (self.directory / "facts.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                fact = json.loads(line)
                identity = fact.get("id")
                if not identity:
                    unidentified_facts += 1
                    continue
                add_graph_fact(nodes, fact)
                for relation in fact.get("relations", []):
                    kind = relation.get("kind")
                    if kind not in relations:
                        continue
                    target = relation.get("target_id")
                    if target:
                        edges[(identity, target, kind)] = {"source": identity, "target": target, "kind": kind}
                    else:
                        name = relation.get("target", "")
                        unresolved[(identity, name, kind)] = {
                            "source": identity,
                            "target_name": name,
                            "kind": kind,
                            "reason": "no_resolved_target_id",
                        }
        if any(seed not in nodes for seed in seeds):
            raise IntegrationError("A seed symbol is missing from the graph; retry.")

        adjacency = {}
        resolved = []
        for edge in sorted(edges.values(), key=lambda e: (e["source"], e["target"], e["kind"])):
            source, target, kind = edge["source"], edge["target"], edge["kind"]
            if target not in nodes:
                unresolved[(source, target, kind)] = {
                    "source": source,
                    "target_id": target,
                    "kind": kind,
                    "reason": "target_id_missing_from_snapshot",
                }
                continue
            resolved.append(edge)
            if direction in {"outgoing", "both"}:
                adjacency.setdefault(source, []).append((target, kind, "outgoing"))
            if direction in {"incoming", "both"}:
                adjacency.setdefault(target, []).append((source, kind, "incoming"))
        found = {seed: {"depth": 0, "via": None} for seed in seeds}
        truncated = False
        depth_limited = False
        # "both" is the union of incoming and outgoing walks, as with the HTTP
        # backend's two native traverse calls; it does not zigzag through siblings.
        for walk_direction in ("incoming", "outgoing") if direction == "both" else (direction,):
            walked = {seed: {"depth": 0, "via": None} for seed in seeds}
            pending = deque(seeds)
            while pending:
                current = pending.popleft()
                depth = walked[current]["depth"]
                for target, kind, traversal in adjacency.get(current, []):
                    if traversal != walk_direction or target in walked:
                        continue
                    if depth == max_depth:
                        depth_limited = True
                        continue
                    if len(walked) == max_nodes:
                        truncated = True
                        continue
                    walked[target] = {
                        "depth": depth + 1,
                        "via": {"from": current, "kind": kind, "direction": traversal},
                    }
                    pending.append(target)
            for identity, detail in walked.items():
                if identity not in found or detail["depth"] < found[identity]["depth"]:
                    found[identity] = detail
        if len(found) > max_nodes:
            truncated = True
            kept = sorted(found, key=lambda key: (found[key]["depth"], key not in seeds, nodes[key]["name"], key))[
                :max_nodes
            ]
            found = {key: found[key] for key in kept}
        after = self._read_snapshot()
        if after["snapshot_id"] != before["snapshot_id"]:
            raise IntegrationError("Snapshot changed during graph lookup; retry.")
        return {
            "seeds": anchors,
            "direction": direction,
            "relations": sorted(set(relations)),
            "nodes": [
                {**nodes[key], **found[key]}
                for key in sorted(found, key=lambda k: (found[k]["depth"], nodes[k]["name"], k))
            ],
            "edges": [edge for edge in resolved if edge["source"] in found and edge["target"] in found],
            "unresolved_edges": [edge for edge in unresolved.values() if edge["source"] in found],
            "stats": {
                "max_depth": max_depth,
                "max_nodes": max_nodes,
                "node_count": len(found),
                "truncated": truncated,
                "depth_limited": depth_limited,
                "direction_semantics": "union_of_directional_walks",
                "backend": "cli",
                "snapshot_unresolved_edges": len(unresolved),
                "snapshot_facts_without_ids": unidentified_facts,
            },
            "snapshot_id": before["snapshot_id"],
            "quality": before.get("quality", {}),
        }


class CodeMemory:
    """Accept a configured mem0.Memory; no Mem0 globals or backend internals."""

    def __init__(
        self,
        memory: Any,
        enola: Enola | None,
        *,
        user_id: str,
        repo_key: str,
        ledger: str | Path,
        metadata_only: bool = False,
    ):
        if not user_id or any(char.isspace() for char in user_id) or not repo_key.strip():
            raise IntegrationError("A nonempty user_id without whitespace and a canonical repo_key are required.")
        self.memory, self.enola = memory, enola
        self.metadata_only = metadata_only
        self.user_id, self.repo_key = user_id, repo_key
        self.ledger = Path(ledger)
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.scope = (user_id, repo_key)
        with self._connection() as connection:
            anchor_index.setup(connection)
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM index_state WHERE user_id=? AND repo_key=?", self.scope
            ).fetchone()
            if not exists:
                # Existing stores require an explicit rebuild. Never silently label
                # a new local index complete when it knows none of their memories.
                existing = self._items(self.memory.get_all(filters=self.filters(), top_k=1))
                connection.execute("INSERT INTO index_state VALUES (?, ?, ?, 0)", (*self.scope, int(not existing)))
            connection.execute("COMMIT")

    def _connection(self):
        return contextlib.closing(sqlite3.connect(self.ledger, timeout=30, isolation_level=None))

    def filters(self, **extra: Any) -> dict:
        return {"user_id": self.user_id, "enola_repo_key": self.repo_key, "enola_source": "enola-mem0", **extra}

    def _items(self, response: dict) -> list[dict]:
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            raise IntegrationError("Unexpected Mem0 response; expected a results array.")
        for item in response["results"]:
            if not isinstance(item, dict) or not item.get("id"):
                raise IntegrationError("Mem0 returned a malformed memory record.")
            metadata = item.get("metadata") or {}
            if (
                not isinstance(metadata, dict)
                or item.get("user_id") != self.user_id
                or metadata.get("enola_repo_key") != self.repo_key
                or metadata.get("enola_source") != "enola-mem0"
            ):
                raise IntegrationError("Mem0 returned a memory outside the requested scope.")
        return response["results"]

    def remember(
        self,
        text: str,
        *,
        locations: list[str] | None = None,
        symbols: list[str] | None = None,
        symbol_ids: list[str] | None = None,
        expected_snapshot_id: str | None = None,
        expected_commit: str | None = None,
    ) -> dict:
        if self.metadata_only:
            raise IntegrationError("remember requires embeddings and is disabled in metadata-only mode.")
        if not text.strip() or not (locations or symbols):
            raise IntegrationError("A memory and at least one --at location or --symbol name are required.")
        if symbol_ids and not symbols:
            raise IntegrationError("--symbol-id requires --symbol.")
        receipt = self.enola.refresh()
        if expected_snapshot_id is not None and receipt.get("snapshot_id") != expected_snapshot_id:
            raise IntegrationError("Expected snapshot is not served; wait for indexing before saving.")
        if expected_commit is not None:
            git = receipt.get("git") or {}
            if not expected_commit or git.get("commit") != expected_commit or git.get("dirty") is not False:
                raise IntegrationError("Expected clean commit is not served; wait for indexing before saving.")
        anchors = self.enola.anchor(locations) if locations else []
        if symbols:
            anchors.extend(self.enola.anchor_symbols(symbols, symbol_ids=symbol_ids))
            # Selecting a declaration by name and location must not duplicate it.
            anchors = list({encoded(anchor["stamp"]): anchor for anchor in anchors}.values())
        # Source lines and unrelated snapshot changes do not change the key.
        stamps = sorted((anchor["stamp"] for anchor in anchors), key=encoded)
        key = digest([self.user_id, self.repo_key, text, stamps])
        metadata = {
            "enola_source": "enola-mem0",
            "enola_schema": 1,
            "enola_repo_key": self.repo_key,
            "enola_key": key,
            # A JSON string round-trips even through flat metadata backends.
            "enola_anchors": encoded(anchors),
            "enola_snapshot_id": receipt["snapshot_id"],
            "enola_commit": receipt.get("git", {}).get("commit", ""),
            "enola_dirty": bool(receipt.get("git", {}).get("dirty", False)),
        }
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = self._items(self.memory.get_all(filters=self.filters(enola_key=key), top_k=2))
            if len(existing) > 1:
                raise IntegrationError("Multiple memories have this write key; reconcile them before retrying.")
            if existing:
                item = existing[0]
                if item["metadata"].get("enola_key") != key or item["metadata"].get("enola_schema") != 1:
                    raise IntegrationError("Existing memory has an invalid write key or schema.")
                if item.get("memory") != text or item["metadata"].get("enola_anchors") != encoded(anchors):
                    # Line shifts are harmless; stamps, rather than at/file, bind a claim.
                    old = json.loads(item["metadata"].get("enola_anchors", "[]"))
                    if item.get("memory") != text or sorted((a["stamp"] for a in old), key=encoded) != stamps:
                        raise IntegrationError("Existing memory no longer matches its write key.")
                connection.execute(
                    "INSERT OR REPLACE INTO writes (key,state,memory_id,user_id,repo_key) VALUES (?, 'saved', ?, ?, ?)",
                    (key, item["id"], *self.scope),
                )
                anchor_index.record(connection, self.scope, item)
                connection.execute("COMMIT")
                return {
                    "id": item["id"],
                    "deduplicated": True,
                    "key": key,
                    "snapshot_id": receipt["snapshot_id"],
                    "generated_at": receipt.get("generated_at"),
                    "snapshot_source": self.enola.backend if hasattr(self.enola, "backend") else "cli",
                    "quality": receipt.get("quality", {}),
                }
            pending = connection.execute("SELECT state FROM writes WHERE key = ?", (key,)).fetchone()
            if pending and pending[0] == "pending":
                raise IntegrationError(
                    "Previous write is uncertain and no matching memory is visible. Inspect Mem0 before retrying; no retransmission performed."
                )
            connection.execute(
                "INSERT OR REPLACE INTO writes (key,state,memory_id,user_id,repo_key) VALUES (?, 'pending', NULL, ?, ?)",
                (key, *self.scope),
            )
            connection.execute("COMMIT")
            # Persist pending before the remote write. A crash must not authorize retry.
            response = self.memory.add(text, user_id=self.user_id, metadata=metadata, infer=False)
            results = response.get("results", []) if isinstance(response, dict) else []
            if len(results) != 1 or not results[0].get("id"):
                raise IntegrationError("Mem0 did not confirm exactly one memory; the write remains pending.")
            memory_id = results[0]["id"]
            roundtrip = self._items(self.memory.get_all(filters=self.filters(enola_key=key), top_k=2))
            # Mem0 can add metadata fields; require all supplied fields, not equality.
            if (
                len(roundtrip) != 1
                or roundtrip[0].get("id") != memory_id
                or roundtrip[0].get("memory") != text
                or any(roundtrip[0]["metadata"].get(k) != v for k, v in metadata.items())
            ):
                raise IntegrationError("Mem0 metadata round-trip failed; the write remains pending.")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("UPDATE writes SET state='saved', memory_id=? WHERE key=?", (memory_id, key))
            anchor_index.record(connection, self.scope, roundtrip[0])
            connection.execute("COMMIT")
        return {
            "id": memory_id,
            "deduplicated": False,
            "key": key,
            "snapshot_id": receipt["snapshot_id"],
            "generated_at": receipt.get("generated_at"),
            "snapshot_source": getattr(self.enola, "backend", "cli"),
            "quality": receipt.get("quality", {}),
        }

    def recall(self, query: str, *, top_k: int = 10) -> dict:
        if self.metadata_only:
            raise IntegrationError("Semantic recall requires embeddings and is disabled in metadata-only mode.")
        if not query.strip() or not 1 <= top_k <= 1000:
            raise IntegrationError("Provide a query and top_k between 1 and 1000.")
        items = self._items(self.memory.search(query, filters=self.filters(), top_k=top_k))
        return self._validate(items)

    def validate(self, *, limit: int = 100) -> dict:
        if not 1 <= limit <= 1000:
            raise IntegrationError("limit must be between 1 and 1000.")
        items = self._items(self.memory.get_all(filters=self.filters(), top_k=limit + 1))
        result = self._validate(items[:limit])
        result["truncated"] = len(items) > limit
        result["limit"] = limit
        return result

    def recall_code(
        self,
        locations: list[str],
        *,
        max_depth: int = 2,
        max_nodes: int = 100,
        direction: str = "both",
        relations: tuple[str, ...] = ("calls",),
        limit: int = 100,
        cursor: str | None = None,
    ) -> dict:
        """Recall by graph distance, with no semantic search or embedding request."""
        if not 1 <= limit <= 1000:
            raise IntegrationError("limit must be between 1 and 1000.")
        self.enola.refresh()
        graph = self.enola.neighborhood(
            locations, max_depth=max_depth, max_nodes=max_nodes, direction=direction, relations=relations
        )
        by_id = {node["id"]: node for node in graph["nodes"]}
        with self._connection() as connection:
            connection.execute("BEGIN")
            index = anchor_index.status(connection, self.scope)
            if not index["complete"] or index["pending_writes"]:
                raise IntegrationError(
                    "Anchor index is incomplete or has uncertain writes. Run index-status, reconcile pending writes, then reindex."
                )
            query_key = digest(
                [
                    self.scope,
                    graph["snapshot_id"],
                    index["revision"],
                    sorted(locations),
                    max_depth,
                    max_nodes,
                    direction,
                    sorted(relations),
                    sorted(
                        (n["id"], n["depth"], n.get("repo", ""), sorted(n.get("body_hashes", [])))
                        for n in graph["nodes"]
                    ),
                ]
            )
            after = None
            if cursor:
                try:
                    page = json.loads(base64.urlsafe_b64decode(cursor))
                    if page["query"] != query_key:
                        raise ValueError("snapshot, graph query or index changed")
                    after = page["after"]
                    if (
                        not isinstance(after, list)
                        or len(after) != 2
                        or not isinstance(after[0], int)
                        or not isinstance(after[1], str)
                    ):
                        raise ValueError("invalid position")
                except (ValueError, TypeError, KeyError) as error:
                    raise IntegrationError("Invalid or expired cursor; restart recall-code.") from error
            candidates = anchor_index.candidates(connection, self.scope, graph["nodes"], limit, after)
        items, missing = [], []
        for memory_id, _ in candidates[:limit]:
            item = self.memory.get(memory_id)
            if item is None:
                missing.append(memory_id)
            else:
                items.extend(self._items({"results": [item]}))
        checked = self._validate(items, refresh=False)
        if checked["snapshot_id"] != graph["snapshot_id"]:
            raise IntegrationError("Graph and memory checks used different snapshots; retry.")
        results, unverified = [], []
        for item in checked["results"]:
            if "anchor_error" in item:
                unverified.append({"id": item["id"], "error": item["anchor_error"]})
            matches = {}
            for check in item["checks"]:
                # A verified move resolves an old stamp to its current graph node.
                symbol = check.get("symbol") or check["stamp"]
                identity = symbol.get("id")
                if identity in by_id:
                    node = by_id[identity]
                    matches[identity] = {
                        "node_id": identity,
                        "name": node["name"],
                        "depth": node["depth"],
                        "status": check["status"],
                    }
            if matches:
                item["graph_matches"] = sorted(matches.values(), key=lambda m: (m["depth"], m["name"], m["node_id"]))
                item["graph_distance"] = item["graph_matches"][0]["depth"]
                results.append(item)
            elif item["needs_review"] and "anchor_error" not in item:
                unverified.append(
                    {
                        "id": item["id"],
                        "error": "No unambiguous current anchor in this graph",
                        "statuses": sorted({check["status"] for check in item["checks"]}),
                    }
                )
        checked["results"] = sorted(results, key=lambda item: (item["graph_distance"], item["id"]))
        checked["graph"] = graph
        has_more = len(candidates) > limit
        checked["memory_scan"] = {
            "checked": len(items),
            "limit": limit,
            "indexed": True,
            "truncated": has_more,
            "matched": len(results),
        }
        checked["unverified_memories"] = index["unverified_memories"] + unverified
        checked["missing_memories"] = missing
        checked["index"] = index
        checked["next_cursor"] = None
        if has_more:
            memory_id, depth = candidates[limit - 1]
            checked["next_cursor"] = base64.urlsafe_b64encode(
                encoded({"query": query_key, "after": [depth, memory_id]}).encode()
            ).decode()
        return checked

    def index_status(self) -> dict:
        with self._connection() as connection:
            connection.execute("BEGIN")
            return anchor_index.status(connection, self.scope)

    def sync(self, memory_ids: list[str]) -> dict:
        """Apply external update/delete notifications without scanning the store.

        Call after a successful external mutation, or from a durable event worker.
        The current record is fetched by ID; no event payload is trusted as memory
        content. A full reindex remains necessary when changed IDs are unknown.
        """
        if (
            not memory_ids
            or len(memory_ids) > 1000
            or any(not isinstance(key, str) or not key.strip() for key in memory_ids)
        ):
            raise IntegrationError("Provide between 1 and 1000 nonempty memory IDs.")
        updated, removed = [], []
        # Serialize with adapter writers. Remote reads failing midway roll back
        # the entire local batch; repeat notifications are safe.
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for memory_id in sorted(set(memory_ids)):
                item = self.memory.get(memory_id)
                in_scope = (
                    isinstance(item, dict)
                    and item.get("user_id") == self.user_id
                    and isinstance(item.get("metadata"), dict)
                    and item["metadata"].get("enola_repo_key") == self.repo_key
                    and item["metadata"].get("enola_source") == "enola-mem0"
                )
                if item is not None and (not isinstance(item, dict) or item.get("id") != memory_id):
                    raise IntegrationError("Mem0 returned a malformed or mismatched record during sync.")
                if in_scope:
                    anchor_index.record(connection, self.scope, self._items({"results": [item]})[0])
                    updated.append(memory_id)
                else:
                    connection.execute(
                        "DELETE FROM anchor_links WHERE user_id=? AND repo_key=? AND memory_id=?",
                        (*self.scope, memory_id),
                    )
                    changed = connection.execute(
                        "DELETE FROM indexed_memories WHERE user_id=? AND repo_key=? AND memory_id=?",
                        (*self.scope, memory_id),
                    ).rowcount
                    if changed:
                        connection.execute(
                            "UPDATE index_state SET revision=revision+1 WHERE user_id=? AND repo_key=?", self.scope
                        )
                    removed.append(memory_id)
            connection.execute("COMMIT")
        return {"updated": updated, "removed": removed}

    def reindex(self, *, limit: int = 10000) -> dict:
        if not 1 <= limit <= 1000000:
            raise IntegrationError("Reindex limit must be between 1 and 1000000.")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if anchor_index.status(connection, self.scope)["pending_writes"]:
                raise IntegrationError("Reconcile uncertain writes before rebuilding the index.")
            items = self._items(self.memory.get_all(filters=self.filters(), top_k=limit + 1))
            if len(items) > limit:
                connection.execute("UPDATE index_state SET complete=0 WHERE user_id=? AND repo_key=?", self.scope)
                connection.execute("COMMIT")
                raise IntegrationError(
                    "Reindex limit exceeded; increase --limit. The index was not partially replaced."
                )
            connection.execute("DELETE FROM anchor_links WHERE user_id=? AND repo_key=?", self.scope)
            connection.execute("DELETE FROM indexed_memories WHERE user_id=? AND repo_key=?", self.scope)
            for item in items:
                anchor_index.record(connection, self.scope, item)
            connection.execute(
                "UPDATE index_state SET complete=1, revision=revision+1 WHERE user_id=? AND repo_key=?", self.scope
            )
            connection.execute("COMMIT")
        return self.index_status()

    def reconcile(self, key: str, *, confirm_absent: bool = False) -> dict:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT user_id, repo_key, state FROM writes WHERE key=?", (key,)).fetchone()
            if row is None:
                return {"key": key, "state": "not_found"}
            if row[0] is not None and tuple(row[:2]) != self.scope:
                raise IntegrationError("Write key belongs to another scope.")
            items = self._items(self.memory.get_all(filters=self.filters(enola_key=key), top_k=2))
            if len(items) > 1:
                raise IntegrationError("Multiple memories match the write key; no ledger changes made.")
            if items:
                item = items[0]
                if item["metadata"].get("enola_key") != key:
                    raise IntegrationError("Mem0 returned a different write key.")
                anchor_index.record(connection, self.scope, item)
                connection.execute(
                    "UPDATE writes SET state='saved',memory_id=?,user_id=?,repo_key=? WHERE key=?",
                    (item["id"], *self.scope, key),
                )
                state = "saved"
            elif row[2] != "pending":
                state = "missing_saved_memory"
            elif confirm_absent:
                connection.execute("DELETE FROM writes WHERE key=?", (key,))
                state = "cleared_after_confirmation"
            else:
                state = "uncertain"
            connection.execute("COMMIT")
            return {"key": key, "state": state, "transmitted": False}

    def _validate(self, items: list[dict], *, refresh: bool = True) -> dict:
        receipt = self.enola.refresh() if refresh else self.enola.receipt
        stamps, indexed = [], []
        for item in items:
            try:
                metadata = item["metadata"]
                if metadata.get("enola_schema") != 1:
                    raise ValueError("unsupported anchor schema")
                anchors = json.loads(metadata["enola_anchors"])
                if not isinstance(anchors, list) or not anchors:
                    raise ValueError("missing anchors")
                for anchor in anchors:
                    stamp = anchor["stamp"]
                    if not isinstance(stamp, dict) or not all(
                        stamp.get(k) for k in ("id", "repo", "name", "body_hash")
                    ):
                        raise ValueError("incomplete stamp")
                positions = list(range(len(stamps), len(stamps) + len(anchors)))
                stamps.extend(anchor["stamp"] for anchor in anchors)
                indexed.append((item, positions, None))
            except (ValueError, TypeError, KeyError) as error:
                indexed.append((item, [], str(error)))
        checks = self.enola.locate(stamps=stamps).get("stamps", []) if stamps else []
        if len(checks) != len(stamps) or any(check.get("status") not in STATUSES for check in checks):
            raise IntegrationError("Enola returned an incomplete or unknown stamp verdict.")
        results = []
        for item, positions, error in indexed:
            result = {
                "id": item["id"],
                "memory": item.get("memory", ""),
                "score": item.get("score"),
                "checks": [checks[index] for index in positions],
            }
            result["needs_review"] = bool(error) or any(
                checks[index]["status"] not in {"current", "moved"} for index in positions
            )
            if error:
                result["anchor_error"] = error
            results.append(result)
        return {
            "results": results,
            "snapshot_id": receipt["snapshot_id"],
            "generated_at": receipt.get("generated_at"),
            "snapshot_source": getattr(self.enola, "backend", "cli"),
            "quality": receipt.get("quality", {}),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--repo-key", help="Canonical identity, e.g. github.com/acme/payments")
    parser.add_argument("--user-id")
    parser.add_argument("--config", type=Path, help="Mem0 OSS Memory.from_config JSON")
    parser.add_argument("--state-dir", type=Path, default=Path("/data"))
    parser.add_argument(
        "--metadata-only",
        action="store_true",
        default=os.environ.get("MEM0_METADATA_ONLY") == "1",
        help="Disable memory writes and semantic searches that require embeddings",
    )
    parser.add_argument("--enola", help="Override Enola executable")
    parser.add_argument("--backend", choices=("http", "cli"), default="http")
    parser.add_argument("--enola-url", default=os.environ.get("ENOLA_URL", "http://enola:7341/mcp"))
    parser.add_argument("--token-file", type=Path, default=Path(os.environ.get("ENOLA_TOKEN_FILE", "/run/enola/token")))
    commands = parser.add_subparsers(dest="command", required=True)
    remember = commands.add_parser("remember")
    remember.add_argument("text")
    remember.add_argument("--at", action="append", dest="locations")
    remember.add_argument("--symbol", action="append", dest="symbols")
    remember.add_argument("--symbol-id", action="append", dest="symbol_ids")
    remember.add_argument("--expected-snapshot-id")
    remember.add_argument("--expected-commit", help="Require this full commit SHA and a clean indexed tree")
    recall = commands.add_parser("recall")
    recall.add_argument("query")
    recall.add_argument("--top-k", type=int, default=10)
    commands.add_parser("validate").add_argument("--limit", type=int, default=100)
    commands.add_parser("index-status")
    commands.add_parser("sync").add_argument("--memory-id", action="append", required=True, dest="memory_ids")
    commands.add_parser("check-server")
    commands.add_parser("reindex").add_argument("--limit", type=int, default=10000)
    reconcile = commands.add_parser("reconcile")
    reconcile.add_argument("key")
    reconcile.add_argument(
        "--confirm-absent",
        action="store_true",
        help="Clear an uncertain write only after independently confirming it did not occur",
    )
    for command in ("graph", "recall-code"):
        graph = commands.add_parser(command)
        graph.add_argument("--at", action="append", required=True, dest="locations")
        graph.add_argument("--max-depth", type=int, default=2)
        graph.add_argument("--max-nodes", type=int, default=100)
        graph.add_argument("--direction", choices=("incoming", "outgoing", "both"), default="both")
        graph.add_argument("--relation", action="append", dest="relations")
        if command == "recall-code":
            graph.add_argument("--limit", type=int, default=100)
            graph.add_argument("--cursor", help="Continue an unchanged graph/index query")
    args = parser.parse_args(argv)
    if args.command == "remember" and not (args.locations or args.symbols):
        parser.error("remember requires --at or --symbol")
    if args.command not in {"graph", "check-server"} and not all((args.repo_key, args.user_id, args.config)):
        parser.error("--repo-key, --user-id and --config are required for memory commands")
    try:
        if args.metadata_only and args.command in {"remember", "recall"}:
            raise IntegrationError(f"{args.command} requires embeddings and is disabled in metadata-only mode.")
        enola = None
        if args.command not in {"index-status", "reindex", "reconcile", "sync"}:
            if args.backend == "http":
                from .http import HttpEnola

                enola = HttpEnola(args.repo, args.enola_url, args.token_file.read_text(encoding="utf-8"))
            else:
                enola = Enola(args.repo, args.enola)
        if args.command == "check-server":
            if args.backend != "http":
                raise IntegrationError("check-server requires the HTTP backend.")
            print(encoded(enola.check_compatibility()))
            return 0
        if args.command == "graph":
            enola.refresh()
            print(
                encoded(
                    enola.neighborhood(
                        args.locations,
                        max_depth=args.max_depth,
                        max_nodes=args.max_nodes,
                        direction=args.direction,
                        relations=tuple(args.relations or ("calls",)),
                    )
                )
            )
            return 0
        # Keep SDK notices on stderr so stdout is exactly one JSON document.
        with contextlib.redirect_stdout(sys.stderr):
            from mem0 import Memory

            memory = Memory.from_config(json.loads(args.config.read_text(encoding="utf-8")))
            adapter = CodeMemory(
                memory,
                enola,
                user_id=args.user_id,
                repo_key=args.repo_key,
                ledger=args.state_dir / "writes.sqlite",
                metadata_only=args.metadata_only,
            )
            if args.command == "remember":
                result = adapter.remember(
                    args.text,
                    locations=args.locations,
                    symbols=args.symbols,
                    symbol_ids=args.symbol_ids,
                    expected_snapshot_id=args.expected_snapshot_id,
                    expected_commit=args.expected_commit,
                )
            elif args.command == "recall":
                result = adapter.recall(args.query, top_k=args.top_k)
            elif args.command == "recall-code":
                result = adapter.recall_code(
                    args.locations,
                    max_depth=args.max_depth,
                    max_nodes=args.max_nodes,
                    direction=args.direction,
                    relations=tuple(args.relations or ("calls",)),
                    limit=args.limit,
                    cursor=args.cursor,
                )
            elif args.command == "index-status":
                result = adapter.index_status()
            elif args.command == "sync":
                result = adapter.sync(args.memory_ids)
            elif args.command == "reindex":
                result = adapter.reindex(limit=args.limit)
            elif args.command == "reconcile":
                result = adapter.reconcile(args.key, confirm_absent=args.confirm_absent)
            else:
                result = adapter.validate(limit=args.limit)
        print(encoded(result))
        return 0
    except Exception as error:
        print(encoded({"error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
