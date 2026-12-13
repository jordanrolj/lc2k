"""Independent hostile-input checks for the offline pool/export trust boundary.

The one-NOR NOT sequence below is a hand-derived test fixture, never a search
seed. Digests and identity records are reconstructed here rather than using the
production candidate_identity/stable_digest functions under test.
"""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from synth.cli import INPUT_FILES, verify_pool
from synth.semantics import ISA_SPEC_HASH, source_expression, source_spec_hash
from synth.verify import PINNED_Z3_VERSION, build_query, verify_candidate

ROOT = Path(__file__).resolve().parents[2]


def stable_digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


class PoolTrustTests(unittest.TestCase):
    def setUp(self):
        # Export manifests use repository-relative paths, so temporary artifacts
        # belong in ignored build/, never the maintained generated directory.
        (ROOT / "build").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="pool-test-", dir=ROOT / "build")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.recipes = self.base / "recipes"
        self.export = self.base / "export"
        self.recipes.mkdir()
        self.config_path = self.base / "config.json"
        self.config = json.loads((ROOT / "configs/search.json").read_text())
        self.config_path.write_text(json.dumps(self.config) + "\n")
        self.config_hash = stable_digest(self.config)
        self.requests_path = self.base / "requests.json"
        self.requests_path.write_text(json.dumps({"schema_version": 1,
                                               "requests": [{"operation_key": "not"}]}))
        self.candidate = self.make_candidate([("NOR", 1, 1)], 2)
        self.pool = {"schema_version": 1, "config": self.config,
                     "search_config_hash": self.config_hash,
                     "requests_sha256": hashlib.sha256(self.requests_path.read_bytes()).hexdigest(),
                     "requests_path": self.requests_path.relative_to(ROOT).as_posix(),
                     "generator_file_hashes": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                               for name in INPUT_FILES if name != "configs/search.json"},
                     "searches": [], "verification_attempts": [],
                     "candidates": [self.candidate]}
        self.save_pool()

    def make_candidate(self, instructions, output, *, costs=None, key="not"):
        identity = {"schema_version": 1, "operation_key": key, "word_bits": 32,
                    "input_order": ["x0", "x1"] if key == "and" else ["x0"], "available_constants": [0],
                    "instructions": [list(step) for step in instructions],
                    "output_value": output, "source_expression": source_expression(key),
                    "source_spec_hash": source_spec_hash(key), "isa_spec_hash": ISA_SPEC_HASH,
                    "search_config_hash": self.config_hash}
        candidate_id = stable_digest(identity)
        query = build_query(key, instructions, output,
                            timeout_ms=self.config["verification_timeout_ms"])
        relative_query = f"queries/{candidate_id}.smt2"
        path = self.recipes / relative_query
        path.parent.mkdir(exist_ok=True)
        path.write_text(query)
        proof = verify_candidate(key, instructions, output, config_hash=self.config_hash,
                                 timeout_ms=self.config["verification_timeout_ms"])
        proof_record = {key: value for key, value in proof.items() if key != "elapsed_seconds"}
        relative_proof = f"proofs/{candidate_id}.json"
        proof_path = self.recipes / relative_proof
        proof_path.parent.mkdir(exist_ok=True)
        proof_path.write_text(json.dumps(proof_record, sort_keys=True, indent=2) + "\n")
        # Both one-step fixtures (NOT and incorrect identity) need one register
        # when x dies, two when x remains live alongside the output.
        costs = costs or {"instruction_count": len(instructions),
                          "register_demand_by_preservation_mask": {"0": 1, "1": 2}}
        return {**identity, **costs, "candidate_id": candidate_id,
                "verification_status": "unsat", "solver_version": PINNED_Z3_VERSION,
                "query_path": relative_query,
                "proof_path": relative_proof,
                "proof_sha256": hashlib.sha256(proof_path.read_bytes()).hexdigest(),
                "query_sha256": hashlib.sha256(query.encode()).hexdigest(),
                "generator_commit": "hand-derived-test-fixture", "search_bounds": {},
                "candidates_examined": 1, "stop_reason": "test_fixture",
                "completeness_status": "not_claimed"}

    def save_pool(self):
        (self.recipes / "pool.json").write_text(json.dumps(self.pool) + "\n")

    def cli_export(self):
        return subprocess.run([sys.executable, "-m", "synth.cli", "export",
                               "--recipes", str(self.recipes), "--config", str(self.config_path),
                               "--output", str(self.export)], cwd=ROOT,
                              capture_output=True, text=True)

    def assert_export_rejected(self, *, diagnostic=None):
        result = self.cli_export()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        if diagnostic:
            self.assertIn(diagnostic, result.stderr)
        self.assertFalse((self.export / "LC2KRecipes.inc").exists(), result.stderr)
        self.assertFalse((self.export / "manifest.json").exists(), result.stderr)

    def test_known_correct_fixture_verifies_and_exports(self):
        checked = verify_pool(self.recipes, self.config_path, "z3")
        self.assertEqual(checked["candidates"][0]["candidate_id"], self.candidate["candidate_id"])
        result = self.cli_export()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Fresh UNSAT verification passed", result.stdout)
        manifest = json.loads((self.export / "manifest.json").read_text())
        self.assertEqual(manifest["selected"]["not"]["candidate_id"], self.candidate["candidate_id"])
        self.assertIn(self.candidate["candidate_id"], (self.export / "LC2KRecipes.inc").read_text())

    def test_tampered_source_and_isa_hashes_are_rejected(self):
        baseline = copy.deepcopy(self.pool)
        for field in ("source_spec_hash", "isa_spec_hash"):
            with self.subTest(field=field):
                self.pool = copy.deepcopy(baseline)
                self.pool["candidates"][0][field] = "0" * 64
                self.save_pool()
                with self.assertRaisesRegex(ValueError, "invalid identity"):
                    verify_pool(self.recipes, self.config_path, "z3")
                self.assert_export_rejected()

    def test_stale_pool_candidate_and_external_configuration_rejected(self):
        baseline = copy.deepcopy(self.pool)
        self.pool["search_config_hash"] = "0" * 64
        self.save_pool()
        self.assert_export_rejected(diagnostic="configuration")
        self.pool = copy.deepcopy(baseline)
        self.pool["candidates"][0]["search_config_hash"] = "0" * 64
        self.save_pool()
        self.assert_export_rejected(diagnostic="invalid identity")
        self.pool = copy.deepcopy(baseline)
        self.save_pool()
        changed_config = dict(self.config)
        changed_config["seed"] ^= 1
        self.config_path.write_text(json.dumps(changed_config))
        self.assert_export_rejected(diagnostic="configuration")

    def test_corrupt_query_digest_and_forged_unsat_query_rejected(self):
        query_path = self.recipes / self.candidate["query_path"]
        query_path.write_text(query_path.read_text() + "; altered evidence\n")
        self.assert_export_rejected(diagnostic="query hash")
        # A hash-consistent false assertion proves only itself. The pool verifier
        # must regenerate the candidate query rather than trust this UNSAT text.
        forged = "(set-logic QF_BV)\n(assert false)\n(check-sat)\n"
        query_path.write_text(forged)
        self.candidate["query_sha256"] = hashlib.sha256(forged.encode()).hexdigest()
        self.save_pool()
        self.assert_export_rejected(diagnostic="fresh proof")

    def test_wrong_semantics_with_regenerated_identity_and_query_cannot_export(self):
        # Every identity, cost, semantic hash, config hash, ID and query digest
        # is current. Only the claimed equivalence is false: x+0 is not NOT x.
        self.pool["candidates"] = [self.make_candidate([("ADD", 1, 0)], 2)]
        self.save_pool()
        self.assert_export_rejected(diagnostic="(sat)")

    def test_duplicate_cost_and_dead_code_tampering_rejected(self):
        baseline = copy.deepcopy(self.pool)
        self.pool["candidates"].append(copy.deepcopy(self.candidate))
        self.save_pool()
        self.assert_export_rejected(diagnostic="duplicate")
        self.pool = copy.deepcopy(baseline)
        self.pool["candidates"][0]["instruction_count"] = 0
        self.save_pool()
        self.assert_export_rejected(diagnostic="costs")
        # Correct NOT plus unused ADD: semantics remain correct, but exporting
        # dead instructions would corrupt the reported local costs.
        dead = self.make_candidate([("NOR", 1, 1), ("ADD", 1, 1)], 2,
                                   costs={"instruction_count": 2,
                                          "register_demand_by_preservation_mask": {"0": 2, "1": 2}})
        self.pool["candidates"] = [dead]
        self.save_pool()
        self.assert_export_rejected(diagnostic="dead instructions")

    def test_noncanonical_numeric_metadata_rejected(self):
        baseline = copy.deepcopy(self.pool)
        cases = [("candidate", "schema_version", True),
                 ("candidate", "instruction_count", 1.0),
                 ("candidate", "available_constants", [False]),
                 ("candidate", "register_demand_by_preservation_mask", {"0": True, "1": 2.0}),
                 ("pool", "schema_version", True)]
        for index, (holder, field, value) in enumerate(cases):
            with self.subTest(holder=holder, field=field, value=value):
                self.pool = copy.deepcopy(baseline)
                target = self.pool if holder == "pool" else self.pool["candidates"][0]
                target[field] = value
                self.export = self.base / f"export-noncanonical-{index}"
                self.save_pool()
                self.assert_export_rejected()

    def test_generator_and_request_provenance_rejected_when_stale(self):
        baseline = copy.deepcopy(self.pool)
        self.pool["generator_file_hashes"]["synth/verify.py"] = "0" * 64
        self.save_pool()
        self.assert_export_rejected(diagnostic="generator file hashes")
        self.pool = baseline
        self.save_pool()
        self.requests_path.write_text(self.requests_path.read_text() + "\n")
        self.assert_export_rejected(diagnostic="request provenance")

    def test_forged_solver_provenance_rejected_with_regenerated_digest(self):
        proof_path = self.recipes / self.candidate["proof_path"]
        proof = json.loads(proof_path.read_text())
        proof["solver_version"] = "0.0.0"
        proof_path.write_text(json.dumps(proof))
        self.candidate["proof_sha256"] = hashlib.sha256(proof_path.read_bytes()).hexdigest()
        self.save_pool()
        self.assert_export_rejected(diagnostic="solver provenance")

    def test_structured_requests_cannot_be_stripped_from_discovery(self):
        requests = json.loads(self.requests_path.read_text())
        requests["structured_requests"] = [{"operation_key": "mul"}]
        self.requests_path.write_text(json.dumps(requests))
        self.pool["requests_sha256"] = hashlib.sha256(self.requests_path.read_bytes()).hexdigest()
        self.pool["structured_requests"] = []
        self.save_pool()
        self.assert_export_rejected(diagnostic="structured request")

    def test_pool_identity_excludes_search_history_and_repository_head(self):
        from synth.cli import pool_identity_hash
        changed = copy.deepcopy(self.pool)
        changed["generator_commit"] = "different-public-checkout-head"
        changed["candidates"][0]["generator_commit"] = "irrelevant-legacy-history"
        changed["candidates"][0]["candidates_examined"] = 12345
        changed["candidates"][0]["stop_reason"] = "different-budget-history"
        changed["candidates"][0]["completeness_status"] = "incomplete"
        self.assertEqual(pool_identity_hash(self.pool["candidates"]),
                         pool_identity_hash(changed["candidates"]))
        changed["candidates"][0]["proof_sha256"] = "0" * 64
        self.assertNotEqual(pool_identity_hash(self.pool["candidates"]),
                            pool_identity_hash(changed["candidates"]))

    def test_required_structured_proof_replay_and_tampering(self):
        candidate = self.make_candidate([("NOR", 1, 1), ("NOR", 2, 2), ("NOR", 3, 4)], 5,
                                        key="and", costs={"instruction_count": 3,
                                            "register_demand_by_preservation_mask": {"0": 2, "1": 3, "2": 3, "3": 4}})
        requests = {"schema_version": 1, "requests": [{"operation_key": "and"}],
                    "structured_requests": [{"operation_key": "mul"}]}
        self.requests_path.write_text(json.dumps(requests))
        self.pool.update(candidates=[candidate], structured_requests=requests["structured_requests"],
                         requests_sha256=hashlib.sha256(self.requests_path.read_bytes()).hexdigest())
        self.save_pool()
        self.assert_export_rejected(diagnostic="proof is missing")
        result = subprocess.run([sys.executable, "-m", "synth.cli", "prove-template",
                                 "--recipes", str(self.recipes), "--config", str(self.config_path)],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        proof_path = self.recipes / "structured/mul32-mask-double-v1/proof.json"
        original = json.loads(proof_path.read_text())
        self.assertEqual(len(original["checks"]), 35)
        self.assertEqual(original["mask_trace"], [pow(2, i, 2**32) for i in range(33)])
        self.assertEqual(original["component_candidates"]["and"], candidate["candidate_id"])
        self.export = self.base / "structured-valid"
        result = self.cli_export()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads((self.export / "manifest.json").read_text())
        self.assertEqual(manifest["structured"]["proof_hash"], hashlib.sha256(proof_path.read_bytes()).hexdigest())
        self.assertEqual(manifest["structured"]["rounds"], 32)

        changed = copy.deepcopy(original)
        changed["component_candidates"]["and"] = "0" * 64
        proof_path.write_text(json.dumps(changed))
        self.export = self.base / "structured-forged-component"
        self.assert_export_rejected(diagnostic="stale")

        changed = copy.deepcopy(original)
        check = next(check for check in changed["checks"] if check["name"] == "round-31")
        query_path = proof_path.parent / check["query_path"]
        old_query = query_path.read_text()
        query_path.write_text(old_query + "; hash-consistent evidence tampering\n")
        check["query_sha256"] = hashlib.sha256(query_path.read_bytes()).hexdigest()
        proof_path.write_text(json.dumps(changed))
        self.export = self.base / "structured-forged-round-query"
        self.assert_export_rejected(diagnostic="stale")

        query_path.write_text(old_query)
        changed = copy.deepcopy(original)
        changed["mask_trace"][1] = 0
        proof_path.write_text(json.dumps(changed))
        self.export = self.base / "structured-false-termination"
        self.assert_export_rejected(diagnostic="stale")


if __name__ == "__main__":
    unittest.main()
