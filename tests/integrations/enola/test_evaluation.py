"""Evaluation must reject slowdowns and incomparable measurements."""

import copy
import tempfile
import unittest
from pathlib import Path

from integrations.enola.evaluate import compare_reports, relevance, source_location
from mem0.integrations.enola import IntegrationError


class EvaluationTests(unittest.TestCase):
    def report(self):
        return {
            "workload": "same",
            "snapshot_id": "same",
            "scope": ["benchmark", "repo"],
            "embedding_profile": {"provider": "configured"},
            "rounds": 20,
            "corpus": "same",
            "cases": [
                {
                    "name": "graph",
                    "cold_ms": 12,
                    "timing_ms": {"p50": 10, "p95": 15},
                    "calls_per_run": {"mem0.get": 1},
                    "relevance": {"recall_at_k": 1},
                }
            ],
        }

    def test_zero_allowance_rejects_latency_and_call_count_regressions(self):
        baseline = self.report()
        self.assertEqual(compare_reports(copy.deepcopy(baseline), baseline), [])
        current = copy.deepcopy(baseline)
        current["cases"][0]["timing_ms"]["p95"] = 15.01
        current["cases"][0]["calls_per_run"]["mem0.get_all"] = 1
        self.assertEqual(len(compare_reports(current, baseline)), 2)

    def test_different_snapshot_or_workload_is_not_a_performance_comparison(self):
        for field in ("snapshot_id", "workload", "scope", "embedding_profile", "rounds"):
            current = self.report()
            current[field] = "different"
            with self.subTest(field=field), self.assertRaisesRegex(IntegrationError, "not comparable"):
                compare_reports(current, self.report())

    def test_relevance_uses_judged_notes_and_rank(self):
        self.assertEqual(
            relevance(["wrong", "hit"], ["hit", "miss"], 2),
            {
                "precision_at_k": 0.5,
                "recall_at_k": 0.5,
                "reciprocal_rank": 0.5,
            },
        )

    def test_real_source_selector_tracks_line_shifts_and_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "module.py"
            source.write_text("class Store:\n    def add(self):\n        pass\n")
            target = {"file": "module.py", "declaration": "Store.add"}
            self.assertEqual(source_location(root, target), "module.py:2")
            source.write_text("\n\n" + source.read_text())
            self.assertEqual(source_location(root, target), "module.py:4")
            with self.assertRaisesRegex(IntegrationError, "inside"):
                source_location(root, {"file": "../elsewhere.py", "declaration": "add"})
