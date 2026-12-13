#!/usr/bin/env python3
"""Compile and simulate the frozen Week 3 LC2K selection-policy workload."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import random
import subprocess
import sys
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.tools.check_generated_export import inspect
from harness import assemble
from harness.backend import TOOLS, check_result, compile_ir, execute
from harness.benchmark_mir import check_allocated_spills, check_context
from harness.inputs import input_vectors, variable_input_vectors
from harness.metrics import emitted_metrics, memory_sites
from synth.cli import EXPORT, RECIPES, digest, read_json, select_candidate, stable_digest, write_json

LOCK = ROOT / "results/week3/benchmark-lock.json"
LOCK_SETTINGS = {
    "opt_flags": ["-march=lc2k", "-verify-machineinstrs", "-O2", "-lc2k-synth"],
    "mir_stops": {"scheduled.mir": "-stop-before=greedy", "allocated.mir": "-stop-after=stackmap-liveness"},
    "pipeline": "SelectionDAG and LLVM optimized codegen with greedy register allocation",
    "abi": {"inputs": [1, 2, 3], "return": 1, "allocatable": [1, 2, 3, 4, 6],
            "reserved": [0, 5, 7], "frame_base_word": 61440},
    "preservation": "all recipe inputs",
    "random_inputs_per_workload": 256,
    "input_seed_base": 583, "global_seed_base": 58307,
    "max_steps": 100000,
    "policies": [["synth-count", 0], ["synth-regs", 0], ["synth-regs", 1], ["synth-regs", 2]],
    "program_boundary": "wrapper entry through its HALT, excluding data from static code size",
}
SYNTH_FIXTURES = "tests/synthesis/fixtures/"
BENCH_FIXTURES = "tests/week3/"


@dataclass(frozen=True)
class Workload:
    source: str
    arity: int
    keys: tuple[str, ...]
    reference: Callable
    track: str = "ordinary"
    context: str = ""
    globals: int = 0

    @property
    def name(self):
        return Path(self.source).stem


def scalar(reference):
    return lambda args, _memory: (reference(*args), [])


def checksum(n, x):
    total = 0
    for _ in range(n):
        total = (15 * total + x) & 0xFFFFFFFF
    return total


def pressure(multiplier):
    def reference(args, memory):
        x, a, b = args
        if x == 0:
            return sum(memory), [a, *memory[1:]]
        product = (x * multiplier) & 0xFFFFFFFF
        return sum(~(product | v) for v in (x, a, b, *memory)), [product, *memory[1:]]
    return reference


def variable_extra_live(args, memory):
    product = args[0] * args[1]
    weighted = sum(value * (1 << (5 - i)) for i, value in enumerate(memory))
    return product + sum(args) + weighted, [product + value for value in memory]


WORKLOADS = (
    Workload(SYNTH_FIXTURES + "and.ll", 2, ("and",), scalar(lambda x, y: x & y)),
    Workload(SYNTH_FIXTURES + "or.ll", 2, ("or",), scalar(lambda x, y: x | y)),
    Workload(SYNTH_FIXTURES + "mul-7.ll", 1, ("mul:7",), scalar(lambda x: 7 * x)),
    Workload(SYNTH_FIXTURES + "mul-15.ll", 1, ("mul:15",), scalar(lambda x: 15 * x), context="x-dies"),
    Workload(BENCH_FIXTURES + "mul-15-live.ll", 1, ("mul:15",), scalar(lambda x: ~(15 * x | x)), context="x-survives"),
    Workload(BENCH_FIXTURES + "mul-63.ll", 1, ("mul:63",), scalar(lambda x: 63 * x)),
    Workload(SYNTH_FIXTURES + "mixed-live.ll", 3, ("and", "or", "mul:15"),
             scalar(lambda x, y, z: ((x & y) | z) + 16 * x)),
    Workload(BENCH_FIXTURES + "checksum.ll", 2, ("mul:15",), scalar(checksum)),
    Workload(BENCH_FIXTURES + "pressure-15.ll", 3, ("mul:15",), pressure(15), "pressure", "pressure-4", 1),
    Workload(BENCH_FIXTURES + "pressure-63.ll", 3, ("mul:63",), pressure(63), "pressure", "pressure-5", 2),
    Workload(SYNTH_FIXTURES + "mul-variable.ll", 2, ("and",), scalar(lambda x, y: x * y), "structured", "structured"),
    Workload(SYNTH_FIXTURES + "mul-variable-reuse.ll", 2, ("and",), scalar(lambda x, y: x * x + y), "structured", "structured"),
    Workload(SYNTH_FIXTURES + "mul-variable-live.ll", 3, ("and",), scalar(lambda x, y, z: x * y + x + y + z), "structured", "structured"),
    Workload(SYNTH_FIXTURES + "mul-variable-extra-live.ll", 3, ("and",), variable_extra_live, "structured", "structured", 6),
)


def frozen_cases(workload):
    vectors = variable_input_vectors if workload.track == "structured" else input_vectors
    args = vectors(workload.arity, LOCK_SETTINGS["random_inputs_per_workload"], seed=LOCK_SETTINGS["input_seed_base"])
    if workload.name == "checksum":
        args = [(n % 17, x) for n, x in args]
    elif workload.track == "pressure":
        args = [(6, 7, 11), *args]
    elif workload.track == "structured":
        args = [(6, 7, 11)[:workload.arity], *args]
    globals_rng = random.Random(LOCK_SETTINGS["global_seed_base"] + workload.globals)
    return [{"args": list(values), "memory": [globals_rng.getrandbits(32) for _ in range(workload.globals)]}
            for values in args]


def freeze(manifest, cases):
    files = ["scripts/bench.py", "scripts/build_llvm.py", "scripts/apply_llvm_patches.py", "configs/toolchain.json",
             "harness/__init__.py", "harness/backend.py", "harness/assembler.py",
             "harness/simulator.py", "harness/inputs.py", "harness/metrics.py", "harness/benchmark_mir.py",
             "backend/tools/check_generated_export.py", "backend/generated/manifest.json", "recipes/generated/pool.json"]
    files.extend(str(path.relative_to(ROOT)) for path in (ROOT / "backend/LC2K").rglob("*")
                 if path.name == "CMakeLists.txt" or path.suffix in (".cpp", ".h", ".td", ".cmake", ".in"))
    files.extend(str(path.relative_to(ROOT)) for path in (ROOT / "backend/patches").glob("*.inc"))
    return {"schema_version": 1, "pool_hash": manifest["pool_hash"], "candidate_count": manifest["candidate_count"],
            "toolchain": read_json(ROOT / "configs/toolchain.json"), "settings": LOCK_SETTINGS,
            "files": {name: digest((ROOT / name).read_bytes()) for name in files},
            "workloads": [{"name": w.name, "track": w.track, "language": "LLVM IR", "path": w.source,
                           "source_sha256": digest((ROOT / w.source).read_bytes()), "recipe_keys": list(w.keys),
                           "context": w.context, "cases": len(cases[w.name]),
                           "inputs_sha256": stable_digest(cases[w.name])} for w in WORKLOADS]}


def diagnostics(log, prefix):
    return [json.loads(line[len(prefix):]) for line in log.splitlines() if line.startswith(prefix)]


def check_selection(workload, assembly, log, groups, manifest, mode, allowance):
    records = diagnostics(log, "LC2K_RECIPE ")
    if Counter(r["operation_key"] for r in records) != Counter(workload.keys):
        raise AssertionError(f"unexpected selected operations: {records}")
    structured = workload.track == "structured"
    scope = "structured-mul-component" if structured else "policy"
    for record in records:
        key = record["operation_key"]
        mask = (1 << len(groups[key][0]["input_order"])) - 1
        if structured:
            component_id = manifest["structured"]["component_candidates"][key]
            expected, = (c for c in groups[key] if c["candidate_id"] == component_id)
        else:
            expected = select_candidate(groups[key], mask, mode, allowance)
        fields = {"candidate_id": expected["candidate_id"], "preservation_mask": mask,
                  "instruction_count": expected["instruction_count"], "pool_hash": manifest["pool_hash"],
                  "register_demand": expected["register_demand_by_preservation_mask"][str(mask)],
                  "mode": mode, "extra_instructions": allowance, "selection_scope": scope}
        if any(record.get(field) != value for field, value in fields.items()):
            raise AssertionError(f"unexpected selection for {key}: {record}, expected {fields}")
    structure = diagnostics(log, "LC2K_STRUCTURED ")
    headers = [(line.split()[0], json.loads(line.split("# LC2K_MUL_LOOP ", 1)[1]))
               for line in assembly.splitlines() if "# LC2K_MUL_LOOP " in line]
    if len(structure) != int(structured) or len(headers) != int(structured):
        raise AssertionError("structured selection and the emitted header must agree")
    if structured:
        template = manifest["structured"]
        for field in ("template_id", "source_operation", "template_hash", "proof_hash", "component_candidates", "rounds", "pool_hash"):
            if structure[0].get(field) != template[field]:
                raise AssertionError(f"structured selection disagrees with the verified {field}")
        label, header = headers[0]
        if header["site_id"] != structure[0]["site_id"] or header["label"] != label or header["rounds"] != 32:
            raise AssertionError("structured header does not identify its selected site and 32 rounds")
    return records, structure, headers[0][0] if structured else None


def simulate_case(workload, assembly, case, counts):
    args, memory = case["args"], case["memory"]
    result, program = execute(assembly, args, max_steps=LOCK_SETTINGS["max_steps"],
                              global_words={f"g{i}": v for i, v in enumerate(memory)}, pc_counts=counts)
    expected, output_memory = workload.reference(args, memory)
    check_result(result.registers[1], expected)
    observed_memory = [result.memory[program.symbols[f"g{i}"]] for i in range(len(output_memory))]
    for actual, expected_word in zip(observed_memory, output_memory):
        check_result(actual, expected_word)
    return result, program, observed_memory


def run_workload(workload, cases, mode, allowance, directory, groups, manifest):
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "input.ll"
    source.write_bytes((ROOT / workload.source).read_bytes())
    options = (*LOCK_SETTINGS["opt_flags"][2:], f"-lc2k-synth-policy={mode}", f"-lc2k-extra-instructions={allowance}")
    assembly = compile_ir(source, directory / "kernel.as", extra=options)
    log = read_json(directory / "kernel.as.compile.json")["stderr"]
    records, structure, header = check_selection(workload, assembly, log, groups, manifest, mode, allowance)
    for name, stop in LOCK_SETTINGS["mir_stops"].items():
        compile_ir(source, directory / name, extra=(*options, stop))
        mir_log = read_json(directory / (name + ".compile.json"))["stderr"]
        if diagnostics(mir_log, "LC2K_RECIPE ") != records or diagnostics(mir_log, "LC2K_STRUCTURED ") != structure:
            raise AssertionError("the MIR dump and emitted assembly selected different recipes")
    context = check_context((directory / "scheduled.mir").read_text(), workload.context, records[0]["instruction_count"])
    if workload.track == "structured":
        expected_arguments = {"mul-variable": [], "mul-variable-reuse": [2],
                              "mul-variable-live": [1, 2, 3], "mul-variable-extra-live": [1, 2, 3]}
        if (len(context["globals_across_loop"]) != workload.globals
                or context["arguments_across_loop"] != expected_arguments[workload.name]):
            raise AssertionError(f"structured MIR live-through values differ from the intended context: {context}")
    totals, memory_totals = Counter(), defaultdict(Counter)
    sites, example = None, None
    with (directory / "execution.jsonl").open("w") as observations:
        for index, case in enumerate(cases):
            counts = {}
            observation = {"case": index, **case}
            try:
                result, program, output_memory = simulate_case(workload, assembly, case, counts)
                if index == 0:
                    sites = memory_sites(assembly, program)
                    frames = check_allocated_spills((directory / "allocated.mir").read_text(), sites)
                    write_json(directory / "memory-sites.json", {"spill_slots_word_offsets": frames, "sites": sites})
                if header:
                    pc = program.symbols[header]
                    if program.words[pc] != 0x01C00000 or counts.get(pc) != 32:
                        raise AssertionError("expected 32 executed visits to the structured loop header")
                    observation["loop_header_pc"] = pc
                    observation["loop_rounds"] = counts[pc]
                metrics = emitted_metrics(assembly, result, program, counts, sites=sites)
                observation.update(return_word=result.registers[1], output_memory=output_memory, metrics=metrics)
            except Exception as error:
                observations.write(json.dumps({**observation, "error": str(error), "pcs": counts}) + "\n")
                raise
            observations.write(json.dumps({**observation, "pcs": counts}) + "\n")
            if index == 0:
                example = observation
            totals.update({k: v for k, v in metrics.items() if k.startswith("dynamic_") and isinstance(v, int)})
            for kind, traffic in metrics["dynamic_memory_by_kind"].items():
                memory_totals[kind].update(traffic)
    return {"status": "passed", "workload": workload.name, "track": workload.track,
            "mode": mode, "extra_instructions": allowance, "cases": len(cases),
            "inputs_sha256": stable_digest(cases), "assembly_sha256": digest(assembly.encode()), "selections": records,
            "scheduled_mir_liveness": context, "dynamic_totals": dict(totals), "dynamic_memory_totals": memory_totals,
            "example": example, "structured": structure}


def check_known_spill(directory, cases):
    """Exercise the same true spill and global load before and after a layout change."""
    workload, = (w for w in WORKLOADS if w.name == "pressure-15")
    source = directory / "input.ll"
    assembly = (directory / "kernel.as").read_text()
    default = compile_ir(source, directory / "default.as", extra=tuple(LOCK_SETTINGS["opt_flags"][2:]))
    if assembly != default:
        raise AssertionError("plain -lc2k-synth must still use the count-first policy")
    shifted = assembly.replace("kentry noop\n", "kentry noop\n        noop\n", 1)
    (directory / "shifted.as").write_text(shifted)
    counts, shifted_counts = {}, {}
    result, program, _ = simulate_case(workload, assembly, cases[0], counts)
    after, shifted_program, _ = simulate_case(workload, shifted, cases[0], shifted_counts)
    sites = [s for s in memory_sites(assembly, program) if s["kind"] != "wrapper"]
    shifted_sites = [s for s in memory_sites(shifted, shifted_program) if s["kind"] != "wrapper"]
    if ({s["operation"] for s in sites if s["kind"] == "allocator" and counts.get(s["pc"])} != {"load", "store"}
            or after.steps != result.steps + 1 or len(sites) != len(shifted_sites)):
        raise AssertionError("expected an executed spill and reload and a one-word insertion")
    for before, after in zip(sites, shifted_sites):
        if (before["pc"] + 1 != after["pc"] or any(before[k] != after[k] for k in ("kind", "operation", "frame_index"))
                or counts.get(before["pc"]) != shifted_counts.get(after["pc"])):
            raise AssertionError("memory provenance or execution changed after instruction insertion")
    global_load, = (s for s in sites if s["kind"] == "global" and s["operation"] == "load")
    if counts.get(global_load["pc"]) != 1:
        raise AssertionError("known ordinary global load must execute once")
    kernel = assemble(assembly)
    index = kernel.source_lines[global_load["pc"] - program.symbols["kentry"]] - 1
    lines = assembly.splitlines()
    lines[index] += " # allocator reload slot=0"
    mislabeled = "\n".join(lines) + "\n"
    (directory / "mislabeled.as").write_text(mislabeled)
    try:
        memory_sites(mislabeled, program)
    except AssertionError as error:
        if str(error) != "invalid allocator spill provenance":
            raise
    else:
        raise AssertionError("the spill checker accepted a global load labeled as a reload")
    evidence = {"default_count_first": True, "false_reload_rejected": True, "before": sites, "after": shifted_sites}
    write_json(directory / "spill-relocation.json", evidence)
    return evidence


def check_pairs(rows):
    per_kernel = defaultdict(dict)
    for row in rows:
        per_kernel[row["workload"]][(row["mode"], row["extra_instructions"])] = row
    for name, variants in per_kernel.items():
        count = variants["synth-count", 0]
        for policy, comparison in variants.items():
            if count["inputs_sha256"] != comparison["inputs_sha256"]:
                raise AssertionError(f"{name} used different inputs across policies")
            if policy == ("synth-regs", 0) or count["track"] == "structured":
                if (comparison["assembly_sha256"] != count["assembly_sha256"]
                        or [r["candidate_id"] for r in comparison["selections"]] != [r["candidate_id"] for r in count["selections"]]):
                    raise AssertionError(f"{name} changed a recipe or assembly that must agree between policies")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("synth-count", "synth-regs"), help="default runs the full paired matrix")
    parser.add_argument("--extra-instructions", type=int, choices=(0, 1, 2))
    parser.add_argument("--lock", type=Path, default=LOCK)
    parser.add_argument("--freeze", action="store_true", help="create a lock for a new benchmark revision")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.extra_instructions is not None and args.mode != "synth-regs":
        parser.error("--extra-instructions requires --mode synth-regs")
    manifest = read_json(EXPORT / "manifest.json")
    integrity = inspect(ROOT)
    if not integrity["valid"] or not integrity["structured_valid"]:
        raise SystemExit("build and verify the frozen straight-line and structured exports first")
    cases = {w.name: frozen_cases(w) for w in WORKLOADS}
    expected = freeze(manifest, cases)
    if args.freeze:
        if args.lock.exists() and read_json(args.lock) != expected:
            raise SystemExit("choose a new --lock path when freezing a changed experiment")
        write_json(args.lock, expected)
        print(f"Frozen {len(WORKLOADS)} workloads in {args.lock}")
        return
    if read_json(args.lock) != expected:
        raise SystemExit("benchmark files, settings or inputs do not match the frozen lock")
    version = subprocess.check_output([TOOLS / "llc", "--version"], text=True)
    if expected["toolchain"]["llvm"]["version"] not in version or "lc2k" not in version:
        raise SystemExit("benchmark requires the pinned LC2K LLVM build")
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    directory = (args.output or ROOT / "build/logs" / ("week3-bench-" + stamp)).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    pairs = LOCK_SETTINGS["policies"]
    if args.mode:
        allowance = 0 if args.mode == "synth-count" else (1 if args.extra_instructions is None else args.extra_instructions)
        pairs = [[args.mode, allowance]]
    groups = defaultdict(list)
    for candidate in read_json(RECIPES / "pool.json")["candidates"]:
        groups[candidate["operation_key"]].append(candidate)
    summary = {"schema_version": 1, "lock_sha256": stable_digest(expected), "pool_hash": manifest["pool_hash"],
               "policies": pairs, "workloads": [], "checks": {}}
    write_json(directory / "run.json", {"started_utc": stamp, "command": [sys.executable, *sys.argv], "host": platform.platform(),
                                        "llc_version": version, "llc_sha256": digest((TOOLS / "llc").read_bytes()),
                                        "repository_commit": revision.stdout.strip() or None,
                                        "dirty": bool(dirty.stdout) if dirty.returncode == 0 else None,
                                        "lock_sha256": summary["lock_sha256"], "pool_hash": summary["pool_hash"]})
    write_json(directory / "benchmark-lock.json", expected)
    write_json(directory / "inputs.json", cases)
    print(f"Benchmark evidence: {directory}", flush=True)
    try:
        for mode, allowance in pairs:
            for workload in WORKLOADS:
                path = directory / f"{mode}-{allowance}" / workload.name
                try:
                    row = run_workload(workload, cases[workload.name], mode, allowance, path, groups, manifest)
                except Exception as error:
                    row = {"workload": workload.name, "mode": mode, "extra_instructions": allowance,
                           "status": "failed", "error": str(error)}
                summary["workloads"].append(row)
                print(f"{row['status']}: {mode} Δ={allowance} {workload.name}", flush=True)
        if any(r["status"] != "passed" for r in summary["workloads"]):
            raise AssertionError("one or more workloads failed; see comparison.json and per-workload evidence")
        if not args.mode:
            check_pairs(summary["workloads"])
            summary["checks"]["delta_zero_matches_count"] = True
            summary["checks"]["structured_recipe_and_assembly_match_across_policies"] = True
        if ["synth-count", 0] in pairs:
            summary["checks"]["spill_trace"] = check_known_spill(directory / "synth-count-0/pressure-15", cases["pressure-15"])
    finally:
        write_json(directory / "comparison.json", summary)
    print(f"{sum(r['cases'] for r in summary['workloads']):,} simulator executions passed")


if __name__ == "__main__":
    main()
