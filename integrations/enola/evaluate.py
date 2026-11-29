"""Opt-in evaluation against a real indexed repository and configured embeddings.

Seeding writes only explicitly supplied notes in a dedicated user/repository
scope. Timed runs are read-only. No provider keys or memory text enter reports.
Run inside Docker; see README.md for baseline/candidate comparison commands.
"""

import argparse
import ast
import contextlib
import hashlib
import json
import math
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from mem0 import Memory
from mem0.integrations.enola import CodeMemory, HttpEnola, IntegrationError


def source_location(root, target):
    """Find an actual declaration in the checkout, without hard-coded lines."""
    root = Path(root).resolve()
    path = (root / target["file"]).resolve()
    if not path.is_relative_to(root):
        raise IntegrationError("Evaluation source must stay inside --source-root.")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parts = target["declaration"].split(".")
    parent = tree
    for part in parts:
        matches = [
            node
            for node in parent.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == part
        ]
        if len(matches) != 1:
            raise IntegrationError(f"Evaluation declaration is missing or ambiguous: {target}")
        parent = matches[0]
    return f"{path.relative_to(root).as_posix()}:{parent.lineno}"


def relevance(actual, expected, limit):
    if limit < 1:
        raise IntegrationError("Evaluation k must be positive.")
    actual = actual[:limit]
    expected = set(expected)
    hits = len(set(actual) & expected)
    return {
        "precision_at_k": hits / limit,
        "recall_at_k": hits / len(expected) if expected else 1.0,
        "reciprocal_rank": next((1 / (i + 1) for i, key in enumerate(actual) if key in expected), 0.0),
    }


def compare_reports(current, baseline, max_regression_percent=0):
    """Reject incomparable workloads and measured latency/call-count regressions."""
    if max_regression_percent < 0:
        raise IntegrationError("Regression allowance cannot be negative.")
    for field in ("workload", "snapshot_id", "scope", "embedding_profile", "rounds", "corpus"):
        if current.get(field) != baseline.get(field):
            raise IntegrationError(f"Performance baseline is not comparable: {field} differs.")
    old = {case["name"]: case for case in baseline["cases"]}
    if set(old) != {case["name"] for case in current["cases"]}:
        raise IntegrationError("Performance baseline cases differ.")
    regressions = []
    for case in current["cases"]:
        before = old[case["name"]]
        if case["cold_ms"] > before["cold_ms"] * (1 + max_regression_percent / 100):
            regressions.append(f"{case['name']}: cold recall latency increased")
        for metric in ("p50", "p95"):
            if case["timing_ms"][metric] > before["timing_ms"][metric] * (1 + max_regression_percent / 100):
                regressions.append(f"{case['name']}: {metric} latency increased")
        for call, count in case["calls_per_run"].items():
            if count > before["calls_per_run"].get(call, 0):
                regressions.append(f"{case['name']}: {call} calls increased")
        for metric, value in case["relevance"].items():
            if value < before["relevance"][metric]:
                regressions.append(f"{case['name']}: {metric} decreased")
    return regressions


@contextlib.contextmanager
def count_calls(memory, backend):
    counts = Counter()
    originals = []

    def wrap(owner, name, label):
        original = getattr(owner, name)

        def counted(*args, **kwargs):
            key = "enola." + args[0] if label == "enola" else label
            counts[key] += 1
            return original(*args, **kwargs)

        originals.append((owner, name, original))
        setattr(owner, name, counted)

    wrap(backend, "_call", "enola")
    for method in ("get", "get_all", "search"):
        wrap(memory, method, "mem0." + method)
    try:
        yield counts
    finally:
        for owner, name, original in originals:
            setattr(owner, name, original)


