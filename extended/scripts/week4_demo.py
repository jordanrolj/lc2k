#!/usr/bin/env python3
"""Build a compact, source-linked LC2K trace from a completed Week 4 run."""
from collections import Counter
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.discover import synthesis_requests
from harness.backend import check_result, execute
from synth.cli import read_json, write_json, write_text

DEFAULT_WORKLOAD = "hash31-interleaved"
OPERATION = "mul:31"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def body_only(mir):
    marker = re.search(r"(?m)^body:\s*\|\s*$", mir)
    require(marker is not None, "missing machine IR body")
    return "body: |\n" + mir[marker.end():].split("\n...", 1)[0].strip("\n") + "\n"


def selected_record(row):
    records = [recipe for recipe in row["recipes"] if recipe["operation_key"] == OPERATION]
    require(records, f"{row['workload']} has no {OPERATION} selection")
    require(len({record["candidate_id"] for record in records}) == 1,
            "the demo needs one selected recipe at every hash update")
    return records[0], len(records)


def example_from(path):
    case = read_json(path / "example.json")
    require(case["expected_return"] == case["return_word"]
            and 0 <= case["return_word"] < 2**32,
            "example return differs from the independent full-width reference")
    require(all(0 <= word < 2**32 for word in case["expected_memory"]),
            "example memory has an invalid word")
    return case


def traced_memory(path, case):
    source = read_json(path / "memory-sites.json")
    counts = {int(pc): frequency for pc, frequency in case["pcs"].items()}
    sites = [{**site, "executions": counts.get(site["pc"], 0)}
             for site in source["sites"] if site["kind"] in ("allocator", "global")]
    actual_spills = [site for site in sites if site["kind"] == "allocator"]
    require(sum(site["executions"] for site in actual_spills if site["operation"] == "store")
            == case["metrics"]["dynamic_allocator_spill_stores"],
            "spill store PCs disagree with simulator metrics")
    require(sum(site["executions"] for site in actual_spills if site["operation"] == "load")
            == case["metrics"]["dynamic_allocator_reload_loads"],
            "spill reload PCs disagree with simulator metrics")
    return {"frame_slots_word_offsets": source["frame_slots"], "sites": sites}


def compact_discovery(source, tool):
    relative = source.resolve().relative_to(ROOT).as_posix()
    result = subprocess.run([str(tool), "--discover", relative], cwd=ROOT,
                            capture_output=True, text=True, timeout=30)
    require(result.returncode == 0, f"lc2k-prepare discovery failed: {result.stderr.strip()}")
    inventory = json.loads(result.stdout)
    require(inventory["boundary"] == "lc2k-target-ir-before-generic-codegen",
            "unexpected discovery boundary")
    operations = [record for record in inventory["operations"]
                  if record["operation_key"] == OPERATION]
    require(operations and sum(record["occurrence_count"] for record in operations) > 0,
            f"discovery did not observe {OPERATION}")
    requests, structured = synthesis_requests(inventory["operations"], regenerate=True)
    request, = [record for record in requests if record["operation_key"] == OPERATION]
    return {"command": ["lc2k-prepare", "--discover", relative],
            "exit_code": result.returncode, "boundary": inventory["boundary"],
            "operation": OPERATION, "observations": operations, "regenerated_request": request,
            "structured_requests": structured,
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}


def choose(rows, name):
    options = {(row["mode"], row["allowance"]): row for row in rows
               if row["workload"] == name and row["forced_candidate"] is None}
    requested = (("synth-count", 0), ("synth-regs", 0), ("synth-regs", 1))
    require(all(key in options for key in requested), "demo run is missing a required policy")
    require(all(options[key]["status"] == "passed" for key in requested),
            "demo policy has failed correctness")
    count, tie, regs = (options[key] for key in requested)
    require(len({row["input_hash"] for row in (count, tie, regs)}) == 1,
            "demo policies used different inputs")
    require((count["assembly_hash"], selected_record(count)[0]["candidate_id"]) ==
            (tie["assembly_hash"], selected_record(tie)[0]["candidate_id"]),
            "zero allowance must be an exact tie")
    return count, tie, regs


