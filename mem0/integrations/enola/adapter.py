"""Import released Enola snapshot artifacts into a configured Mem0 OSS instance."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sysconfig
from pathlib import Path
from typing import Any

from pydantic import BaseModel


class IntegrationError(RuntimeError):
    pass


def encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class Snapshot(BaseModel):
    receipt: dict
    facts: list[dict]
    insights: list[dict]
    flows: list[dict]


def _identity(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def read_snapshot(directory: str | Path) -> Snapshot:
    """Read and validate all evidence before any Mem0 mutation."""
    directory = Path(directory)
    try:
        receipt_bytes = (directory / "receipt.json").read_bytes()
        receipt = json.loads(receipt_bytes)
        if not isinstance(receipt, dict) or receipt.get("format_version") != 1 or not receipt.get("snapshot_id"):
            raise IntegrationError("Unsupported or missing Enola receipt format; expected version 1.")
        hashes = receipt.get("output_hashes")
        if not isinstance(hashes, dict):
            raise IntegrationError("Receipt must include artifact hashes.")
        artifacts = {}
        for filename in ("facts.jsonl", "insights.json", "flows.json"):
            # A disabled flows renderer leaves no contracted flows artifact.
            if filename == "flows.json" and filename not in hashes:
                if "flows" in (receipt.get("renderers") or []):
                    raise IntegrationError("Receipt declares flows but provides no flows artifact hash.")
                continue
            data = (directory / filename).read_bytes()
            if hashes.get(filename) != "sha256:" + hashlib.sha256(data).hexdigest():
                raise IntegrationError(f"{filename} does not match its receipt.")
            artifacts[filename] = (
                [json.loads(line) for line in data.splitlines() if line.strip()]
                if filename.endswith("jsonl")
                else json.loads(data)
            )
        facts, insights = artifacts["facts.jsonl"], artifacts["insights.json"]
        flow_document = artifacts.get("flows.json", {"flows": []})
        flows = flow_document.get("flows") if isinstance(flow_document, dict) else None
        for records, count_key in ((facts, "fact_count"), (insights, "insight_count"), (flows, None)):
            if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
                raise IntegrationError("Expected arrays of evidence objects.")
            if count_key and receipt.get(count_key) != len(records):
                raise IntegrationError(f"{count_key} does not match its artifact.")
        for fact in facts:
            if not _identity(fact.get("id")) or any(
                not isinstance(fact.get(key), str) or not fact[key] for key in ("kind", "name", "repo")
            ):
                raise IntegrationError("Fact requires a stable ID, kind, name and repository.")
            if "props" in fact and not isinstance(fact["props"], dict):
                raise IntegrationError("Fact properties must be an object.")
            relations = fact.get("relations", [])
            if not isinstance(relations, list):
                raise IntegrationError("Fact relations must be an array.")
            for relation in relations:
                if not isinstance(relation, dict) or any(
                    not isinstance(relation.get(key), str) or not relation[key] for key in ("kind", "target")
                ):
                    raise IntegrationError("Relation requires a kind and target name.")
                if "target_id" in relation and not _identity(relation["target_id"]):
                    raise IntegrationError("Invalid relation target ID.")
        for insight in insights:
            if any(not isinstance(insight.get(key), str) or not insight[key] for key in ("source", "title")):
                raise IntegrationError("Finding requires a source and title.")
            evidence = insight.get("evidence") or []
            if not isinstance(evidence, list) or any(not isinstance(row, dict) for row in evidence):
                raise IntegrationError("Finding evidence must be an array of objects.")
        for flow in flows:
            if not _identity(flow.get("id")) or any(
                not isinstance(flow.get(key), str) or not flow[key] for key in ("name", "repo")
            ):
                raise IntegrationError("Flow requires a stable ID, name and repository.")
        if (directory / "receipt.json").read_bytes() != receipt_bytes:
            raise IntegrationError("Snapshot changed while reading; retry after generation finishes.")
        return Snapshot(receipt=receipt, facts=facts, insights=insights, flows=flows)
    except (OSError, ValueError, TypeError) as error:
        raise IntegrationError(f"Cannot read Enola snapshot: {error}") from error


def generate_snapshot(target: str | Path, *, executable: str | None = None, timeout: int = 600) -> Snapshot:
    """Run Enola against a repository or an existing cluster YAML configuration."""
    target = Path(target).resolve()
    if not target.exists():
        raise IntegrationError(f"Repository or cluster configuration does not exist: {target}")
    override = executable or os.environ.get("ENOLA_PATH")
    scripts = Path(sysconfig.get_path("scripts")) / ("enola.exe" if os.name == "nt" else "enola")
    if override:
        binary = shutil.which(override)
    else:
        binary = str(scripts) if scripts.is_file() else shutil.which("enola")
    if not binary:
        raise IntegrationError("Enola CLI not found; install mem0ai[enola] or set ENOLA_PATH.")
    cwd = target if target.is_dir() else target.parent
    try:
        result = subprocess.run(
            [binary, "--generate", "--force", str(target)],
            cwd=cwd,
            env=dict(os.environ, ENOLA_NO_UPDATE_CHECK="1", ENOLA_NO_PROMPTS="1"),
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise IntegrationError(f"Enola generation failed: {error}") from error
    if result.returncode:
        raise IntegrationError(f"Enola exited {result.returncode}: {result.stderr[-2000:]}")
    outputs = re.findall(r"^\s*Output:\s+(.+)$", result.stderr, re.MULTILINE)
    if len(outputs) != 1:
        raise IntegrationError("Enola did not report one output directory; no old snapshot was used.")
    directory = Path(outputs[0].strip())
    return read_snapshot(directory if directory.is_absolute() else cwd / directory)


def _records(snapshot: Snapshot) -> dict[str, tuple[str, str, str]]:
    """Map evidence to searchable text plus lossless JSON metadata."""
    groups: dict[str, list[dict]] = {}
    for fact in snapshot.facts:
        groups.setdefault("fact:" + fact["id"], []).append(fact)
    for finding in snapshot.insights:
        # Descriptive changes update the finding; evidence identifies its subject.
        subjects = sorted(
            {encoded({k: row[k] for k in ("fact_id", "fact") if k in row}) for row in finding.get("evidence") or []}
        )
        key = encoded([finding["source"], finding["title"], subjects])
        identity = "insight:" + hashlib.sha256(key.encode()).hexdigest()
        groups.setdefault(identity, []).append(finding)
    for flow in snapshot.flows:
        groups.setdefault("flow:" + flow["id"], []).append(flow)
    records = {}
    for identity, rows in groups.items():
        # Multiple declarations can share a fact ID. Preserve every distinct
        # record, including conflicting properties, locations and typed edges.
        payload = encoded(sorted({encoded(row): row for row in rows}.values(), key=encoded))
        first = rows[0]
        kind = first["kind"] if identity.startswith("fact:") else identity.split(":", 1)[0]
        name = first.get("name", first.get("title", ""))
        records[identity] = (kind, f"{kind}: {name}\n{payload}", payload)
    records["provenance"] = ("provenance", "Enola snapshot provenance", encoded(snapshot.receipt))
    return records


class EnolaImporter:
    """Store Enola evidence using Mem0's public memory APIs and the caller's models."""

    def __init__(self, memory: Any, *, user_id: str, repo_key: str):
        if not user_id or user_id != user_id.strip() or not repo_key.strip():
            raise IntegrationError("Provide a user ID and stable repository or cluster key.")
        self.memory, self.user_id, self.repo_key = memory, user_id, repo_key

    def filters(self) -> dict:
        return {"user_id": self.user_id, "enola_source": "enola-snapshot", "enola_repo_key": self.repo_key}

    def import_repository(self, target: str | Path, *, prune: bool = False, limit: int = 100000) -> dict:
        """Generate a repository or configured cluster, then import it."""
        return self._import(generate_snapshot(target), prune=prune, limit=limit)

    def import_snapshot(self, directory: str | Path, *, prune: bool = False, limit: int = 100000) -> dict:
        return self._import(read_snapshot(directory), prune=prune, limit=limit)

    def _import(self, snapshot: Snapshot, *, prune: bool = False, limit: int = 100000) -> dict:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise IntegrationError("Import limit must be a positive integer.")
        records = _records(snapshot)
        response = self.memory.get_all(filters=self.filters(), top_k=limit + 1)
        items = response.get("results") if isinstance(response, dict) else None
        if not isinstance(items, list):
            raise IntegrationError("Expected a Mem0 results array.")
        if len(items) > limit or len(records) > limit:
            raise IntegrationError("Import limit exceeded; increase limit before importing. No writes performed.")
        existing = {}
        for item in items:
            metadata = item.get("metadata") if isinstance(item, dict) else None
            if (
                not isinstance(metadata, dict)
                or not item.get("id")
                or item.get("user_id") != self.user_id
                or any(metadata.get(key) != value for key, value in self.filters().items() if key != "user_id")
                or not isinstance(metadata.get("enola_id"), str)
                or not metadata["enola_id"]
                or metadata["enola_id"] in existing
            ):
                raise IntegrationError("Mem0 returned malformed, duplicate or out-of-scope imported records.")
            existing[metadata["enola_id"]] = item
        counts = {"added": 0, "updated": 0, "unchanged": 0, "deleted": 0}
        for identity, (kind, text, payload) in records.items():
            metadata = {
                "enola_source": "enola-snapshot",
                "enola_repo_key": self.repo_key,
                "enola_id": identity,
                "enola_kind": kind,
                "enola_snapshot_id": snapshot.receipt["snapshot_id"],
                "enola_data": payload,
            }
            old = existing.get(identity)
            if old is None:
                result = self.memory.add(text, user_id=self.user_id, metadata=metadata, infer=False)
                saved = result.get("results") if isinstance(result, dict) else None
                if (
                    not isinstance(saved, list)
                    or len(saved) != 1
                    or not isinstance(saved[0], dict)
                    or not saved[0].get("id")
                ):
                    raise IntegrationError("Mem0 did not confirm one imported record; inspect Mem0 before retrying.")
                counts["added"] += 1
            elif old.get("memory") != text or any(old["metadata"].get(k) != v for k, v in metadata.items()):
                # Provenance-only changes do not request another embedding.
                self.memory.update(old["id"], text=text if old.get("memory") != text else None, metadata=metadata)
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1
        if prune:
            for identity in existing.keys() - records.keys():
                self.memory.delete(existing[identity]["id"])
                counts["deleted"] += 1
        return {"snapshot_id": snapshot.receipt["snapshot_id"], **counts}
