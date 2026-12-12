"""Regression coverage for the optional ontology pilot's trust boundary."""

import copy
import importlib.util
import unittest
from pathlib import Path

script = Path(__file__).resolve().parents[1] / "scripts/ontology_pilot.py"
spec = importlib.util.spec_from_file_location("ontology_pilot", script)
assert spec and spec.loader
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)


class OntologyPilotTests(unittest.TestCase):
    def setUp(self):
        data = (pilot.ROOT / pilot.SOURCE).read_bytes()
        self.assertEqual(pilot.digest(data), pilot.SOURCE_SHA256)
        self.table, self.expected, self.locations = pilot.project(data)
        self.key = next(iter(self.expected))
        self.fields = {self.key: self.expected[self.key]}
        row_start = self.table.index(self.key)
        row_end = self.table.index("\n", row_start)
        study_start = self.table.index(pilot.STUDY, row_start)

        def locator(start, end, quote_end=None):
            return {
                "verified": True,
                "char_start": start,
                "char_end": end,
                "evidence": self.table[start : quote_end if quote_end is not None else end],
            }

        self.graph = {
            "meta": {"ai_calls": 0, "schema_mode": "strict"},
            "entities": [
                {
                    "id": "condition",
                    "type": "SimulatedCondition",
                    "properties": copy.deepcopy(self.fields[self.key]),
                    "provenance": [locator(row_start, row_start + len(self.key), study_start - 1)],
                },
                {
                    "id": "study",
                    "type": "Study",
                    "properties": {"name": pilot.STUDY},
                    "provenance": [locator(study_start, row_end)],
                },
            ],
            "relations": [
                {
                    "type": "RECORDED_IN",
                    "source_id": "condition",
                    "target_id": "study",
                    "provenance": [locator(row_start, row_end)],
                }
            ],
        }

    def test_projection_preserves_counts_and_known_negative(self):
        self.assertEqual(len(self.expected), 30)
        self.assertEqual(self.expected[self.key]["verdict"], "contradicted")
        self.assertEqual(self.locations[self.key]["json_pointer"], "/findings/0")

    def test_checked_claim_is_linked_back_to_source(self):
        facts = pilot.checked_facts(self.graph, self.table, self.fields, self.locations)
        self.assertEqual(facts, [{**self.fields[self.key], **self.locations[self.key]}])

    def test_never_upgrades_the_published_verdict(self):
        self.graph["entities"][0]["properties"]["verdict"] = "supported"
        with self.assertRaisesRegex(ValueError, "extracted fields differ"):
            pilot.checked_facts(self.graph, self.table, self.fields, self.locations)

    def test_missing_relation_is_not_silently_ignored(self):
        self.graph["relations"].clear()
        with self.assertRaisesRegex(ValueError, "not every condition"):
            pilot.checked_facts(self.graph, self.table, self.fields, self.locations)

    def test_forged_provenance_is_rejected(self):
        self.graph["relations"][0]["provenance"][0]["char_end"] -= 1
        with self.assertRaisesRegex(ValueError, "invalid projected-CSV provenance"):
            pilot.checked_facts(self.graph, self.table, self.fields, self.locations)

    def test_model_call_or_coverage_warning_withholds_index(self):
        for meta in ({"ai_calls": 1}, {"warnings": ["unmapped table"]}, {"partial": True}):
            with self.subTest(meta=meta):
                graph = copy.deepcopy(self.graph)
                graph["meta"].update(meta)
                with self.assertRaisesRegex(ValueError, "complete strict extraction"):
                    pilot.checked_facts(graph, self.table, self.fields, self.locations)
