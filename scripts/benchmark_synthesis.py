#!/usr/bin/env python3
"""Freeze the experiment, then run the LC2K synthesis workloads through real LLVM."""

from __future__ import annotations

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.backend import ExecutionFailure, check_result, execute, wrap
from scripts.synthesis import MASK_PROOF, POOL as PROOFS
from synthesis import masked_update, measure, workloads

TOOLS = ROOT / "build/llvm/bin"
CONFIG = ROOT / "configs/synthesis-benchmark.json"
MANIFEST = ROOT / "results/synthesis/integration/manifest.json"
FIXTURES = ROOT / "tests/synthesis"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen():
    config = json.loads(CONFIG.read_text())
    if 0 not in config["register_first_deltas"]:
        raise ValueError("the policy comparison requires a zero-allowance control")
    baseline_ir = (FIXTURES / "masked-update.ll").read_text()
    if (FIXTURES / "masked-update-fused.ll").read_text() != masked_update.fused_fixture(baseline_ir):
        raise ValueError("fused masked-update fixture differs from the proved sequence")
    sources = {name: sha(FIXTURES / f"{name}.ll") for name in config["workloads"]}
    cases = {
        name: workloads.cases_for(name, config["seed"], config["edge_inputs"], config["random_inputs"]["full"])
        for name in config["workloads"]
    }
    for variant in config["variants"]:
        if cases[variant["baseline"]] != cases[variant["variant"]]:
            raise ValueError(f"application variant uses different inputs: {variant['variant']}")
    return {
        "config": config, "sources_sha256": sources, "pool_sha256": sha(PROOFS),
        "header_sha256": sha(ROOT / "backend/LC2K/LC2KRecipePool.inc"),
        "oracle_sha256": sha(ROOT / "synthesis/workloads.py"),
        "benchmark_proofs_sha256": {"masked-update-fused": sha(MASK_PROOF)},
        "llvm_commit": json.loads((ROOT / "configs/toolchain.json").read_text())["llvm"]["commit"],
        "cases": cases,
    }


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def command(argv, timeout):
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=timeout)


def compile_workload(name, policy, delta, forced, config, tools, directory, discovery):
    source = FIXTURES / f"{name}.ll"
    flags = [*config["compiler_flags"], f"-lc2k-synthesis={policy}",
             f"-lc2k-synthesis-delta={delta}"]
    if forced:
        flags.append(f"-lc2k-synthesis-force={forced}")
    output = {}
    for artifact, options in (
        ("kernel.as", []),
        ("scheduled.mir", ["-stop-before=greedy"]),
        ("allocated.mir", ["-stop-after=virtregrewriter"]),
        ("finalized.mir", ["-stop-after=prologepilog"]),
    ):
        path = directory / artifact
        argv = [tools / "llc", *flags, *options, source, "-o", path]
        result = command(argv, config["compiler_timeout_seconds"])
        write_json(directory / f"{artifact}.command.json",
                   {"argv": list(map(str, argv)), "returncode": result.returncode})
        (directory / f"{artifact}.trace").write_text(result.stderr)
        if result.returncode:
            status = "unsupported" if re.search(r"LC2K (unsupported IR|synthesis: missing)", result.stderr) else "compile_error"
            return {"status": status, "diagnostic": result.stderr.splitlines()[0]}
        output[artifact] = path.read_text()
        if artifact == "kernel.as":
            trace = result.stderr
    selection = measure.trace_rows(trace, "LC2K_SELECT ")
    mapping_trace = measure.trace_rows(trace, "LC2K_ASM ")
    program, spills, loops, addresses = measure.address_map(
        output["kernel.as"], mapping_trace, output["allocated.mir"], output["finalized.mir"])
    pressure = measure.scheduled_pressure(output["scheduled.mir"])
    runtime_sites = [i["site"] for i in discovery if i["operation"] == "mul:runtime"]
    if set(runtime_sites) != set(loops):
        raise ValueError(f"missing or extra multiply loop labels: {runtime_sites} versus {loops}")
    metrics = {
        "scheduled_mir_pressure": pressure["peak_virtual"],
        "static_instructions": len(program.code_addresses),
        "static_kernel_instructions": sum(pc >= program.symbols["kentry"] for pc in program.code_addresses),
        "static_spills": len(spills["spill"]), "static_reloads": len(spills["reload"]),
        "static_nors": sum(program.words[pc] >> 22 & 7 == 1 for pc in program.code_addresses),
        "static_loads": sum(program.words[pc] >> 22 & 7 == 2 for pc in program.code_addresses),
        "static_stores": sum(program.words[pc] >> 22 & 7 == 3 for pc in program.code_addresses),
    }
    write_json(directory / "mapping.json", {"spill_addresses": addresses, "loop_header_pcs": loops,
                                           "scheduled_pressure": pressure,
                                           "selected": selection})
    return {"status": "pass", "selection": selection, "metrics": metrics,
            "assembly": output["kernel.as"], "program": program,
            "spills": spills, "loop_pcs": [loops[site] for site in runtime_sites],
            "pressure": pressure}