def evidence_path(run, row):
    relative = Path(row["evidence"])
    require(not relative.is_absolute() and ".." not in relative.parts,
            "run evidence path must be relative")
    path = (run / relative).resolve()
    require(path.is_relative_to(run.resolve()), "evidence path escapes run directory")
    return path


def build_demo(run, output, name, tool):
    rows = read_json(run / "rows.json")
    count, tie, regs = choose(rows, name)
    count_path, regs_path = evidence_path(run, count), evidence_path(run, regs)
    selected_count, occurrences = selected_record(count)
    selected_regs, other_occurrences = selected_record(regs)
    require(occurrences == other_occurrences, "hash update sites changed across policies")
    pool = read_json(ROOT / "recipes/generated/pool.json")
    export = read_json(ROOT / "backend/generated/manifest.json")
    require(export["pool_hash"] == read_json(run / "run.json")["pool_hash"],
            "demo run and active verified pool differ")
    candidates = {}
    for selected in (selected_count, selected_regs):
        candidate, = (candidate for candidate in pool["candidates"]
                      if candidate["candidate_id"] == selected["candidate_id"])
        require(candidate["verification_status"] == "unsat" and
                hashlib.sha256((ROOT / "recipes/generated" / candidate["proof_path"]).read_bytes()).hexdigest()
                == candidate["proof_sha256"], "selected candidate lacks saved UNSAT proof")
        require(hashlib.sha256((ROOT / "recipes/generated" / candidate["query_path"]).read_bytes()).hexdigest()
                == candidate["query_sha256"], "selected candidate has a stale query")
        candidates[selected["candidate_id"]] = {
            "candidate_id": selected["candidate_id"],
            "instruction_count": candidate["instruction_count"],
            "register_demand_by_preservation_mask": candidate["register_demand_by_preservation_mask"],
            "instructions": candidate["instructions"],
            "query_path": "recipes/generated/" + candidate["query_path"],
            "query_sha256": candidate["query_sha256"],
            "proof_path": "recipes/generated/" + candidate["proof_path"],
            "proof_sha256": candidate["proof_sha256"],
        }

    demo = output / "demo"
    demo.mkdir(parents=True, exist_ok=True)
    ir = count_path / "kernel.ll"
    require(ir.read_bytes() == (regs_path / "kernel.ll").read_bytes(),
            "demo policies compiled different source IR")
    write_text(demo / "ir.ll", ir.read_text())
    discovery = compact_discovery(demo / "ir.ll", tool)
    require(discovery["regenerated_request"]["occurrence_count"] == occurrences,
            "discovery count differs from actual LLVM selection hits")
    write_json(demo / "discovery.json", discovery)
    write_json(demo / "candidates.json", {"operation": OPERATION,
                                          "pool_hash": export["pool_hash"],
                                          "preservation_mask": selected_count["preservation_mask"],
                                          "verified_choices": list(candidates.values())})

    trace = {"schema_version": 1, "workload": name, "language": "controlled LLVM IR",
             "pool_hash": export["pool_hash"], "input_hash": count["input_hash"],
             "discovery_occurrences": occurrences, "policies": {}}
    baseline = example_from(count_path)
    for label, row, path in (("count", count, count_path), ("tie_delta_zero", tie, evidence_path(run, tie)),
                             ("registers_delta_one", regs, regs_path)):
        selected, _ = selected_record(row)
        case = example_from(path)
        require(case["input"] == baseline["input"] and
                case["expected_return"] == baseline["expected_return"] and
                case["expected_memory"] == baseline["expected_memory"],
                "demo examples differ across policies")
        memory = traced_memory(path, case)
        observed, program = execute((path / "kernel.as").read_text(), case["input"]["args"],
                                    global_words={f"g{i}": value for i, value in enumerate(case["input"]["memory"])})
        check_result(observed.registers[1], case["expected_return"])
        actual_memory = [observed.memory[program.symbols[f"g{i}"]]
                         for i in range(len(case["expected_memory"]))]
        require(actual_memory == case["expected_memory"] and observed.steps ==
                case["metrics"]["dynamic_complete_program_instructions"],
                "demo replay differs from the saved simulator example")
        trace["policies"][label] = {
            "mode": row["mode"], "extra_instructions": row["allowance"],
            "candidate_id": selected["candidate_id"],
            "preservation_mask": selected["preservation_mask"],
            "llvm_selection_diagnostic": selected,
            "local_instruction_count": selected["instruction_count"],
            "local_register_demand": selected["register_demand"],
            "scheduled_mir_peak_virtual_gprs": row["mir"]["peak_live_virtual_gprs"],
            "static": row["static"], "dynamic_totals": row["dynamic_totals"],
            "cases": row["cases"], "example": {
                "input": case["input"], "expected_return": case["expected_return"],
                "return_word": case["return_word"],
                "expected_memory": case["expected_memory"],
                "actual_memory": actual_memory,
                "metrics": case["metrics"], "memory_provenance": memory},
        }
        if label != "tie_delta_zero":
            write_text(demo / f"{label}-scheduled.mir", body_only((path / "scheduled.mir").read_text()))
            write_text(demo / f"{label}-allocated.mir", body_only((path / "allocated.mir").read_text()))
            write_text(demo / f"{label}.as", (path / "kernel.as").read_text())
    count_metrics = trace["policies"]["count"]["example"]["metrics"]
    reg_metrics = trace["policies"]["registers_delta_one"]["example"]["metrics"]
    trace["paired_example"] = {
        "executed_instruction_change_registers_minus_count":
            reg_metrics["dynamic_complete_program_instructions"] - count_metrics["dynamic_complete_program_instructions"],
        "allocator_spill_store_change": reg_metrics["dynamic_allocator_spill_stores"] -
                                        count_metrics["dynamic_allocator_spill_stores"],
        "allocator_reload_change": reg_metrics["dynamic_allocator_reload_loads"] -
                                   count_metrics["dynamic_allocator_reload_loads"],
    }
    require(trace["paired_example"]["executed_instruction_change_registers_minus_count"] >= 0,
            "the chosen example no longer demonstrates a tie or regression")
    write_json(demo / "trace.json", trace)
    return trace, candidates


