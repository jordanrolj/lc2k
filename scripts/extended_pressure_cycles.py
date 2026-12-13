#!/usr/bin/env python3
"""Apply the published timing model to the extended study's frozen pressure case."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT / "extended"
FIXTURE = STUDY / "tests/week3/pressure-15.ll"
ARCHIVE = STUDY / "results/week3/policy-comparison.json"

sys.path.insert(0, str(ROOT))
from harness.backend import check_result, execute
from synthesis.timing import MODEL, estimate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llc", type=Path, default=STUDY / "build/llvm/bin/llc")
    args = parser.parse_args()
    archive = json.loads(ARCHIVE.read_text())
    cases = [
        row for row in archive["workloads"]
        if row["workload"] == FIXTURE.stem
        and (row["mode"], row["extra_instructions"]) in {("synth-count", 0), ("synth-regs", 1)}
    ]
    if len(cases) != 2 or cases[0]["example"]["args"] != cases[1]["example"]["args"] or (
        cases[0]["example"]["memory"] != cases[1]["example"]["memory"]
    ):
        raise ValueError("expected two policies on the same frozen pressure input")

    rows = []
    for row in cases:
        mode, allowance = row["mode"], row["extra_instructions"]
        assembly = subprocess.check_output(
            [str(args.llc), "-march=lc2k", "-verify-machineinstrs", "-O2", "-lc2k-synth",
             f"-lc2k-synth-policy={mode}", f"-lc2k-extra-instructions={allowance}",
             str(FIXTURE), "-o", "-"]
        )
        if hashlib.sha256(assembly).hexdigest() != row["assembly_sha256"]:
            raise ValueError(f"{mode} assembly differs from the frozen study")
        case = row["example"]
        result, program = execute(
            assembly.decode(), case["args"], global_words={"g0": case["memory"][0]},
            trace_execution=True,
        )
        check_result(result.registers[1], case["return_word"])
        check_result(result.memory[program.symbols["g0"]], case["output_memory"][0])
        metrics = case["metrics"]
        if (result.steps, result.loads, result.stores) != (
            metrics["dynamic_complete_program_instructions"], metrics["dynamic_loads"],
            metrics["dynamic_stores"],
        ):
            raise ValueError(f"{mode} simulator counts differ from the frozen study")
        rows.append({
            "policy": mode, "extra_instructions": allowance, "instructions": result.steps,
            "spill_stores": metrics["dynamic_allocator_spill_stores"],
            "reloads": metrics["dynamic_allocator_reload_loads"],
            "estimates_by_memory_latency": {cycles: estimate(result.execution, cycles) for cycles in (1, 3)},
        })
    print(json.dumps({"model": MODEL, "workload": FIXTURE.stem, "rows": rows}, indent=2))


if __name__ == "__main__":
    main()
