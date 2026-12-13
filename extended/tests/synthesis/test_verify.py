import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from synth.semantics import MASK, evaluate_sequence, source_value
from synth.verify import PINNED_Z3_VERSION, build_query, replay_query, verify_candidate
from synth.mul_template import (TEMPLATE_HASH, ROUNDS, build_round_query,
                                check_mask_trace, mask_trace, verify_template)


class VerifierTests(unittest.TestCase):
    @staticmethod
    def version_result(version=PINNED_Z3_VERSION):
        return subprocess.CompletedProcess(["z3", "-version"], 0,
                                           f"Z3 version {version} - 64 bit\n", "")

    def test_boolean_examples_and_query_replay(self):
        fixtures = [("not", [("NOR", 1, 1)], 2),
                    ("or", [("NOR", 1, 2), ("NOR", 3, 3)], 4),
                    ("and", [("NOR", 1, 1), ("NOR", 2, 2), ("NOR", 3, 4)], 5)]
        for key, sequence, output in fixtures:
            with self.subTest(key=key):
                proof = verify_candidate(key, sequence, output)
                self.assertTrue(proof["accepted"], proof)
                self.assertEqual(proof["status"], "unsat")
                self.assertEqual(proof["solver_version"], PINNED_Z3_VERSION)
                self.assertEqual(proof["query"], build_query(key, sequence, output))
                self.assertEqual(proof["query_sha256"],
                                 hashlib.sha256(proof["query"].encode()).hexdigest())
                replay = replay_query(proof["query"], expected_sha256=proof["query_sha256"])
                self.assertTrue(replay["accepted"], replay)

    def test_zero_length_and_overflow(self):
        for key, sequence, output in [("mul:0", [], 0), ("mul:1", [], 1),
                                      ("mul:2", [("ADD", 1, 1)], 2)]:
            proof = verify_candidate(key, sequence, output)
            self.assertTrue(proof["accepted"], proof)
        self.assertEqual(evaluate_sequence([("ADD", 1, 1)], [MASK], 2), MASK - 1)

    def test_wrong_boolean_yields_reproducible_counterexample(self):
        wrong = [("NOR", 1, 2)]
        proof = verify_candidate("and", wrong, 3)
        self.assertFalse(proof["accepted"])
        self.assertEqual(proof["status"], "sat", proof)
        self.assertIsNotNone(proof["counterexample"], proof)
        self.assertNotEqual(source_value("and", proof["counterexample"]),
                            evaluate_sequence(wrong, proof["counterexample"], 3))

    def test_bad_width_recipe_and_unknown_source_do_not_reach_solver(self):
        with patch("synth.verify.subprocess.run") as run:
            for kwargs in ({"word_bits": 8}, {"output": 3},
                           {"instructions": [("ADD", 1, 9)]}, {"key": "udiv"}):
                options = dict(key="not", instructions=[("NOR", 1, 1)], output=2)
                options.update(kwargs)
                proof = verify_candidate(**options)
                self.assertFalse(proof["accepted"])
                self.assertEqual(proof["status"], "error")
            run.assert_not_called()

    def test_unknown_timeout_exception_and_solver_errors_fail_closed(self):
        failures = [subprocess.CompletedProcess([], 0, "unknown\n", ""),
                    subprocess.CompletedProcess([], 1, "unsat\n", "parse error"),
                    subprocess.CompletedProcess([], 0, "unsat\nsat\n", ""),
                    subprocess.TimeoutExpired("z3", 1), OSError("solver unavailable"),
                    RuntimeError("unexpected solver wrapper failure")]
        for failure in failures:
            with self.subTest(failure=failure), patch("synth.verify.subprocess.run",
                    side_effect=[self.version_result(), failure]):
                proof = verify_candidate("not", [("NOR", 1, 1)], 2)
                self.assertFalse(proof["accepted"], proof)
                self.assertIn(proof["status"], ("unknown", "timeout", "error"))

    def test_wrong_solver_pin_stale_query_and_malformed_query(self):
        with patch("synth.verify.subprocess.run", return_value=self.version_result("0.0.0")):
            proof = verify_candidate("not", [("NOR", 1, 1)], 2)
            self.assertFalse(proof["accepted"])
            self.assertEqual(proof["status"], "error")
        query = build_query("not", [("NOR", 1, 1)], 2)
        with patch("synth.verify.subprocess.run") as run:
            stale = replay_query(query, expected_sha256="0" * 64)
            self.assertFalse(stale["accepted"])
            self.assertEqual(stale["status"], "error")
            run.assert_not_called()
        self.assertFalse(replay_query("(this-is-malformed)\n(check-sat)\n")["accepted"])

    def test_query_and_provenance_persist_exactly(self):
        with tempfile.TemporaryDirectory() as directory:
            query_path = Path(directory) / "not.smt2"
            proof = verify_candidate("not", [("NOR", 1, 1)], 2,
                                     config_hash="f" * 64, query_path=query_path)
            self.assertTrue(proof["accepted"], proof)
            self.assertEqual(query_path.read_text(), proof["query"])
            saved = json.loads(query_path.with_suffix(".json").read_text())
            self.assertEqual(saved["config_hash"], "f" * 64)
            self.assertEqual(saved["isa_spec_hash"], proof["isa_spec_hash"])
            self.assertEqual(saved["source_spec_hash"], proof["source_spec_hash"])