def eligible_recipes(records, operation, policy, delta):
    choices = [r for r in records if r["operation"] == operation]
    shortest = min(r["length"] for r in choices)
    bound = shortest + (delta if policy == "register-first" else 0)
    return [r for r in choices if r["length"] <= bound]


def check_selection(compiled, discovered, records, policy, delta, forced):
    expected = []
    for instruction in discovered:
        if instruction["classification"] != "synthesis-eligible":
            continue
        site, key = instruction["site"], instruction["recipe_key"]
        choices = eligible_recipes(records, key, policy, delta)
        forcing = forced is not None and forced.startswith(site + "=")
        if forcing:
            choices = [r for r in choices if r["id"] == forced.split("=")[1]]

        def rank(r):
            length, demand = r["length"], r["demand_by_live_mask"][-1]
            costs = (demand, length) if policy == "register-first" else (length, demand)
            return (*costs, r["id"])

        r = min(choices, key=rank)
        expected.append({"site": site, "operation": key, "id": r["id"],
                         "length": r["length"], "demand": r["demand_by_live_mask"][-1],
                         "policy": policy, "delta": delta, "live_inputs": "all", "forced": forcing})
    if expected != compiled["selection"]:
        raise ValueError(f"LLVM selection differs from independent ranking: {compiled['selection']}")


