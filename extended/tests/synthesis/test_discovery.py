"""Inventory real LLVM operations and check how each requests synthesis."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.discover import ROOT, discover, synthesis_requests
from harness.backend import LAYOUT, TRIPLE


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tool = Path(os.environ.get("LC2K_BIN_DIR", ROOT / "build/llvm/bin")) / "lc2k-prepare"

    def test_observed_ir_drives_requests(self):
        config = ROOT / "configs/workloads.json"
        inventory = discover(config, self.tool.resolve(), regenerate=True)
        requests = {row["operation_key"]: row for row in inventory["requests"]}
        self.assertEqual(requests["and"]["occurrence_count"], 2)
        self.assertEqual(requests["or"]["occurrence_count"], 2)
        self.assertEqual(requests["mul:15"]["occurrence_count"], 2)
        self.assertNotIn("mul", requests)
        self.assertNotIn("not", requests)
        self.assertNotIn("nor", requests)
        self.assertNotIn("udiv", requests)
        self.assertEqual(inventory["structured_requests"], [
            {"operation_key": "mul", "occurrence_count": 4, "required_components": ["and"]}])
        rows = inventory["operations"]
        self.assertEqual({r["operation_key"] for r in rows if r["status"] == "outside_model"}, {"udiv"})
        self.assertEqual({r["status"] for r in rows if r["operation_key"] == "mul"}, {"generated_structured"})

        saved = discover(config, self.tool.resolve(), regenerate=False)
        self.assertEqual(saved["requests"], [])
        self.assertEqual(saved["structured_requests"], [])
        summary = saved["summary"]
        self.assertEqual(summary["eligible_keys"], 12)
        self.assertEqual(summary["occurrence_coverage"], 1.0)
        self.assertEqual(summary["solved_occurrences"], summary["eligible_occurrences"])
        self.assertEqual(sum(summary["occurrences_by_status"].values()), len(rows))

    def test_runtime_multiply_alone_requests_its_missing_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "workloads.json"
            config.write_text(json.dumps({"schema_version": 1, "inputs": [
                "tests/synthesis/fixtures/mul-variable.ll"]}))
            inventory = discover(config, self.tool.resolve(), regenerate=True)
        self.assertEqual(inventory["summary"]["eligible_keys"], 1)
        self.assertEqual(inventory["requests"], [{"operation_key": "and", "occurrence_count": 0,
                                                 "required_by": ["mul"]}])
        self.assertEqual(inventory["structured_requests"][0]["occurrence_count"], 1)

    def test_excluded_multiply_never_enqueues_its_component(self):
        row = {"operation_key": "mul", "status": "outside_model", "occurrence_count": 1}
        self.assertEqual(synthesis_requests([row], regenerate=True), ([], []))

    def test_compiler_marks_rejected_envelopes_and_multiply_forms(self):
        cases = [
            ("mul nsw i32 %x, %y", "outside_model", ""),
            ("mul nuw i32 %x, %y", "outside_model", ""),
            ("mul i32 poison, %y", "outside_model", ""),
            ("mul i32 %x, %y", "backend_blocked", "@bad = weak global i32 1, align 4\n"),
        ]
        for expression, status, globals_ir in cases:
            with self.subTest(ir=expression, globals_ir=globals_ir):
                ir = (TRIPLE + LAYOUT + globals_ir + "define i32 @kernel(i32 %x, i32 %y) {\n"
                      + f"  %product = {expression}\n  ret i32 %product\n}}\n")
                result = subprocess.run([self.tool, "--discover", "-"], input=ir, text=True,
                                        capture_output=True, check=True)
                rows = json.loads(result.stdout)["operations"]
                row, = (item for item in rows if item["ir_opcode"] == "mul")
                self.assertEqual(row["status"], status)
                self.assertTrue(row["reason"])
                self.assertFalse(row["candidate_ids"])