class MultiplicationTemplateTests(unittest.TestCase):
    def component(self, instructions=None, output=5):
        from synth.cli import candidate_identity, stable_digest
        instructions = instructions if instructions is not None else [
            ("NOR", 1, 1), ("NOR", 2, 2), ("NOR", 3, 4)]
        identity = candidate_identity("and", instructions, output, "f" * 64)
        return {**identity, "candidate_id": stable_digest(identity),
                "verification_status": "unsat", "solver_version": PINNED_Z3_VERSION}

    def test_supplied_loop_has_checked_rounds_invariant_and_termination(self):
        proof = verify_template(self.component(), "e" * 64, "f" * 64)
        self.assertEqual(proof["template_hash"], TEMPLATE_HASH)
        self.assertEqual(proof["rounds"], ROUNDS)
        self.assertEqual(len(proof["checks"]), 35)
        self.assertTrue(all(check["status"] == "unsat" for check in proof["checks"]))
        self.assertTrue(check_mask_trace(proof["mask_trace"]))
        self.assertEqual(proof["first_zero_round"], 32)
        self.assertEqual(len(proof["induction_coefficients"]), 32)
        self.assertIn("distributivity", " ".join(proof["induction_argument"]))

    def test_wrong_generated_component_cannot_certify_loop(self):
        with self.assertRaisesRegex(ValueError, "unproved"):
            verify_template(self.component([("NOR", 1, 2)], 3), "e" * 64, "f" * 64)

    def test_wrong_native_round_updates_have_sat_counterexamples(self):
        component = self.component()
        for name in ("accumulator_opcode", "term_opcode", "mask_opcode"):
            with self.subTest(update=name):
                query = build_round_query(31, component["instructions"], component["output_value"],
                                          **{name: "NOR"})
                result = replay_query(query)
                self.assertEqual(result["status"], "sat", result)
                self.assertFalse(result["accepted"])

    def test_wrong_round_count_mask_order_and_stale_component_rejected(self):
        trace = mask_trace()
        self.assertFalse(check_mask_trace(trace[:-1]))
        self.assertFalse(check_mask_trace([1, 0, *trace[2:]]))
        self.assertFalse(check_mask_trace([True, *trace[1:]]))
        component = self.component()
        component["candidate_id"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "identity"):
            verify_template(component, "e" * 64, "f" * 64)

    def test_unknown_round_proof_rejects(self):
        with patch("synth.mul_template.replay_query", return_value={"status": "unknown", "accepted": False}):
            with self.assertRaisesRegex(ValueError, "inconclusive"):
                verify_template(self.component(), "e" * 64, "f" * 64)


if __name__ == "__main__":
    unittest.main()
