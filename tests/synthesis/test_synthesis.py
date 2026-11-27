"""Negative and invariant checks that complement the paired benchmark."""

import copy
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from harness import assemble
from harness.backend import wrap
from synthesis import measure, recipes
from scripts import benchmark_synthesis as bench

ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((ROOT / "configs/synthesis.json").read_text())
PROOFS = json.loads(bench.PROOFS.read_text())
TOOLS = Path(os.environ.get("LC2K_BIN_DIR", bench.TOOLS))
Z3 = os.environ.get("Z3", "z3")


class ProofTests(unittest.TestCase):
    def test_proofs_and_generated_header(self):
        records = recipes.replay(PROOFS, CONFIG, Z3)
        self.assertEqual(recipes.header(records), (ROOT / "backend/LC2K/LC2KRecipePool.inc").read_text())
        self.assertEqual({r["operation"] for r in records}, {"and", "or", "mul:15"})
        for operation in ("and", "or", "mul:15"):
            self.assertGreater(len(recipes.frontier([r for r in records if r["operation"] == operation])), 1)

    def test_stale_configuration_and_stale_query_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "stale proof bundle hashes"):
            recipes.replay(PROOFS, {**CONFIG, "seed": 0}, Z3)
        changed = copy.deepcopy(PROOFS)
        changed["recipes"][0]["query"] = "(assert false)\n(check-sat)\n"
        with self.assertRaisesRegex(ValueError, "stale or duplicate"):
            recipes.replay(changed, CONFIG, Z3)

    def test_sat_recipe_is_rejected_even_with_fresh_hashes(self):
        bad = recipes.candidate("and", [["ADD", 0, 1]], CONFIG, recipes.solver_version(Z3))
        self.assertEqual(recipes.solve(Z3, bad["query"], CONFIG["solver_timeout_ms"]), "sat")
        with self.assertRaisesRegex(ValueError, "proof replay failed"):
            recipes.replay({**PROOFS, "recipes": [bad]}, CONFIG, Z3)

    def test_runtime_invariants_at_every_round(self):
        cap = recipes.MASK
        for x, y in itertools.product(recipes.EDGE, repeat=2):
            total, addend, mask = 0, x, 1
            for i in range(32):
                self.assertEqual(mask, 1 << i)
                self.assertEqual(addend, x * (1 << i) & cap)
                self.assertEqual(total, x * (y % (1 << i)) & cap)
                if y & mask:
                    total = (total + addend) & cap
                addend, mask = (2 * addend) & cap, (2 * mask) & cap
            self.assertEqual(mask, 0)
            self.assertEqual(total, x * y & cap)


