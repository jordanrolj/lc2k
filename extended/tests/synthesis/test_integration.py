"""Generated-rule acceptance through real LLVM, assembler, and simulator.

These expected outputs use source-level bitwise/arithmetic expressions. They do
not interpret recipes or import synthesis semantic helpers. Compiler diagnostics
must identify a candidate from the exported, audited pool; correct arithmetic
alone does not establish that the recipe hook was exercised.
Structured multiplication additionally binds the saved loop proof and generated
AND component to emitted selection records, then counts actual header-PC visits
to check all 32 rounds on every tested input.

Standalone:
  python3 tests/synthesis/test_integration.py --random-cases 100
  python3 -m unittest discover -s tests/synthesis -p test_integration.py -v

Optional paths are --bin-dir, --recipes (pool.json or its directory),
--export-manifest and --evidence-dir. Equivalent LC2K_* environment variables
are supported so the repository runner can discover this suite unchanged.
Missing tools, exported recipes, or compiler selection evidence are failures.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from harness import assemble
from harness.backend import check_result, execute
from harness.inputs import input_vectors, variable_input_vectors
from harness.metrics import emitted_metrics
from synth.cli import select_candidate

FIXTURES = Path(__file__).resolve().parent / "fixtures"
HEADER = ('target triple = "lc2k-unknown-none"\n'
          'target datalayout = "e-p:32:32-i32:32-n32-S32"\n')
MASK = 0xFFFFFFFF
MULTIPLIERS = (0, 1, 2, 3, 5, 7, 9, 10, 15)
STRUCTURED_TEMPLATE = "mul32-mask-double-v1"
VARIABLE_FIXTURES = ("mul-variable", "mul-variable-reuse", "mul-variable-live",
                     "mul-variable-extra-live")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def recipe_diagnostics(stderr: str) -> list[dict]:
    return json_diagnostics(stderr, "LC2K_RECIPE ")


def json_diagnostics(text: str, prefix: str) -> list[dict]:
    records = []
    for line in text.splitlines():
        if line.startswith(prefix):
            item = json.loads(line[len(prefix):])
            if not isinstance(item, dict):
                raise AssertionError("selection diagnostic must be a JSON object")
            records.append(item)
    return records


def loop_annotations(assembly: str) -> list[dict]:
    records = []
    marker = "# LC2K_MUL_LOOP "
    for line in assembly.splitlines():
        if marker in line:
            record = json.loads(line.split(marker, 1)[1])
            if not isinstance(record, dict) or record.get("label") != line.split()[0]:
                raise AssertionError("structured loop annotation must label its actual instruction")
            records.append(record)
    return records


class ReferenceCheckerTests(unittest.TestCase):
    def test_wrong_bit_pattern_is_rejected(self):
        with self.assertRaises(AssertionError):
            check_result(0xFFFFFFFE, 0xFFFFFFFF)
        check_result(0, 0xFFFFFFFF + 1)

    def test_fixture_contract_is_explicit(self):
        paths = sorted(FIXTURES.glob("*.ll"))
        expected_names = {"and.ll", "or.ll", "not.ll", "mixed-live.ll", "outside-model.ll"}
        expected_names.update(f"mul-{k}.ll" for k in MULTIPLIERS)
        expected_names.update(name + ".ll" for name in VARIABLE_FIXTURES)
        self.assertEqual({p.name for p in paths}, expected_names,
                         "all admitted integration fixtures must be present")
        for path in paths:
            with self.subTest(path=path.name):
                source = path.read_text()
                self.assertTrue(source.startswith(HEADER), path)
                self.assertEqual(source.count("define i32 @kernel("), 1)

    def test_selection_parser_rejects_malformed_json(self):
        with self.assertRaises(json.JSONDecodeError):
            recipe_diagnostics("LC2K_RECIPE {not-valid-json}\n")


class GeneratedIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin_dir = Path(os.environ.get("LC2K_BIN_DIR", ROOT / "build/llvm/bin"))
        cls.llc = cls.bin_dir / "llc"
        if not cls.llc.is_file():
            raise AssertionError(f"build the pinned LC2K llc first: {cls.llc}")
        cls.pool_path = Path(os.environ.get("LC2K_RECIPE_POOL", ROOT / "recipes/generated/pool.json"))
        if cls.pool_path.is_dir():
            cls.pool_path /= "pool.json"
        cls.export_path = Path(os.environ.get("LC2K_EXPORT_MANIFEST", ROOT / "backend/generated/manifest.json"))
        cls.pool = json.loads(cls.pool_path.read_text())
        cls.export = json.loads(cls.export_path.read_text())
        if not isinstance(cls.pool.get("candidates"), list) or not cls.pool["candidates"]:
            raise AssertionError("integration requires a nonempty generated candidate pool")
        if not isinstance(cls.export.get("selected"), dict) or not cls.export["selected"]:
            raise AssertionError("export manifest must identify its selected generated candidates")
        cls.random_cases = int(os.environ.get("LC2K_SYNTH_TEST_RANDOM_CASES", "100"))
        if not 0 <= cls.random_cases <= 10000:
            raise AssertionError("random-case budget must be between 0 and 10000")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        cls.evidence = Path(os.environ.get("LC2K_SYNTH_EVIDENCE_DIR", ROOT / "build/logs" / ("synthesis-integration-" + stamp)))
        cls.evidence.mkdir(parents=True, exist_ok=True)
        version = subprocess.run([str(cls.llc), "--version"], text=True, capture_output=True)
        if version.returncode or "20.1.8" not in version.stdout or "lc2k" not in version.stdout:
            raise AssertionError("integration requires pinned LLVM 20.1.8 with LC2K registered")
        cls.manifest = {
            "schema_version": 1, "timestamp_utc": stamp,
            "test_script_sha256": sha256(Path(__file__).resolve()),
            "host": platform.platform(), "random_seed_by_arity": {str(i): 583 + i for i in (1,2,3)},
            "structured_global_seed": 58307,
            "random_cases_per_kernel": cls.random_cases, "step_limit": 100000,
            "pool_path": str(cls.pool_path), "pool_file_sha256": sha256(cls.pool_path),
            "pool_hash": cls.export.get("pool_hash"), "export_manifest_sha256": sha256(cls.export_path),
            "mode": "synth-count", "abi": {"arguments": [1,2,3], "result": 1, "reserved": [0,5,7]},
            "llvm_version": version.stdout, "runs": [], "compiles": [],
        }
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True)
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, text=True, capture_output=True)
        cls.manifest.update(repository_commit=revision.stdout.strip() if not revision.returncode else None,
                            dirty=bool(dirty.stdout))
        print(f"Generated integration evidence: {cls.evidence}", flush=True)

    @classmethod
    def tearDownClass(cls):
        (cls.evidence / "manifest.json").write_text(json.dumps(cls.manifest, indent=2) + "\n")

    def compile(self, source: Path, *, stem: str | None = None,
                synthesis: bool = True, extra=(), expect_success=True):
        name = stem or source.stem
        suffix = ".mir" if any(flag.startswith("-stop-") for flag in extra) else ".as"
        destination = self.evidence / (name + suffix)
        command = [str(self.llc), "-march=lc2k", "-verify-machineinstrs"]
        if synthesis:
            command.append("-lc2k-synth")
        command += [*extra, str(source), "-o", str(destination)]
        result = subprocess.run(command, capture_output=True, text=True)
        record = {"command": command, "exit_code": result.returncode,
                  "source_sha256": sha256(source), "stdout": result.stdout,
                  "stderr": result.stderr, "output": str(destination),
                  "output_sha256": sha256(destination) if destination.exists() else None}
        (destination.with_name(destination.name + ".compile.json")).write_text(json.dumps(record, indent=2) + "\n")
        self.manifest["compiles"].append(record)
        if expect_success:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(destination.is_file(), "successful compiler emitted no artifact")
        else:
            self.assertNotEqual(result.returncode, 0, "unsupported input was accepted")
        return result, destination.read_text() if destination.exists() else ""

    def check_selection(self, result, key: str, arity: int):
        records = [r for r in recipe_diagnostics(result.stderr) if r.get("operation_key") == key]
        self.assertTrue(records, f"no actual recipe selection evidence for {key}: {result.stderr}")
        selected = self.export["selected"][key]
        for record in records:
            self.assertEqual(record["candidate_id"], selected["candidate_id"])
            self.assertEqual(record["instruction_count"], selected["instruction_count"])
            self.assertEqual(record["pool_hash"], self.export["pool_hash"])
            self.assertEqual(record["mode"], "synth-count")
            self.assertEqual(record["preservation_mask"], (1 << arity) - 1)
            candidates = [c for c in self.pool["candidates"]
                          if c.get("operation_key") == key and c.get("candidate_id") == record["candidate_id"]]
            self.assertEqual(len(candidates), 1, "selected candidate is absent/duplicated in audited pool")
            self.assertEqual(candidates[0]["instruction_count"], record["instruction_count"])
            self.assertEqual(candidates[0]["verification_status"], "unsat",
                             "only a universally verified candidate may be selected")
        return records

    def check_runtime(self, name: str, assembly: str, arity: int, expected):
        observations = []
        path = self.evidence / (name + ".runtime.json")
        status = "failed"
        try:
            for values in input_vectors(arity, self.random_cases):
                reference = expected(*values) & MASK
                observation = {"inputs": values, "expected": reference}
                observations.append(observation)
                try:
                    result, _ = execute(assembly, values)
                    observation.update(actual=result.registers[1], steps=result.steps,
                                       loads=result.loads, stores=result.stores)
                    check_result(result.registers[1], reference)
                except Exception as error:
                    observation["error"] = str(error)
                    raise
            status = "passed"
        finally:
            path.write_text(json.dumps(observations, indent=2) + "\n")
            self.manifest["runs"].append({"name": name, "cases": len(observations),
                                          "status": status, "evidence": str(path)})

    def check_structured_selection(self, result, assembly):
        exported = self.export.get("structured")
        self.assertIsInstance(exported, dict, "export must include the verified multiplication template")
        self.assertEqual(exported["operation_key"], "mul")
        self.assertEqual(exported["source_operation"], "mul_i32_variable")
        self.assertEqual(exported["template_id"], STRUCTURED_TEMPLATE)
        self.assertEqual(exported["rounds"], 32)
        self.assertEqual(exported["verification_status"], "verified")
        self.assertEqual(exported["pool_hash"], self.export["pool_hash"])
        proof = ROOT / exported["proof_path"]
        self.assertEqual(sha256(proof), exported["proof_hash"], "saved loop proof must match its verified export")
        self.assertEqual(self.export["files"][exported["proof_path"]], exported["proof_hash"])
        self.assertEqual(exported["component_candidates"]["and"], self.export["selected"]["and"]["candidate_id"])
        self.check_selection(result, "and", 2)
        records = json_diagnostics(result.stderr, "LC2K_STRUCTURED ")
        self.assertEqual(len(records), 1, "each fixture must select its one runtime multiplication")
        for record in records:
            for field in ("operation_key", "source_operation", "template_id", "template_hash", "proof_hash", "rounds",
                          "component_candidates", "pool_hash"):
                self.assertEqual(record[field], exported[field], f"structured trace disagrees on {field}")
            self.assertEqual(record["boundary"], "selectiondag-structured-component")
            self.assertTrue(record["site_id"])
        headers = [r for r in loop_annotations(assembly) if r.get("role") == "header"]
        self.assertEqual({r["site_id"] for r in headers}, {r["site_id"] for r in records})
        self.assertEqual(len(headers), 1)
        for header in headers:
            self.assertEqual(header["template_id"], STRUCTURED_TEMPLATE)
            self.assertEqual(header["rounds"], 32)
        return headers

    def check_variable_runtime(self, name, assembly, arity, expected, headers, *, globals_live=False):
        observations, status = [], "failed"
        path = self.evidence / (name + ".runtime.json")
        rng = random.Random(58307)
        try:
            for values in variable_input_vectors(arity, self.random_cases):
                data = [rng.getrandbits(32) for _ in range(6)] if globals_live else []
                globals_input = {f"g{i}": value for i, value in enumerate(data)}
                reference = expected(values, data) & MASK
                observation = {"inputs": values, "global_inputs": data, "expected": reference}
                observations.append(observation)
                counts = {}
                try:
                    result, program = execute(assembly, values, global_words=globals_input, pc_counts=counts)
                    observation.update(actual=result.registers[1], final_pc=result.pc)
                    check_result(result.registers[1], reference)
                    self.assertEqual(result.pc, 7, "multiplication must return to the wrapper HALT")
                    self.assertEqual(sum(counts.values()), result.steps,
                                     "observer must account for every executed instruction, including HALT")
                    rounds = {}
                    for header in headers:
                        pc = program.symbols[header["label"]]
                        self.assertEqual(program.words[pc], 0x01C00000,
                                         "loop header annotation must refer to the emitted label NOOP")
                        rounds[header["site_id"]] = counts.get(pc, 0)
                        self.assertEqual(counts.get(pc, 0), 32,
                                         f"runtime inputs {values}: multiplication did not execute 32 rounds")
                    if globals_live:
                        for i in range(6):
                            check_result(result.memory[program.symbols[f"g{i}"]], values[0] * values[1] + data[i])
                    observation.update(actual=result.registers[1], rounds=rounds,
                                       metrics=emitted_metrics(assembly, result, program, counts))
                except Exception as error:
                    observation["error"] = str(error)
                    observation["pc_counts"] = counts
                    raise
            status = "passed"
        finally:
            path.write_text(json.dumps(observations, indent=2) + "\n")
            self.manifest["runs"].append({"name": name, "source_operation": "mul_i32_variable",
                                          "template_id": STRUCTURED_TEMPLATE, "cases": len(observations),
                                          "status": status, "evidence": str(path)})

    def test_two_runtime_operand_multiplication(self):
        result, assembly = self.compile(FIXTURES / "mul-variable.ll")
        headers = self.check_structured_selection(result, assembly)
        self.check_variable_runtime("mul-variable", assembly, 2, lambda v,data: v[0] * v[1], headers)

    def test_variable_multiply_operand_reuse_and_live_outs(self):
        specs = (("mul-variable-reuse", 2, lambda v,data: v[0] * v[0] + v[1]),
                 ("mul-variable-live", 3, lambda v,data: v[0] * v[1] + sum(v)))
        for name, arity, expected in specs:
            with self.subTest(fixture=name):
                result, assembly = self.compile(FIXTURES / (name + ".ll"))
                headers = self.check_structured_selection(result, assembly)
                self.check_variable_runtime(name, assembly, arity, expected, headers)

    def test_variable_multiply_extra_live_values(self):
        name = "mul-variable-extra-live"
        result, assembly = self.compile(FIXTURES / (name + ".ll"))
        headers = self.check_structured_selection(result, assembly)
        # Distinct weights expose swapped or overwritten saved values. The
        # initial mutable globals are independent runtime data, not free constants.
        reference = lambda v,data: v[0] * v[1] + sum(v) + sum(x * (1 << (5-i)) for i,x in enumerate(data))
        self.check_variable_runtime(name, assembly, 3, reference, headers, globals_live=True)

    def test_structured_multiplication_precedes_register_allocation(self):
        for name in ("mul-variable", "mul-variable-extra-live"):
            with self.subTest(fixture=name):
                result, mir = self.compile(FIXTURES / (name + ".ll"), stem=name + "-before-ra",
                                           extra=("-stop-after=finalize-isel",))
                records = json_diagnostics(result.stderr, "LC2K_STRUCTURED ")
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0]["template_id"], STRUCTURED_TEMPLATE)
                self.check_selection(result, "and", 2)
                marker = re.search(r"^body:\s*\|\s*\n", mir, flags=re.MULTILINE)
                self.assertIsNotNone(marker)
                body = mir[marker.end():]
                self.assertRegex(body, r"%\d+:gpr\s*=\s*PHI\b", "loop-carried values must remain virtual before allocation")
                self.assertRegex(body, r"%\d+:gpr\s*=\s*(?:ADD|NOR)\b")
                self.assertNotIn("__lc2k_generated_", body)
                self.assertRegex(mir, r"(?m)^\s*hasCalls:\s*false\s*$")
                if name == "mul-variable-extra-live":
                    header = re.search(r"(?m)^\s*bb\..*lc2k\.mul32\.0\.header.*:$", body)
                    self.assertIsNotNone(header, "extra-live context must retain its structured loop header")
                    loads = list(re.finditer(r"(?m)^\s*(%\d+):gpr\s*=\s*LDG\b[^\n]*@live[^\n]*$", body))
                    self.assertEqual(len(loads), 6, "six independent runtime global loads must reach MIR")
                    for load in loads:
                        self.assertLess(load.start(), header.start(), "global input was sunk past the loop entry")
                        self.assertRegex(body[header.end():], re.escape(load.group(1)) + r"(?!\d)",
                                         "global input does not remain live into the loop's continuation")

    def test_dynamic_round_checker_detects_early_exit(self):
        result, assembly = self.compile(FIXTURES / "mul-variable.ll", stem="mul-variable-wrong-loop")
        headers = self.check_structured_selection(result, assembly)
        kernel = assemble(assembly)
        returns = [pc for pc in kernel.code_addresses
                   if ((kernel.words[pc] >> 22) & 7) == 5 and ((kernel.words[pc] >> 19) & 7) == 7]
        self.assertEqual(len(returns), 1, "the plain product fixture has one emitted return")
        exit_label, exit_pc = max(((name, pc) for name, pc in kernel.symbols.items()
                                  if pc in kernel.code_addresses and pc <= returns[0]), key=lambda item:item[1])
        exit_branches = []
        for pc in kernel.code_addresses:
            word = kernel.words[pc]
            if (word >> 22) & 7 != 4:
                continue
            offset = word & 0xFFFF
            offset -= 0x10000 if offset & 0x8000 else 0
            if pc + 1 + offset == exit_pc and ((word >> 19) & 7) != ((word >> 16) & 7):
                exit_branches.append(pc)
        self.assertEqual(len(exit_branches), 1,
                         "locate the actual mask-zero exit gate, allowing a fallthrough loop back edge")
        lines = assembly.splitlines()
        line_index = kernel.source_lines[exit_branches[0]] - 1
        tokens = lines[line_index].split()
        prefix = tokens[0] + " " if tokens[0] in kernel.symbols else "        "
        lines[line_index] = prefix + "beq 0 0 " + exit_label
        corrupt = "\n".join(lines) + "\n"
        (self.evidence / "mul-variable-early-exit.as").write_text(corrupt)
        counts = {}
        bad, program = execute(corrupt, (0, 0), pc_counts=counts)
        actual_rounds = counts.get(program.symbols[headers[0]["label"]], 0)
        # Checking the product or wrapper return alone cannot detect this case.
        check_result(bad.registers[1], 0)
        self.assertEqual(actual_rounds, 1, "the mutation must exit after its first real round")
        with self.assertRaises(AssertionError):
            self.assertEqual(actual_rounds, 32)
        detected = {"detected": True, "inputs": [0,0], "actual_rounds": actual_rounds,
                    "expected_rounds": 32, "actual_product": bad.registers[1], "final_pc": bad.pc}
        (self.evidence / "mul-variable-early-exit.json").write_text(json.dumps(detected, indent=2) + "\n")

    def test_boolean_generated_operations(self):
        for name, reference in (("and", lambda x,y: x & y), ("or", lambda x,y: x | y)):
            with self.subTest(operation=name):
                result, assembly = self.compile(FIXTURES / (name + ".ll"))
                self.check_selection(result, name, 2)
                self.check_runtime(name, assembly, 2, reference)

    def test_constant_multiplications(self):
        for multiplier in MULTIPLIERS:
            with self.subTest(multiplier=multiplier):
                name = f"mul-{multiplier}"
                result, assembly = self.compile(FIXTURES / (name + ".ll"))
                self.check_selection(result, f"mul:{multiplier}", 1)
                self.check_runtime(name, assembly, 1, lambda x, k=multiplier: x*k)

    def test_both_policies_compile_each_generated_operation(self):
        for key in sorted(self.export["selected"]):
            with self.subTest(operation=key):
                candidates = [c for c in self.pool["candidates"] if c["operation_key"] == key]
                arity = len(candidates[0]["input_order"])
                if key.startswith("mul:"):
                    multiplier = int(key.split(":")[1])
                    signed = multiplier if multiplier < 2**31 else multiplier - 2**32
                    inputs, expression = "i32 %x", f"mul i32 %x, {signed}"
                    expected = lambda x: x * multiplier
                else:
                    inputs, expression = "i32 %x, i32 %y", f"{key} i32 %x, %y"
                    expected = {"and": lambda x, y: x & y, "or": lambda x, y: x | y}[key]
                name = "policy-" + key.replace(":", "-")
                source = self.evidence / (name + ".ll")
                source.write_text(HEADER + f"define i32 @kernel({inputs}) {{\n %r = {expression}\n ret i32 %r\n}}\n")
                mask = (1 << arity) - 1
                for mode, allowance in (("synth-count", 0), ("synth-regs", 0), ("synth-regs", 1), ("synth-regs", 2)):
                    compiled, assembly = self.compile(source, stem=f"{name}-{mode}-{allowance}",
                                                      extra=("-O2", f"-lc2k-synth-policy={mode}",
                                                             f"-lc2k-extra-instructions={allowance}"))
                    selected, = recipe_diagnostics(compiled.stderr)
                    candidate = select_candidate(candidates, mask, mode, allowance)
                    self.assertEqual(selected["candidate_id"], candidate["candidate_id"])
                    self.assertEqual(selected["register_demand"], candidate["register_demand_by_preservation_mask"][str(mask)])
                    self.assertEqual(selected["pool_hash"], self.export["pool_hash"])
                    if mode == "synth-count":
                        count_assembly = assembly
                    elif allowance == 0:
                        self.assertEqual(assembly, count_assembly)
                    self.check_runtime(f"{name}-{mode}-{allowance}", assembly, arity, expected)

    def test_live_inputs_survive_multiple_generated_expansions(self):
        result, assembly = self.compile(FIXTURES / "mixed-live.ll")
        for key, arity in (("and",2), ("or",2), ("mul:15",1)):
            self.check_selection(result, key, arity)
        self.check_runtime("mixed-live", assembly, 3, lambda x,y,z: ((x & y) | z) + 15*x + x)

    def test_native_operations_preserved_with_and_without_synthesis(self):
        native = ((ROOT / "tests/backend/identity.ll", 1, lambda x:x),
                  (ROOT / "tests/backend/add.ll", 2, lambda x,y:x+y),
                  (ROOT / "tests/backend/nor.ll", 2, lambda x,y:~(x|y)),
                  (FIXTURES / "not.ll", 1, lambda x:~x))
        for path, arity, reference in native:
            for enabled in (False, True):
                with self.subTest(fixture=path.name, synthesis=enabled):
                    name = "native-" + path.stem + ("-enabled" if enabled else "-default")
                    result, assembly = self.compile(path, stem=name, synthesis=enabled)
                    self.assertEqual(recipe_diagnostics(result.stderr), [], "native case was mislabeled as generated")
                    self.check_runtime(name, assembly, arity, reference)

    def test_expansion_precedes_register_allocation(self):
        for name in ("and", "mul-15"):
            with self.subTest(fixture=name):
                result, mir = self.compile(FIXTURES / (name + ".ll"), stem=name + "-before-ra",
                                           extra=("-stop-after=finalize-isel",))
                self.check_selection(result, "and" if name == "and" else "mul:15", 2 if name == "and" else 1)
                marker = re.search(r"^body:\s*\|\s*\n", mir, flags=re.MULTILINE)
                self.assertIsNotNone(marker, "MIR dump must contain its machine-function body")
                body = mir[marker.end():]
                self.assertRegex(mir, r"(?m)^\s*hasCalls:\s*false\s*$",
                                 "internal recipe marker must not leave a machine call")
                self.assertNotIn("__lc2k_generated_", body,
                                 "recipe marker must be expanded before allocation")
                self.assertRegex(body, r"%\d+:gpr\s*=\s*(?:ADD|NOR)\b",
                                 "generated arithmetic must have virtual results before allocation")

    def test_opt_in_does_not_enable_excluded_semantics(self):
        bodies = {
            "variable-shift": "define i32 @kernel(i32 %x, i32 %y) { %r = shl i32 %x, %y\n ret i32 %r }",
            "divide": "define i32 @kernel(i32 %x, i32 %y) { %r = udiv i32 %x, %y\n ret i32 %r }",
            "poison": "define i32 @kernel() { ret i32 poison }",
            "overflow-flag": "define i32 @kernel(i32 %x) { %r = mul nsw i32 %x, 3\n ret i32 %r }",
            "variable-mul-nsw": "define i32 @kernel(i32 %x, i32 %y) { %r = mul nsw i32 %x, %y\n ret i32 %r }",
            "variable-mul-nuw": "define i32 @kernel(i32 %x, i32 %y) { %r = mul nuw i32 %x, %y\n ret i32 %r }",
            "variable-mul-poison": "define i32 @kernel(i32 %x) { %r = mul i32 %x, poison\n ret i32 %r }",
            "variable-mul-undef": "define i32 @kernel(i32 %x) { %r = mul i32 %x, undef\n ret i32 %r }",
            "foreign-width-multiply": "define i32 @kernel() { %p = mul i64 7, 9\n %r = trunc i64 %p to i32\n ret i32 %r }",
            "foreign-width": "define i32 @kernel(i32 %x) { %r = trunc i64 12 to i32\n ret i32 %r }",
        }
        for name, body in bodies.items():
            with self.subTest(case=name):
                source = self.evidence / ("reject-" + name + ".ll")
                source.write_text(HEADER + body + "\n")
                result, _ = self.compile(source, stem="reject-" + name, expect_success=False)
                self.assertIn("LC2K unsupported IR:", result.stderr)

    def test_generated_rules_require_explicit_opt_in(self):
        for name in ("and", "or", "mul-7", "mul-variable"):
            with self.subTest(fixture=name):
                result, _ = self.compile(FIXTURES / (name + ".ll"), stem="disabled-" + name,
                                          synthesis=False, expect_success=False)
                self.assertIn("LC2K unsupported IR:", result.stderr)

    def test_missing_generated_rule_fails_without_fallback(self):
        missing = next((k for k in (65537, 4294967291, 1073741827)
                        if f"mul:{k}" not in self.export["selected"]), None)
        self.assertIsNotNone(missing, "negative fixture needs a modeled key absent from this frozen pool")
        signed = missing if missing < 0x80000000 else missing - 0x100000000
        source = self.evidence / "missing-rule.ll"
        source.write_text(HEADER + f"define i32 @kernel(i32 %x) {{ %r = mul i32 %x, {signed}\n ret i32 %r }}\n")
        result, _ = self.compile(source, expect_success=False)
        self.assertIn("LC2K", result.stderr)
        self.assertIn("generated rule unavailable", result.stderr.lower())
        self.assertIn(str(missing), result.stderr)

    def test_result_checker_detects_corrupted_generated_computation(self):
        _, assembly = self.compile(FIXTURES / "and.ll", stem="and-mutation")
        lines = assembly.splitlines()
        for index, line in enumerate(lines):
            if line.split()[:1] == ["nor"]:
                lines[index] = line.replace("nor", "add", 1)
                break
        else:
            self.fail("AND fixture has no NOR instruction to corrupt")
        corrupt = "\n".join(lines) + "\n"
        (self.evidence / "and-wrong-operation.as").write_text(corrupt)
        for values in input_vectors(2, 0):
            result, _ = execute(corrupt, values)
            reference = values[0] & values[1]
            if result.registers[1] != reference:
                with self.assertRaises(AssertionError):
                    check_result(result.registers[1], reference)
                (self.evidence / "and-wrong-operation.json").write_text(json.dumps({
                    "detected": True, "inputs": values, "expected": reference,
                    "actual": result.registers[1]}, indent=2) + "\n")
                break
        else:
            self.fail("integration vectors did not detect a corrupted generated computation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--random-cases", type=int)
    parser.add_argument("--bin-dir", type=Path)
    parser.add_argument("--recipes", type=Path)
    parser.add_argument("--export-manifest", type=Path)
    parser.add_argument("--evidence-dir", type=Path)
    args, remaining = parser.parse_known_args()
    for name, value in (("LC2K_SYNTH_TEST_RANDOM_CASES", args.random_cases),
                        ("LC2K_BIN_DIR", args.bin_dir), ("LC2K_RECIPE_POOL", args.recipes),
                        ("LC2K_EXPORT_MANIFEST", args.export_manifest),
                        ("LC2K_SYNTH_EVIDENCE_DIR", args.evidence_dir)):
        if value is not None:
            os.environ[name] = str(value)
    unittest.main(argv=[sys.argv[0], *remaining])


if __name__ == "__main__":
    main()