def markdown(trace, candidates):
    count = trace["policies"]["count"]
    tie = trace["policies"]["tie_delta_zero"]
    regs = trace["policies"]["registers_delta_one"]
    example = count["example"]
    by_id = {candidate["candidate_id"]: candidate for candidate in candidates.values()}
    links = {name: f"../../{candidate['proof_path']}" for name, candidate in by_id.items()}
    queries = {name: f"../../{candidate['query_path']}" for name, candidate in by_id.items()}
    change = trace["paired_example"]["executed_instruction_change_registers_minus_count"]
    count_metrics = count["example"]["metrics"]
    reg_metrics = regs["example"]["metrics"]
    return f"""# A complete LC2K hash update trace

The `{trace['workload']}` kernel updates two interleaved word hashes with eight `31 × state + word` steps. Its source is controlled LLVM IR with one 32-bit input and ten mutable global words. The result below comes from one frozen input, followed by the aggregate execution counts for all {count['cases']} inputs. [Source IR](demo/ir.ll) · [Discovery record](demo/discovery.json) · [Machine trace](demo/trace.json)

## Discovery and proof

`lc2k-prepare --discover` observed {trace['discovery_occurrences']} `mul:31` occurrences in the source and regenerated the same operation request. The verified pool hash is `{trace['pool_hash']}`. Both selections preserve the multiply input, mask {count['preservation_mask']}. Count-first selected `{count['candidate_id']}` with {count['local_instruction_count']} target instructions and demand {count['local_register_demand']}. Register-first with `Δ=1` selected `{regs['candidate_id']}` with {regs['local_instruction_count']} instructions and demand {regs['local_register_demand']}. Each choice has a saved UNSAT proof and exact query. [Count proof]({links[count['candidate_id']]}) · [Count query]({queries[count['candidate_id']]}) · [Register proof]({links[regs['candidate_id']]}) · [Register query]({queries[regs['candidate_id']]}) · [Candidate sequences](demo/candidates.json)

## LLVM and simulator

LLVM expanded the chosen recipe before allocation. The scheduled MIR peaks at {count['scheduled_mir_peak_virtual_gprs']} and {regs['scheduled_mir_peak_virtual_gprs']} live virtual GPRs. The allocated MIR and assembly show the final machine instructions. [Count scheduled MIR](demo/count-scheduled.mir) · [Count allocated MIR](demo/count-allocated.mir) · [Count assembly](demo/count.as) · [Register scheduled MIR](demo/registers_delta_one-scheduled.mir) · [Register allocated MIR](demo/registers_delta_one-allocated.mir) · [Register assembly](demo/registers_delta_one.as)

The frozen example input has argument `{example['input']['args'][0]}`. The independent reference expected return word `{example['expected_return']}`, and the simulator returned `{example['return_word']}`. The two updated state words were `{example['expected_memory'][:2]}` in both the reference and the replayed simulator memory. The remaining global words matched their independent reference values. The recorded memory sites map final global accesses and allocator stores and reloads to executed PCs. [Per-PC provenance](demo/trace.json)

| Measured layer | Count-first | Register-first, `Δ=1` |
|---|---:|---:|
| Local recipe instructions | {count['local_instruction_count']} | {regs['local_instruction_count']} |
| Local register demand | {count['local_register_demand']} | {regs['local_register_demand']} |
| Peak live virtual GPRs in scheduled MIR | {count['scheduled_mir_peak_virtual_gprs']} | {regs['scheduled_mir_peak_virtual_gprs']} |
| Static kernel instructions | {count['static']['static_kernel_instructions']} | {regs['static']['static_kernel_instructions']} |
| Example executed instructions, wrapper and HALT included | {count_metrics['dynamic_complete_program_instructions']} | {reg_metrics['dynamic_complete_program_instructions']} |
| Aggregate executed instructions across {count['cases']} inputs | {count['dynamic_totals']['dynamic_complete_program_instructions']} | {regs['dynamic_totals']['dynamic_complete_program_instructions']} |
| Example allocator spill stores / reloads | {count_metrics['dynamic_allocator_spill_stores']} / {count_metrics['dynamic_allocator_reload_loads']} | {reg_metrics['dynamic_allocator_spill_stores']} / {reg_metrics['dynamic_allocator_reload_loads']} |
| Example total loads / stores | {count_metrics['dynamic_loads']} / {count_metrics['dynamic_stores']} | {reg_metrics['dynamic_loads']} / {reg_metrics['dynamic_stores']} |

`synth-regs` with `Δ=0` selected the same candidate `{tie['candidate_id']}` and emitted identical assembly. In this kernel, the `Δ=1` choice changes local demand while the complete-program instruction count {'increases' if change > 0 else 'ties'}. The trace reports actual spills separately from local demand and total LW/SW traffic. These counts are simulated instructions, not hardware cycle measurements.
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True, help="completed bench_week4.py run directory")
    parser.add_argument("--output", type=Path, default=ROOT / "results/week4")
    parser.add_argument("--workload", default=DEFAULT_WORKLOAD)
    parser.add_argument("--bin-dir", type=Path, default=ROOT / "build/llvm/bin")
    args = parser.parse_args()
    try:
        trace, candidates = build_demo(args.results.resolve(), args.output.resolve(),
                                       args.workload, args.bin_dir / "lc2k-prepare")
        write_text(args.output / "demo.md", markdown(trace, candidates))
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as error:
        parser.exit(1, f"demo: {error}\n")
    print(f"Wrote {args.output / 'demo.md'}")


if __name__ == "__main__":
    main()
