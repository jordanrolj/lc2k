#!/usr/bin/env python3
"""Aggregate LLVM's LC2K operation inventory and enqueue uncovered keys."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOLVED = {"generated", "generated_structured"}
ELIGIBLE = SOLVED | {"eligible_unsolved"}


def synthesis_requests(rows, regenerate):
    """The multiplier's loop needs one generated AND, even in a multiply-only corpus."""
    straight = Counter()
    multiplies = 0
    available = {r["operation_key"] for r in rows if r["status"] == "generated"}
    for row in rows:
        status = row["status"]
        if status != "eligible_unsolved" and not (regenerate and status in SOLVED):
            continue
        key = row["operation_key"]
        if key == "mul":
            multiplies += row["occurrence_count"]
        else:
            straight[key] += row["occurrence_count"]

    requests = {key: {"operation_key": key, "occurrence_count": count}
                for key, count in straight.items()}
    structured = []
    if multiplies:
        structured.append({"operation_key": "mul", "occurrence_count": multiplies,
                           "required_components": ["and"]})
        if regenerate or "and" not in available:
            component = requests.setdefault("and", {"operation_key": "and", "occurrence_count": 0})
            component["required_by"] = ["mul"]
    return [requests[key] for key in sorted(requests)], structured


def discover(config_path, tool, regenerate):
    config = json.loads(config_path.read_text())
    if config["schema_version"] != 1 or not config["inputs"]:
        raise ValueError("expected a nonempty version 1 workload list")
    rows, runs = [], []
    for path in config["inputs"]:
        source = (ROOT / path).resolve()
        source_name = source.relative_to(ROOT).as_posix()
        command = [str(tool), "--discover", source_name]
        run = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=30)
        if run.returncode:
            raise ValueError(f"{source_name}: discovery exited {run.returncode}: {run.stderr.strip()}")
        inventory = json.loads(run.stdout)
        if inventory["schema_version"] != 1 or inventory["boundary"] != "lc2k-target-ir-before-generic-codegen":
            raise ValueError(f"{source_name}: compiler returned an unexpected inventory schema")
        rows.extend({"workload": source_name, **row} for row in inventory["operations"])
        runs.append({"input": source_name, "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                     "argv": ["lc2k-prepare", *command[1:]], "exit_code": run.returncode,
                     "pool": inventory["pool"]})

    eligible_keys = {r["operation_key"] for r in rows if r["status"] in ELIGIBLE}
    solved_keys = {r["operation_key"] for r in rows if r["status"] in SOLVED}
    by_status = Counter()
    for row in rows:
        by_status[row["status"]] += row["occurrence_count"]
    eligible_occurrences = sum(by_status[status] for status in ELIGIBLE)
    solved_occurrences = sum(by_status[status] for status in SOLVED)
    requests, structured = synthesis_requests(rows, regenerate)
    summary = {"observed_keys": len({row["operation_key"] for row in rows}),
               "observed_occurrences": sum(by_status.values()), "eligible_keys": len(eligible_keys),
               "eligible_occurrences": eligible_occurrences, "solved_keys": len(solved_keys),
               "solved_occurrences": solved_occurrences, "occurrences_by_status": dict(by_status),
               "outside_model_keys": len({r["operation_key"] for r in rows if r["status"] == "outside_model"}),
               "occurrence_coverage": solved_occurrences / eligible_occurrences if eligible_occurrences else None}
    return {"schema_version": 1, "boundary": "lc2k-target-ir-before-generic-codegen",
            "summary": summary, "operations": rows, "runs": runs,
            "requests": requests, "structured_requests": structured}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/workloads.json")
    parser.add_argument("--bin-dir", type=Path, default=ROOT / "build/llvm/bin")
    parser.add_argument("-o", "--output", type=Path, default=ROOT / "build/discovery.json")
    parser.add_argument("--regenerate-requests", action="store_true",
                        help="enqueue already generated keys too, to reproduce a search")
    args = parser.parse_args()
    try:
        inventory = discover(args.config, args.bin_dir.resolve() / "lc2k-prepare", args.regenerate_requests)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(inventory, sort_keys=True, indent=2) + "\n")
        print(json.dumps(inventory["summary"], sort_keys=True))
        print(f"{len(inventory['requests'])} synthesis requests in {args.output}")
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError) as error:
        print(f"discovery: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
