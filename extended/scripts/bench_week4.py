#!/usr/bin/env python3
"""Run frozen, paired LC2K application kernels and individual recipe sweeps."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import random
from statistics import median
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.tools.check_generated_export import inspect
from harness.backend import TOOLS, check_result, compile_ir, execute
from harness.benchmark_mir import check_allocated_spills, check_context, scheduled_blocks
from harness.inputs import input_vectors, variable_input_vectors
from harness.metrics import emitted_metrics, memory_sites
from scripts.bench import LOCK_SETTINGS, WORKLOADS, diagnostics
from scripts.verify_week4 import prototype_proofs
from scripts.week4_workloads import Workload, sweep_mir_context, sweep_workloads, workloads
from synth.cli import EXPORT, RECIPES, digest, read_json, select_candidate, stable_digest, write_json
from synth.verify import PINNED_Z3_VERSION

LOCK = ROOT / "results/week4/benchmark-lock.json"
CASE_COUNTS = {"smoke": 100, "full": 1000}
FLAGS = tuple(LOCK_SETTINGS["opt_flags"][2:])
POLICIES = tuple((name, allowance) for name, allowance in LOCK_SETTINGS["policies"])
MAX_STEPS = LOCK_SETTINGS["max_steps"]
TIMING_REPETITIONS = 5
SEED = 583


def controls(count):
    for probe in WORKLOADS:
        if probe.track not in ("pressure", "structured"):
            continue
        structured = probe.track == "structured"
        vectors = variable_input_vectors if structured else input_vectors
        rng = random.Random(LOCK_SETTINGS["global_seed_base"] + probe.globals)
        args = [(6, 7, 11)[:probe.arity], *vectors(probe.arity, count, seed=SEED)]
        cases = tuple({"args": list(values), "memory": [rng.getrandbits(32) for _ in range(probe.globals)]}
                      for values in args)
        metadata = {"variant": "production", "shape": probe.context, "mir_context": probe.context,
                    "operation_key": probe.keys[0], "production_product_sites": int(structured),
                    "active_products": int(structured)}
        yield Workload(probe.name, "multiply-context" if structured else "control",
                       (ROOT / probe.source).read_text(), probe.arity, probe.keys, probe.globals,
                       cases, probe.reference, metadata)


def candidate_groups():
    groups = defaultdict(list)
    for candidate in read_json(RECIPES / "pool.json")["candidates"]:
        groups[candidate["operation_key"]].append(candidate)
    return groups


def sweep_candidates(groups, key):
    shortest = min(c["instruction_count"] for c in groups[key])
    return sorted((c for c in groups[key] if c["instruction_count"] <= shortest + 2),
                  key=lambda c: (c["instruction_count"], c["candidate_id"]))


def selections_for(workload, groups):
    if workload.family == "sweep":
        for candidate in sweep_candidates(groups, workload.metadata["operation_key"]):
            yield "synth-regs", 2, candidate["candidate_id"]
    elif workload.metadata.get("variant") in {"fused", "two-bit", "two-bits"}:
        yield "synth-count", 0, None
    else:
        for mode, allowance in POLICIES:
            yield mode, allowance, None


def expected_results(workload):
    return [
        (result & 0xffffffff, [word & 0xffffffff for word in memory])
        for c in workload.cases
        for result, memory in [workload.reference(c["args"], c["memory"])]
    ]


def freeze(manifest, groups, suites):
    files = dict(read_json(ROOT / "results/week3/benchmark-lock.json")["files"])
    files["backend/patches/manifest.json"] = ""
    for name in ("bench_week4", "week4_workloads", "week4_mul", "verify_week4"):
        files[f"scripts/{name}.py"] = ""
    files["scripts/compare_patterns.py"] = ""
    files["scripts/discover.py"] = ""
    files["results/week3/pattern-exploration/discovery.json"] = ""
    files["results/week3/pattern-exploration/bit-select.smt2"] = ""
    files["results/week3/long-sequences.json"] = ""
    files["results/week4/search-coverage.json"] = ""
    return {
        "schema_version": 1, "pool_hash": manifest["pool_hash"],
        "toolchain": read_json(ROOT / "configs/toolchain.json"), "z3_version": PINNED_Z3_VERSION,
        "settings": {**LOCK_SETTINGS, "random_inputs_per_workload": CASE_COUNTS,
                     "input_seed_base": SEED, "timed_compiles": TIMING_REPETITIONS,
                     "timing": "serial warm filesystem, one warm-up process then five fresh llc processes"},
        "files": {name: digest((ROOT / name).read_bytes()) for name in sorted(files)},
        "suites": {name: [
            {"workload": w.name, "family": w.family, "shape": w.metadata.get("shape"),
             "input_hash": stable_digest(w.cases), "oracle_hash": stable_digest(expected_results(w)),
             "source_hash": digest(w.source.encode()), "cases": len(w.cases),
             "llvm_recipe_keys": list(w.expected_keys), "variants": list(selections_for(w, groups))}
            for w in specs] for name, specs in suites.items()},
    }


def experiment_flags(mode, allowance, key=None, candidate=None):
    options = (*FLAGS, f"-lc2k-synth-policy={mode}", f"-lc2k-extra-instructions={allowance}")
    if candidate:
        options += (f"-lc2k-sweep-key={key}", f"-lc2k-sweep-candidate-id={candidate}")
    return options


def compile_variant(workload, path, options, timed):
    path.mkdir(parents=True)
    source = path / "kernel.ll"
    source.write_text(workload.source)
    asm = compile_ir(source, path / "kernel.as", extra=options)
    log = read_json(path / "kernel.as.compile.json")["stderr"]
    times = []
    if timed:
        for _ in range(TIMING_REPETITIONS):
            repeated = compile_ir(source, path / "timed.as", extra=options)
            if repeated != asm:
                raise AssertionError("repeated compilation changed emitted assembly")
            times.append(read_json(path / "timed.as.compile.json")["elapsed_seconds"])
    write_json(path / "timing.json", times)
    mir_by_name = {}
    for name, stop in LOCK_SETTINGS["mir_stops"].items():
        mir_by_name[name] = compile_ir(source, path / name, extra=(*options, stop))
        saved = read_json(path / (name + ".compile.json"))["stderr"]
        for prefix in ("LC2K_RECIPE ", "LC2K_STRUCTURED "):
            if diagnostics(log, prefix) != diagnostics(saved, prefix):
                raise AssertionError("MIR and assembly selected different recipes")
    return asm, log, mir_by_name["scheduled.mir"], mir_by_name["allocated.mir"], times


def verify_selections(workload, groups, manifest, mode, allowance, forced, log):
    actual = diagnostics(log, "LC2K_RECIPE ")
    structured = diagnostics(log, "LC2K_STRUCTURED ")
    if Counter(r["operation_key"] for r in actual) != Counter(workload.expected_keys):
        raise AssertionError(f"unexpected recipe hits {[(r['operation_key'], r['selection_scope']) for r in actual]}")
    template = manifest["structured"]
    products = sum(r["selection_scope"] == "structured-mul-component" for r in actual)
    if len(structured) != products or products != workload.metadata.get("production_product_sites", 0):
        raise AssertionError("structured multiplication trace is incomplete")
    site_ids = {r["site_id"] for r in structured}
    if len(site_ids) != products:
        raise AssertionError("structured multiplication site IDs must be unique")
    for record in structured:
        for field in ("template_id", "template_hash", "source_operation", "proof_hash",
                      "component_candidates", "pool_hash", "rounds"):
            if record[field] != template[field]:
                raise AssertionError(f"structured multiplication {field} differs from the export")
    forced_hits = 0
    for record in actual:
        key = record["operation_key"]
        group = groups[key]
        mask = (1 << len(group[0]["input_order"])) - 1
        scope = "policy"
        chosen_id = None
        if record["selection_scope"] == "structured-mul-component":
            scope, chosen_id = "structured-mul-component", template["component_candidates"][key]
        elif forced and key == workload.metadata["operation_key"]:
            scope, chosen_id = "candidate-sweep", forced
            forced_hits += 1
        expected = (next(c for c in group if c["candidate_id"] == chosen_id)
                    if chosen_id else select_candidate(group, mask, mode, allowance))
        fields = {"candidate_id": expected["candidate_id"], "pool_hash": manifest["pool_hash"],
                  "preservation_mask": mask, "instruction_count": expected["instruction_count"],
                  "register_demand": expected["register_demand_by_preservation_mask"][str(mask)],
                  "mode": mode, "extra_instructions": allowance, "selection_scope": scope}
        if any(record.get(field) != value for field, value in fields.items()):
            raise AssertionError(f"{key} selection differs from frozen expectation: {record}")
    if forced_hits != bool(forced):
        raise AssertionError("sweep must force exactly one selected value")
    return actual, site_ids


def header_labels(workload, assembly, allocated, sites):
    labels = {}
    for line in assembly.splitlines():
        label, sep, annotation = line.partition(" # LC2K_MUL_LOOP ")
        if sep:
            record = json.loads(annotation)
            if label != record["label"] + " noop" or record["rounds"] != 32:
                raise AssertionError("malformed multiply loop header")
            labels[record["site_id"]] = (record["label"], 32)
    if labels.keys() != sites:
        raise AssertionError("emitted loop labels disagree with compiler site IDs")
    prototype = list(workload.metadata.get("loop_headers", []))
    if prototype:
        known = {b["name"]: f"b{n}" for n, b in scheduled_blocks(allocated).items()
                 if b["name"] in prototype}
        if set(known) != set(prototype):
            raise AssertionError(f"allocated MIR shortened or removed an experimental loop: {known}")
        labels.update({name: (label, 16) for name, label in known.items()})
    return labels


def run_variant(workload, path, mode, allowance, forced, groups, manifest, timed):
    options = experiment_flags(mode, allowance, workload.metadata.get("operation_key"), forced)
    asm, log, scheduled, allocated, times = compile_variant(workload, path, options, timed)
    recipes, sites = verify_selections(workload, groups, manifest, mode, allowance, forced, log)
    headers = header_labels(workload, asm, allocated, sites)
    context_name = workload.metadata.get("mir_context", "")
    length = next((r["instruction_count"] for r in recipes
                   if r["operation_key"] == workload.metadata.get("operation_key")), 0)
    context = (sweep_mir_context(scheduled, workload, length) if workload.family == "sweep"
               else check_context(scheduled, context_name, length))
    totals = Counter()
    static = {}
    mem_sites = None
    with (path / "execution.jsonl").open("w") as evidence:
        for index, (case, (result_word, memory_words)) in enumerate(
                zip(workload.cases, expected_results(workload), strict=True)):
            counts = {}
            try:
                result, program = execute(asm, case["args"], max_steps=MAX_STEPS, pc_counts=counts,
                                          global_words={f"g{i}": v for i, v in enumerate(case["memory"])})
                check_result(result.registers[1], result_word)
                observed_memory = [result.memory[program.symbols[f"g{i}"]] for i in range(len(memory_words))]
                for actual, expected in zip(observed_memory, memory_words, strict=True):
                    check_result(actual, expected)
                visits = {}
                for site, (label, rounds) in headers.items():
                    pc = program.symbols[label]
                    visits[site] = counts.get(pc, 0)
                    if program.words[pc] != 0x01c00000 or visits[site] not in (0, rounds):
                        raise AssertionError(f"{site}: expected zero visits or exactly {rounds}")
                expected_products = case.get("products", workload.metadata.get("active_products", 0))
                if sum(v > 0 for v in visits.values()) != expected_products:
                    raise AssertionError(f"multiply loop executions {visits}, expected {expected_products}")
                if mem_sites is None:
                    mem_sites = memory_sites(asm, program)
                    write_json(path / "memory-sites.json", {
                        "sites": mem_sites, "frame_slots": check_allocated_spills(allocated, mem_sites),
                    })
                data = emitted_metrics(asm, result, program, counts, sites=mem_sites)
                metrics = {k: v for k, v in data.items() if k.startswith("dynamic_") and isinstance(v, int)}
                metrics.update({f"{kind}_{op}s": n for kind, visits_by_type in data["dynamic_memory_by_kind"].items()
                                for op, n in visits_by_type.items()})
                metrics["multiply_header_visits"] = sum(visits.values())
                metrics["executed_products"] = expected_products
                metrics["dynamic_kernel_instructions"] = sum(
                    n for pc, n in counts.items() if pc >= program.symbols["kentry"])
                totals.update(metrics)
                static = {k: v for k, v in data.items() if k.startswith("static_")}
                record = {"index": index, "metrics": metrics, "return_word": result.registers[1],
                          "expected_return": result_word, "loop_visits": visits}
                if index == 0:
                    record.update(pcs=counts, input=case, expected_memory=memory_words,
                                  observed_memory=observed_memory)
                    write_json(path / "example.json", record)
                evidence.write(json.dumps(record) + "\n")
            except Exception as error:
                evidence.write(json.dumps({"index": index, "input": case, "error": str(error), "pcs": counts}) + "\n")
                raise
    return {"status": "passed", "cases": len(workload.cases), "static": static,
            "dynamic_totals": dict(totals), "assembly_hash": digest(asm.encode()),
            "mir": context, "recipes": recipes, "loops": headers, "compile_seconds": times,
            "compile_median_seconds": median(times) if times else None,
            "compile_time_unavailable": None if times else "smoke runs omit compile timing"}


def directory_name(mode, allowance, candidate):
    return candidate if candidate else f"{mode}-{allowance}"


def run_matrix(specs, groups, manifest, directory, suite):
    rows = []
    for workload in specs:
        for mode, allowance, forced in selections_for(workload, groups):
            path = Path("runs") / workload.name / directory_name(mode, allowance, forced)
            row = {"workload": workload.name, "family": workload.family, "metadata": workload.metadata,
                   "mode": mode, "allowance": allowance, "forced_candidate": forced,
                   "input_hash": stable_digest(workload.cases), "evidence": str(path)}
            try:
                row.update(run_variant(workload, directory / path, mode, allowance, forced,
                                       groups, manifest, suite == "full"))
            except Exception as error:
                message = str(error)
                status = "failed"
                if isinstance(error, subprocess.TimeoutExpired) or "execution timeout" in message:
                    status = "timeout"
                elif "LC2K unsupported IR" in message:
                    status = "unsupported"
                row.update(status=status, error=message, metrics_unavailable="correctness gate failed")
            rows.append(row)
            print(f"{row['status']:6} {workload.name:24} {path.name[:12]}"
                  + (f"  {row['error'][:650]}" if row["status"] != "passed" else ""), flush=True)
            # Keep completed outcomes if a subsequent row fails.
            write_json(directory / "rows.json", rows)
    return rows


def check_pairs(specs, rows):
    by_workload = defaultdict(dict)
    for row in rows:
        key = row["forced_candidate"] or (row["mode"], row["allowance"])
        by_workload[row["workload"]][key] = row
    for name, variants in by_workload.items():
        count = variants.get(("synth-count", 0))
        zero = variants.get(("synth-regs", 0))
        if count and zero:
            if (count["assembly_hash"], count["recipes"]) != (
                    zero["assembly_hash"], [{**r, "mode": "synth-count"} for r in zero["recipes"]]):
                raise AssertionError(f"{name}: Δ=0 changed assembly or recipe choices")
        unless_forced = [tuple(r["candidate_id"] for r in row["recipes"]
                               if r["selection_scope"] != "candidate-sweep")
                         for row in variants.values() if row["forced_candidate"]]
        if len(set(unless_forced)) > 1:
            raise AssertionError(f"{name}: sweep changed another recipe")
    pairs = defaultdict(set)
    for w in specs:
        pair = w.metadata.get("pair_group")
        if pair:
            pairs[pair].add((stable_digest(w.cases), stable_digest(expected_results(w))))
    if any(len(hashes) != 1 for hashes in pairs.values()):
        raise AssertionError("paired source variants disagree on inputs or reference outputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=tuple(CASE_COUNTS), default="full")
    parser.add_argument("--lock", type=Path, default=LOCK)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--candidate-sweep", action="store_true", help="run only the frozen candidate sweep")
    parser.add_argument("--output", type=Path, default=ROOT / "build/week4")
    args = parser.parse_args()
    manifest = read_json(EXPORT / "manifest.json")
    integrity = inspect(ROOT)
    if not integrity["valid"] or not integrity["structured_valid"]:
        raise SystemExit("frozen generated and structured exports must pass validation")
    groups = candidate_groups()
    suites = {name: (*workloads(count, seed=SEED), *controls(count), *sweep_workloads(count, seed=SEED))
              for name, count in CASE_COUNTS.items()}
    frozen = freeze(manifest, groups, suites)
    if args.freeze:
        if args.lock.exists() and stable_digest(read_json(args.lock)) != stable_digest(frozen):
            raise SystemExit("use a new lock path for a changed experiment")
        write_json(args.lock, frozen)
        print(f"Frozen Week 4 experiment at {args.lock}")
        return
    if stable_digest(read_json(args.lock)) != stable_digest(frozen):
        raise SystemExit("input, compiler, proof or benchmark settings differ from the frozen lock")
    version = subprocess.check_output([TOOLS / "llc", "--version"], text=True)
    if "LC2K" not in version and "lc2k" not in version:
        raise SystemExit("llc does not register LC2K")
    if frozen["toolchain"]["llvm"]["version"] not in version:
        raise SystemExit("llc version does not match the pinned toolchain")
    args.output.mkdir(parents=True)
    prototype_proofs(args.output / "proofs")
    write_json(args.output / "run.json", {
        "suite": args.suite, "llvm_version": version, "lock_hash": stable_digest(frozen),
        "compiler_sha256": digest((TOOLS / "llc").read_bytes()), "pool_hash": manifest["pool_hash"],
        "command": sys.argv, "platform": platform.platform(),
        "started_utc": datetime.now(timezone.utc).isoformat(),
    })
    write_json(args.output / "inputs.json", {w.name: w.cases for w in suites[args.suite]})
    specs = suites[args.suite]
    if args.candidate_sweep:
        specs = tuple(w for w in specs if w.family == "sweep")
    rows = run_matrix(specs, groups, manifest, args.output, args.suite)
    cases = sum(row["cases"] for row in rows if row["status"] == "passed")
    failures = sum(row["status"] != "passed" for row in rows)
    if not failures:
        check_pairs(specs, rows)
        write_json(args.output / "pair-checks.json", {"delta_zero_agreement": True,
                   "fixed_other_recipes": True, "paired_inputs_and_references_agree": True})
    print(f"{cases:,} checked simulations across {len(rows)} rows, {failures} failures")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