class PipelineRejections(unittest.TestCase):
    def compile(self, source, *flags):
        return subprocess.run([str(TOOLS / "llc"), "-march=lc2k", "-verify-machineinstrs",
                               *flags, str(bench.FIXTURES / source), "-o", os.devnull],
                              capture_output=True, text=True, timeout=30)

    def test_week1_and_flagged_multiply_are_rejected(self):
        default = self.compile("and.ll")
        self.assertNotEqual(default.returncode, 0)
        self.assertIn("unsupported IR: instruction 'and'", default.stderr)
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory) / "flagged.ll"
            src.write_text((bench.FIXTURES / "multiply.ll").read_text().replace("mul i32", "mul nsw i32"))
            flagged = self.compile(src, "-lc2k-synthesis=count-first")
            self.assertNotEqual(flagged.returncode, 0)
            self.assertIn("overflow flags", flagged.stderr)
            found = self.discover(src)[0]
            self.assertEqual(found["classification"], "unsupported")
            self.assertEqual(found["flags"], ["nsw"])

    def discover(self, source):
        return json.loads(subprocess.check_output([str(TOOLS / "lc2k-prepare"), "--discover",
                                                   str(bench.FIXTURES / source)], text=True))

    def test_missing_rule_is_discovered_and_rejected(self):
        op = self.discover("missing.ll")[0]
        self.assertEqual(op["classification"], "synthesis-eligible")
        self.assertEqual(op["recipe_key"], "mul:17")
        self.assertTrue(op["search_request"])
        self.assertEqual(op["constants"], [{"position": 1, "value": "17"}])
        missing = self.compile("missing.ll", "-lc2k-synthesis=count-first")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("missing verified rule for mul:17 at b0i0", missing.stderr)

    def test_force_enforces_cutoff_and_uses_positive_allowance(self):
        record = next(r for r in PROOFS["recipes"] if r["operation"] == "or" and r["length"] == 3)
        opts = ("-lc2k-synthesis=register-first", "-lc2k-synthesis-trace",
                "-lc2k-synthesis-force=b0i0=" + record["id"])
        rejected = self.compile("or.ll", *opts, "-lc2k-synthesis-delta=0")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("outside the delta bound", rejected.stderr)
        accepted = self.compile("or.ll", *opts, "-lc2k-synthesis-delta=1")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        row, = measure.trace_rows(accepted.stderr, "LC2K_SELECT ")
        self.assertEqual(row["id"], record["id"])
        self.assertTrue(row["forced"])
        with tempfile.TemporaryDirectory() as directory:
            compiled = bench.compile_workload("or", "register-first", 1, "b0i0=" + record["id"],
                                              json.loads(bench.CONFIG.read_text()), TOOLS,
                                              Path(directory), self.discover("or.ll"))
            for x, y in itertools.product(recipes.EDGE, repeat=2):
                row = bench.test_case(compiled["assembly"], compiled["spills"], [],
                                      {"args": [x, y], "memory": []}, (x | y, [], []), 1000)
                self.assertEqual(row["status"], "pass", row)

    def test_trace_rejects_global_load_disguised_as_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            out = bench.compile_workload("and-pressure", "count-first", 0, None,
                                         json.loads(bench.CONFIG.read_text()), TOOLS,
                                         directory, self.discover("and-pressure.ll"))
            self.assertEqual(out["status"], "pass")
            self.assertTrue(out["spills"]["reload"])
            assembly = out["assembly"]
            program = assemble(wrap(assembly))
            entry = program.symbols["kentry"]
            target = program.symbols["g0"]
            pc = next(pc for pc in program.code_addresses if pc >= entry
                      and program.words[pc] >> 22 & 7 == 2
                      and program.words[pc] >> 19 & 7 == 0 and program.words[pc] & 0xffff == target)
            self.assertNotIn(pc, out["spills"]["reload"])
            trace = measure.trace_rows((directory / "kernel.as.trace").read_text(), "LC2K_ASM ")
            trace.append({"kind": "reload", "word": pc - entry, "slot": 0, "base": 0,
                          "register": program.words[pc] >> 16 & 7, "offset": target})
            with self.assertRaisesRegex(ValueError, "spill trace disagrees"):
                measure.address_map(assembly, trace, (directory / "allocated.mir").read_text(),
                                    (directory / "finalized.mir").read_text())

    def test_wrong_result_and_nonterminating_run_are_logged(self):
        case = {"args": [3], "memory": []}
        no_spills = {"spill": set(), "reload": set()}
        wrong = bench.test_case("kentry jalr 7 4\n", no_spills, [], case, (4, [], []), 100)
        self.assertEqual(wrong["status"], "wrong")
        loop = bench.test_case("kentry beq 0 0 kentry\n", no_spills, [], case, (3, [], []), 20)
        self.assertEqual((loop["status"], loop["steps"]), ("timeout", 20))

    def test_freestanding_c_applications(self):
        manifest = json.loads(bench.MANIFEST.read_text())
        for name in ("dot", "masked-update"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / f"{name}.as"
                command = [str(ROOT / "scripts/compile_c.py"), str(bench.FIXTURES / f"{name}.c"),
                           "--bin-dir", str(TOOLS), "--synthesis", "count-first", "-o", str(output)]
                result = subprocess.run([os.sys.executable, *command], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                assembly = output.read_text()
                for case in manifest["cases"][name]:
                    answer, changed, _ = bench.workloads.expected(name, case)
                    globals_ = dict(zip((f"g{i}" for i in range(len(changed))), case["memory"]))
                    actual, program = bench.execute(assembly, global_words=globals_)
                    self.assertEqual(actual.registers[1], answer)
                    self.assertEqual([actual.memory[program.symbols[key]] for key in globals_], changed)
