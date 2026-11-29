"""Read-only Enola backend using the official MCP Streamable HTTP client."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from .adapter import Enola, IntegrationError, add_graph_fact


class HttpEnola(Enola):
    backend = "http"

    def __init__(self, repo, url, token, timeout=60):
        self.repo = Path(repo)
        if not self.repo.is_absolute():
            raise IntegrationError("HTTP --repo must be the absolute repository path on the Enola server.")
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
            raise IntegrationError("Provide an HTTP(S) MCP endpoint without embedded credentials.")
        if len(token.strip()) < 32:
            raise IntegrationError("An Enola bearer token of at least 32 characters is required.")
        self.url, self.token, self.timeout = url, token.strip(), timeout
        self.receipt = {}
        self._compatibility = None

    def run(self, *args, **kwargs):
        raise IntegrationError("HTTP clients do not execute Enola commands; the operator owns indexing.")

    def _call(self, tool, arguments):
        # Synchronous adapter API. Async applications should call it in a worker
        # thread. The fixed-graph server shares its graph across short sessions.
        async def request():
            import httpx
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client

            async with httpx.AsyncClient(
                headers={"Authorization": "Bearer " + self.token},
                timeout=self.timeout,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                async with streamable_http_client(self.url, http_client=client) as (read, write, _):
                    async with ClientSession(
                        read, write, read_timeout_seconds=timedelta(seconds=self.timeout)
                    ) as session:
                        initialized = await session.initialize()
                        if tool == "__enola_tools__":
                            tools, cursor, seen = [], None, set()
                            while True:
                                page = await session.list_tools(cursor=cursor)
                                tools.extend(item.model_dump(by_alias=True) for item in page.tools)
                                cursor = page.nextCursor
                                if not cursor:
                                    break
                                if cursor in seen:
                                    raise IntegrationError("Enola tool discovery pagination made no progress.")
                                seen.add(cursor)
                            return {"server": initialized.serverInfo.model_dump(), "tools": tools}
                        result = await session.call_tool(tool, arguments)
            content = "\n".join(block.text for block in result.content if getattr(block, "type", None) == "text")
            if result.isError:
                raise IntegrationError(f"Enola {tool}: {content.replace(self.token, '[redacted]')}")
            if result.structuredContent is not None:
                return result.structuredContent
            try:
                return json.loads(content)
            except ValueError as error:
                raise IntegrationError(f"Enola {tool} did not return complete JSON.") from error

        try:
            return asyncio.run(request())
        except IntegrationError:
            raise
        except Exception as error:
            # Never include the configured token in diagnostics.
            raise IntegrationError(
                f"Enola HTTP {tool} failed ({type(error).__name__}); check the endpoint, authentication and server logs."
            ) from error

    def check_compatibility(self, *, force=False):
        """Run once at startup, outside timed reads; cache per backend instance."""
        if self._compatibility is not None and not force:
            return {**self._compatibility, "cached": True}
        self._compatibility = None
        required = {
            "snapshot_receipt": {"output_mode"},
            "locate": {"locations", "names", "stamps"},
            "traverse": {"start", "direction", "relation_kinds", "max_depth", "max_nodes", "output_mode"},
            "query_facts": {"names", "offset", "limit", "output_mode"},
        }
        response = self._call("__enola_tools__", {})
        tools = {item["name"]: item for item in response.get("tools", [])}
        missing = []
        for name, fields in required.items():
            if name not in tools:
                missing.append(name)
            else:
                properties = tools[name].get("inputSchema", {}).get("properties", {})
                missing.extend(f"{name}.{field}" for field in sorted(fields - properties.keys()))
        if missing:
            raise IntegrationError(
                "Incompatible Enola server: missing "
                + ", ".join(missing)
                + ". Required contract: Enola 0.5.4 tools (snapshot_receipt, locate, traverse, query_facts)."
            )
        self._compatibility = {"compatible": True, "server": response.get("server", {}), "cached": False}
        return dict(self._compatibility)

    def refresh(self):
        # Refresh means read current served provenance, never trigger indexing.
        receipt = self._call("snapshot_receipt", {"output_mode": "full"})
        if not isinstance(receipt, dict) or receipt.get("format_version") != 1 or not receipt.get("snapshot_id"):
            raise IntegrationError("Unsupported or missing served receipt.")
        if len(receipt.get("members") or []) > 1 or Path(receipt.get("repo_path", "")) != self.repo:
            raise IntegrationError("The Enola server is not serving the requested single repository.")
        self.receipt = receipt
        return receipt

    def _check_snapshot(self):
        if not self.receipt:
            raise IntegrationError("Read the served receipt before querying.")
        actual = self._call("snapshot_receipt", {"output_mode": "full"})
        if (
            not isinstance(actual, dict)
            or actual.get("snapshot_id") != self.receipt["snapshot_id"]
            or actual.get("repo_path") != self.receipt["repo_path"]
            or actual.get("format_version") != 1
        ):
            raise IntegrationError("The served snapshot changed during this operation; retry.")

    def locate(self, *, locations=None, stamps=None, names=None):
        self._check_snapshot()
        result = {}
        if locations:
            rows = []
            for offset in range(0, len(locations), 500):
                rows.extend(self._call("locate", {"locations": locations[offset : offset + 500]}).get("locations", []))
            result["locations"] = rows
        if stamps:
            rows = []
            for offset in range(0, len(stamps), 500):
                batch = stamps[offset : offset + 500]
                checks = self._call("locate", {"stamps": batch}).get("stamps", [])
                positions = {row.get("i"): row for row in checks}
                if len(checks) != len(batch) or set(positions) != set(range(len(batch))):
                    raise IntegrationError("Enola returned incomplete or duplicate stamp positions.")
                rows.extend({**positions[index], "stamp": stamp} for index, stamp in enumerate(batch))
            result["stamps"] = rows
        if names:
            rows = []
            for offset in range(0, len(names), 500):
                batch = names[offset : offset + 500]
                matches = self._call("locate", {"names": batch}).get("names", [])
                if [row.get("name") for row in matches] != batch:
                    raise IntegrationError("Enola returned incomplete or reordered name results.")
                rows.extend(matches)
            result["names"] = rows
        self._check_snapshot()
        return result

    def _facts(self, names):
        facts = []
        for start in range(0, len(names), 100):
            offset = 0
            while True:
                page = self._call(
                    "query_facts",
                    {"names": names[start : start + 100], "offset": offset, "limit": 500, "output_mode": "full"},
                )
                if not isinstance(page, dict):
                    raise IntegrationError("Enola returned an invalid fact page.")
                records = page.get("facts")
                if records is None and page.get("total") == 0:
                    records = []
                if not isinstance(records, list):
                    raise IntegrationError("Enola returned an invalid fact page.")
                facts.extend(records)
                if not page.get("has_more"):
                    break
                if not records:
                    raise IntegrationError("Enola fact pagination made no progress.")
                offset += len(records)
        return facts

    def _identify_facts(self, facts):
        # query_facts in Enola 0.5.4 returns in-memory facts, without the IDs
        # added by the facts.jsonl exporter. Ask locate for authoritative symbol
        # IDs instead of computing them or treating a graph name as an identity.
        names = sorted({fact["name"] for fact in facts if fact.get("kind") == "symbol" and not fact.get("id")})
        if not names:
            return facts
        identities = {}
        for row in self.locate(names=names)["names"]:
            for symbol in row.get("symbols") or []:
                if symbol.get("id"):
                    key = (symbol.get("repo", ""), symbol.get("name"), symbol.get("file", ""))
                    identities.setdefault(key, set()).add(symbol["id"])
        identified = []
        for fact in facts:
            if fact.get("kind") == "symbol" and not fact.get("id"):
                key = (fact.get("repo", ""), fact.get("name"), fact.get("file", ""))
                matches = identities.get(key, set())
                if len(matches) > 1:
                    raise IntegrationError("Enola returned conflicting identities for the same symbol.")
                if matches:
                    fact = {**fact, "id": next(iter(matches))}
            identified.append(fact)
        return identified

    def neighborhood(self, locations, *, max_depth=2, max_nodes=100, direction="both", relations=("calls",)):
        if not locations or not 1 <= max_depth <= 10 or not 1 <= max_nodes <= 500:
            raise IntegrationError("Provide locations, max_depth 1-10 and max_nodes 1-500.")
        if direction not in {"incoming", "outgoing", "both"} or not relations or any(not r for r in relations):
            raise IntegrationError("Choose incoming, outgoing or both, and relation kinds.")
        self._check_snapshot()
        anchors = self.anchor(locations)
        seed_ids = {anchor["stamp"]["id"] for anchor in anchors}
        if len(seed_ids) > max_nodes:
            raise IntegrationError("max_nodes must accommodate all seed symbols.")
        directions = (
            ("forward", "reverse") if direction == "both" else ("forward",) if direction == "outgoing" else ("reverse",)
        )
        reached, raw_edges, walks = {}, {}, []
        truncated = False
        for name in sorted({anchor["stamp"]["name"] for anchor in anchors}):
            for walk_direction in directions:
                report = self._call(
                    "traverse",
                    {
                        "start": name,
                        "direction": walk_direction,
                        "relation_kinds": list(relations),
                        "max_depth": max_depth,
                        "max_nodes": max_nodes,
                        "output_mode": "full",
                    },
                )
                resolution = report.get("resolution") or {}
                if resolution and resolution.get("matched") != name:
                    raise IntegrationError("Enola traversal did not resolve the exact seed name.")
                if "nodes" not in report or "edges" not in report:
                    raise IntegrationError("Enola returned an incomplete graph traversal.")
                # Go's encoding/json emits nil slices as null. An isolated
                # symbol therefore has edges:null, which is a valid empty walk.
                walk_nodes = report["nodes"] if report["nodes"] is not None else []
                walk_edges = report["edges"] if report["edges"] is not None else []
                if not isinstance(walk_nodes, list) or not isinstance(walk_edges, list):
                    raise IntegrationError("Enola returned an incomplete graph traversal.")
                walks.append({"start": name, "direction": walk_direction, "stats": report.get("stats", {})})
                truncated |= bool(report.get("stats", {}).get("truncated"))
                for node in walk_nodes:
                    previous = reached.get(node["name"])
                    if previous is None or node["depth"] < previous["depth"]:
                        reached[node["name"]] = node
                for edge in walk_edges:
                    raw_edges[(edge["source"], edge["target"], edge["kind"])] = edge
        for anchor in anchors:
            name = anchor["stamp"]["name"]
            reached.setdefault(name, {"name": name, "depth": 0})
        nodes, by_name = {}, {}
        for fact in self._identify_facts(self._facts(sorted(reached))):
            if not fact.get("id") or fact.get("name") not in reached:
                continue
            node = add_graph_fact(nodes, fact)
            reached_node = reached[fact["name"]]
            node.update({"depth": reached_node["depth"], "via": None, "graph_name": fact["name"]})
            for key in ("through_interface", "conflated", "declarations", "declarations_total"):
                if key in reached_node:
                    node[key] = reached_node[key]
            by_name.setdefault(fact["name"], set()).add(fact["id"])
        if not seed_ids.issubset(nodes):
            raise IntegrationError("The served graph did not return every seed fact identity.")
        ordered = sorted(nodes, key=lambda key: (nodes[key]["depth"], key not in seed_ids, nodes[key]["name"], key))
        truncated |= len(ordered) > max_nodes
        kept = set(ordered[:max_nodes])
        edges, unresolved = [], []
        for edge in raw_edges.values():
            sources = by_name.get(edge["source"], set()) & kept
            targets = by_name.get(edge["target"], set()) & kept
            if not sources or not targets:
                if not by_name.get(edge["source"]) or not by_name.get(edge["target"]):
                    unresolved.append({**edge, "reason": "server_node_without_fact_identity"})
                continue
            for source in sorted(sources):
                for target in sorted(targets):
                    # Enola traverses graph names, which can stand for overloads.
                    # Keep that precision explicit when mapping to fact IDs.
                    edges.append(
                        {
                            "source": source,
                            "target": target,
                            "kind": edge["kind"],
                            "precision": "graph_name",
                            "source_name": edge["source"],
                            "target_name": edge["target"],
                        }
                    )
        self._check_snapshot()
        return {
            "seeds": anchors,
            "direction": direction,
            "relations": sorted(set(relations)),
            "nodes": [nodes[key] for key in ordered[:max_nodes]],
            "edges": edges,
            "unresolved_edges": unresolved,
            "snapshot_id": self.receipt["snapshot_id"],
            "generated_at": self.receipt.get("generated_at"),
            "snapshot_source": "http",
            "quality": self.receipt.get("quality", {}),
            "stats": {
                "max_depth": max_depth,
                "max_nodes": max_nodes,
                "node_count": len(kept),
                "truncated": truncated,
                "walks": walks,
                "backend": "http",
                "direction_semantics": "union_of_directional_walks",
                "unresolved_scope": "returned_server_walks",
                "depth_limited": None,
            },
        }