def evaluate(args):
    dataset = json.loads(args.cases.read_text())
    config = json.loads(args.config.read_text())
    workload = hashlib.sha256(json.dumps(dataset, sort_keys=True).encode()).hexdigest()
    backend = HttpEnola(args.repo, args.url, args.token_file.read_text())
    started = time.perf_counter()
    compatibility = backend.check_compatibility() if hasattr(backend, "check_compatibility") else {"available": False}
    preflight_ms = (time.perf_counter() - started) * 1000
    receipt = backend.refresh()
    memory = Memory.from_config(config)
    adapter = CodeMemory(memory, backend, user_id=args.user_id, repo_key=args.repo_key, ledger=args.ledger)
    scope = [args.user_id, args.repo_key]
    if args.seed:
        notes = {}
        for note in dataset["notes"]:
            if note["key"] in notes:
                raise IntegrationError("Duplicate evaluation note key.")
            saved = adapter.remember(note["text"], locations=[source_location(args.source_root, note["target"])])
            notes[note["key"]] = saved["id"]
        args.manifest.write_text(json.dumps({"scope": scope, "notes": notes}, indent=2) + "\n")
        args.manifest.chmod(0o600)
    manifest = json.loads(args.manifest.read_text())
    if manifest["scope"] != scope or set(manifest["notes"]) != {note["key"] for note in dataset["notes"]}:
        raise IntegrationError("Evaluation manifest does not match the requested scope and notes.")
    labels = {value: key for key, value in manifest["notes"].items()}
    report = {
        "workload": workload,
        "snapshot_id": receipt["snapshot_id"],
        "scope": scope,
        "rounds": args.rounds,
        "embedding_profile": {key: value for key, value in config.get("embedder", {}).items() if key == "provider"},
        "preflight_ms": preflight_ms,
        "compatibility": compatibility,
        "cases": [],
        "corpus": hashlib.sha256(json.dumps(manifest["notes"], sort_keys=True).encode()).hexdigest(),
    }
    revision = adapter.index_status()["revision"]
    report["embedding_profile"]["model"] = config.get("embedder", {}).get("config", {}).get("model")
    with count_calls(memory, backend) as calls:
        for case in dataset["cases"]:
            if args.skip_semantic and case["kind"] == "semantic":
                continue
            location = source_location(args.source_root, case["target"]) if case["kind"] == "graph" else None

            def query():
                if case["kind"] == "graph":
                    return adapter.recall_code([location], max_depth=case.get("max_depth", 2), limit=case.get("k", 10))
                if case["kind"] != "semantic":
                    raise IntegrationError("Evaluation kind must be graph or semantic.")
                return adapter.recall(case["query"], top_k=case.get("k", 10))

            started = time.perf_counter()
            query()  # Report the first read separately from steady-state reads.
            cold_ms = (time.perf_counter() - started) * 1000
            calls.clear()
            samples, scores = [], []
            for _ in range(args.rounds):
                started = time.perf_counter()
                result = query()
                samples.append((time.perf_counter() - started) * 1000)
                if result["snapshot_id"] != receipt["snapshot_id"]:
                    raise IntegrationError("Snapshot changed during evaluation; restart on a stable snapshot.")
                if result.get("memory_scan", {}).get("truncated") or result.get("graph", {}).get("stats", {}).get(
                    "truncated"
                ):
                    raise IntegrationError("Evaluation query was truncated; increase bounds before comparing quality.")
                actual = [labels.get(item["id"], "unlabelled:" + item["id"]) for item in result["results"]]
                scores.append(relevance(actual, case["relevant"], case.get("k", 10)))
            ordered = sorted(samples)
            report["cases"].append(
                {
                    "name": case["name"],
                    "kind": case["kind"],
                    "cold_ms": cold_ms,
                    "timing_ms": {
                        "p50": statistics.median(samples),
                        "p95": ordered[math.ceil(len(samples) * 0.95) - 1],
                    },
                    "samples_ms": samples,
                    "calls_per_run": {key: count / args.rounds for key, count in sorted(calls.items())},
                    "relevance": {key: statistics.mean(score[key] for score in scores) for key in scores[0]},
                }
            )
    validation = adapter.validate(limit=1000)
    if validation["truncated"]:
        raise IntegrationError("Evaluation validation was truncated; use a dedicated evaluation scope.")
    checked = {item["id"]: item for item in validation["results"]}
    if adapter.index_status()["revision"] != revision:
        raise IntegrationError("Evaluation corpus changed during measurements; restart.")
    report["refactoring"] = []
    for note in dataset["notes"]:
        item = checked.get(manifest["notes"][note["key"]])
        statuses = sorted({check["status"] for check in item["checks"]}) if item else []
        expected = note.get("expected_status", "current")
        report["refactoring"].append(
            {"note": note["key"], "statuses": statuses, "expected": expected, "passed": statuses == [expected]}
        )
    report["regressions"] = (
        compare_reports(report, json.loads(args.baseline.read_text()), args.max_regression_percent)
        if args.baseline
        else []
    )
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--url", default="http://enola:7341/mcp")
    parser.add_argument("--token-file", type=Path, default=Path("/run/enola/token"))
    parser.add_argument("--config", type=Path, default=Path("/config.json"))
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--repo-key", required=True)
    parser.add_argument("--user-id", default="enola-evaluation")
    parser.add_argument("--ledger", type=Path, default=Path("/data/evaluation.sqlite"))
    parser.add_argument("--manifest", type=Path, default=Path("/data/evaluation-manifest.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--max-regression-percent", type=float, default=0)
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--skip-semantic", action="store_true")
    args = parser.parse_args()
    if args.rounds < 2:
        parser.error("Use at least two measurement rounds.")
    try:
        with contextlib.redirect_stdout(sys.stderr):
            report = evaluate(args)
        print(json.dumps(report, indent=2))
        return int(bool(report["regressions"]) or any(not item["passed"] for item in report["refactoring"]))
    except Exception as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