def test_case(assembly, spills, loop_pcs, case, answer, max_steps):
    expected_result, expected_memory, expected_loops = answer
    memory = {f"g{i}": word for i, word in enumerate(case["memory"])}
    try:
        result, program = execute(assembly, case["args"], global_words=memory,
                                  max_steps=max_steps, trace_pcs=True)
    except ExecutionFailure as exc:
        return {"status": exc.result.status, "diagnostic": str(exc), "steps": exc.result.steps}
    except (AssertionError, ValueError) as exc:
        return {"status": "execution_error", "diagnostic": str(exc)}
    visits = result.visits
    loops = [visits[pc] for pc in loop_pcs]
    observed_memory = [result.memory[program.symbols[f"g{i}"]] for i in range(len(expected_memory))]
    status, diagnostic = "pass", None
    try:
        check_result(result.registers[1], expected_result)
        if expected_memory != observed_memory:
            raise AssertionError("changed or unchanged global words differ from reference")
        if loops != expected_loops:
            raise AssertionError(f"expected runtime loop visits {expected_loops}, observed {loops}")
        if sum(visits.values()) != result.steps or visits[6] != 1:
            raise AssertionError("PC visits disagree with execution or wrapper HALT")
    except AssertionError as exc:
        status, diagnostic = "wrong", str(exc)
    return {
        "status": status, "diagnostic": diagnostic, "result": result.registers[1],
        "expected_result": expected_result, "memory": observed_memory,
        "loop_visits": loops, "executed_instructions": result.steps,
        "executed_spills": sum(visits[pc] for pc in spills["spill"]),
        "executed_reloads": sum(visits[pc] for pc in spills["reload"]),
        "loads": result.loads, "stores": result.stores,
        "memory_traffic": result.loads + result.stores,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "smoke", "full"))
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--out", type=Path, default=ROOT / "build/synthesis-benchmark")
    parser.add_argument("--tools", type=Path, default=TOOLS)
    args = parser.parse_args()
    snapshot = frozen()
    if args.action == "freeze":
        write_json(args.manifest, snapshot)
        print(f"Frozen inputs and pool in {args.manifest}")
        return 0
    if snapshot != json.loads(args.manifest.read_text()):
        parser.error("frozen workload, inputs, oracle, compiler options, or pool changed")
    config = snapshot["config"]
    records = json.loads(PROOFS.read_text())["recipes"]
    args.out.mkdir(parents=True, exist_ok=True)
    tools = args.tools.resolve()
    jobs = []
    discovery = {}
    sweeps = {name: sweep for sweep in config["candidate_sweeps"] for name in sweep["workloads"]}
    for name in config["workloads"]:
        ir = command([tools / "lc2k-prepare", "--discover", FIXTURES / f"{name}.ll"],
                     config["compiler_timeout_seconds"])
        ir.check_returncode()
        discovery[name] = json.loads(ir.stdout)
        jobs.append((name, "count-first", 0, None))
        jobs.extend((name, "register-first", delta, None) for delta in config["register_first_deltas"])
        if sweep := sweeps.get(name):
            site, = [i["site"] for i in discovery[name] if i["operation"] == sweep["operation"]]
            policy, delta = sweep["policy"], sweep["delta"]
            jobs.extend((name, policy, delta, f"{site}={r['id']}")
                        for r in eligible_recipes(records, sweep["operation"], policy, delta))
    write_json(args.out / "discovery.json", discovery)
    compiler_version = command([tools / "llc", "--version"], config["compiler_timeout_seconds"])
    compiler_version.check_returncode()
    experiment = {"suite": args.action, "frozen_manifest_sha256": sha(args.manifest),
                  "compiler": compiler_version.stdout, "llc_sha256": sha(tools / "llc"),
                  "llvm_commit": snapshot["llvm_commit"], "flags": config["compiler_flags"],
                  "allocator": config["allocator"], "pool_sha256": snapshot["pool_sha256"],
                  "seed": config["seed"], "configurations": {}}
    count = config["edge_inputs"] + config["random_inputs"][args.action]
    rows = []
    problems = []
    baselines = {}
    unforced_selections = {}
    for number, (name, policy, delta, forced) in enumerate(jobs):
        tag = f"{name}-{policy}-d{delta}" + (f"-{forced.split('=')[1][:12]}" if forced else "")
        directory = args.out / tag
        directory.mkdir(exist_ok=True)
        case_set = snapshot["cases"][name][:count]
        settings = {"workload": name, "policy": policy, "delta": delta, "forced": forced}
        try:
            compiled = compile_workload(name, policy, delta, forced, config, tools, directory, discovery[name])
            if compiled["status"] == "pass":
                check_selection(compiled, discovery[name], records, policy, delta, forced)
                key = (name, policy, delta)
                ids = {row["site"]: row["id"] for row in compiled["selection"]}
                if forced:
                    site, candidate = forced.split("=")
                    if ids != (unforced_selections[key] | {site: candidate}):
                        raise ValueError("forced recipe changed selection at another site")
                else:
                    unforced_selections[key] = ids
                if not forced and policy == "count-first":
                    baselines[name] = compiled
                if policy == "register-first" and delta == 0:
                    baseline = baselines.get(name)
                    if (baseline is None or baseline["assembly"] != compiled["assembly"] or
                            [r["id"] for r in baseline["selection"]] != [r["id"] for r in compiled["selection"]]):
                        raise ValueError("delta=0 changed selected IDs or assembly")
                if name == "and-pressure":
                    through = [b["live_through_virtual"] for b in compiled["pressure"]["blocks"].values()
                               if b["name"] == "apply"]
                    if (len(through) != 1 or len(through[0]) < 6 or
                            not all(compiled["metrics"][k] for k in ("static_spills", "static_reloads"))):
                        raise ValueError("pressure fixture failed to preserve live-through values and spills")
        except subprocess.TimeoutExpired as exc:
            compiled = {"status": "timeout", "diagnostic": str(exc)}
        except (ValueError, KeyError) as exc:
            compiled = {"status": "measurement_error", "diagnostic": str(exc)}
        entry = {**settings, "status": compiled["status"], "selection": compiled.get("selection", []),
                 "metrics": compiled.get("metrics", {}), "cases": len(case_set),
                 "directory": tag, "diagnostic": compiled.get("diagnostic")}
        experiment["configurations"][str(number)] = entry
        for index, case in enumerate(case_set):
            if compiled["status"] == "pass":
                measured = test_case(compiled["assembly"], compiled["spills"], compiled["loop_pcs"],
                                     case, workloads.expected(name, case), config["max_steps"])
            else:
                measured = {"status": compiled["status"], "diagnostic": compiled.get("diagnostic")}
            rows.append({"configuration": number, "workload": name, "case": index,
                         "kind": case["kind"], **measured})
        statuses = Counter(row["status"] for row in rows[-len(case_set):])
        if statuses != {"pass": len(case_set)}:
            problems.append(tag)
        if name == "and" and policy == "count-first" and not forced:
            demo_index = 4  # high-bit result with a nonzero AND operand
            demo = case_set[demo_index]
            (directory / "standalone.as").write_text(wrap(compiled.get("assembly", ""), demo["args"]))
            write_json(directory / "demo.json", rows[demo_index - len(case_set)])
        print(f"{tag} {dict(statuses)}", flush=True)
    experiment["statuses"] = dict(Counter(row["status"] for row in rows))
    write_json(args.out / "run.json", experiment)
    with (args.out / "rows.jsonl.gz").open("wb") as stream, gzip.GzipFile(fileobj=stream, mode="wb", mtime=0) as archive:
        for row in rows:
            archive.write((json.dumps(row, separators=(",", ":")) + "\n").encode())
    print(f"{len(rows)} observations saved in {args.out}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
