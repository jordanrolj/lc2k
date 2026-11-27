#!/usr/bin/env python3
"""Replay passing count-first samples with the optional five-stage LC2K model."""

import argparse
import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.backend import execute, check_result
from synthesis.timing import estimate, MODEL
from scripts.benchmark_synthesis import MANIFEST, sha, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    run = json.loads((args.run / "run.json").read_text())
    if run["frozen_manifest_sha256"] != sha(MANIFEST):
        parser.error("run references a different frozen manifest")
    latencies = (1, 3)
    builds = {}
    rows = []
    with gzip.open(args.run / "rows.jsonl.gz", "rt") as data:
        for line in data:
            row = json.loads(line)
            key = str(row["configuration"])
            config = run["configurations"][key]
            if row["status"] != "pass" or config["policy"] != "count-first" or config["forced"]:
                continue
            if key not in builds:
                builds[key] = (args.run / config["directory"] / "kernel.as").read_text()
            case = manifest["cases"][row["workload"]][row["case"]]
            memory = {f"g{i}": value for i, value in enumerate(case["memory"])}
            result, program = execute(builds[key], case["args"], global_words=memory,
                                      trace_execution=True)
            check_result(result.registers[1], row["expected_result"])
            if [result.memory[program.symbols[g]] for g in memory] != row["memory"]:
                raise ValueError("cycle replay changed global memory")
            runs = {n: estimate(result.execution, n) for n in latencies}
            if any(t["instructions"] != row["executed_instructions"] or
                   t["memory_traffic"] != row["memory_traffic"] for t in runs.values()):
                raise ValueError("cycle trace disagrees with original counts")
            rows.append({k: row[k] for k in ("workload", "case", "executed_instructions",
                                            "memory_traffic", "executed_spills",
                                            "executed_reloads")} | {"timing": runs})
    write_json(args.out, {"model": MODEL, "memory_latencies": latencies, "rows": rows})


if __name__ == "__main__":
    main()
