#!/usr/bin/env python3
"""Summarize the saved bounded search without running enumeration again."""
import argparse
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from synth.cli import digest, pool_identity_hash, read_json, stable_digest, write_json


def summarize_search(directory):
    evidence = read_json(ROOT / "results/week3/long-sequences.json")
    candidates = defaultdict(dict)
    targets = {}
    distinct = set()
    for profile, record in evidence["verification"].items():
        path = directory / Path(record["archive"]).relative_to("build/long-sequence-search")
        pool = read_json(path)
        if pool_identity_hash(pool["candidates"]) != record["pool_hash"] or pool["verdicts"] != record["verdicts"]:
            raise ValueError(f"{profile}: stale search archive")
        for grammar, keys in pool["config"]["targets"].items():
            targets[grammar] = {f"mul:{x}" for x in keys} if grammar != "boolean" else {"and", "or", "not"}
        for candidate in pool["candidates"]:
            key, code, output = (candidate[k] for k in ("operation_key", "instructions", "output_value"))
            fingerprint = stable_digest([key, code, output])
            distinct.add(fingerprint)
            if candidate["verification_status"] != "unsat":
                raise ValueError("search archive contains an unverified retained sequence")
            for origin in candidate["found_in"]:
                # Both final retries came from the single-accumulator ADD/NOR search.
                grammar = origin.get("grammar")
                if grammar is None:
                    if key != "mul:255" or candidate["nor_count"] != 2:
                        raise ValueError("unknown source for retried proof")
                    grammar = "accumulator"
                candidates[grammar][fingerprint] = (key, candidate["instruction_count"])
    if len(distinct) != evidence["distinct_verified_sequences"]:
        raise ValueError("retained sequence count differs from the recorded search")

    bounds = []
    for row in evidence["enumeration_runs"]:
        grammar, length = row["grammar"], row["length"]
        verified = [(key, n) for key, n in candidates[grammar].values() if n <= length]
        solved = sorted({key for key, _ in verified})
        if not set(solved) <= targets[grammar]:
            raise ValueError(f"{grammar}: verified operation outside the target catalog")
        bounds.append({**{k: row[k] for k in ("grammar", "length", "seconds", "live_programs_evaluated",
                                              "operand_extensions_examined", "sample_matches",
                                              "stop_reason", "shortlisted_sequences")},
                       "target_count": len(targets[grammar]), "solved_targets": len(solved),
                       "solved_keys": solved, "verified_sequences": len(verified)})
    return {"schema_version": 1, "evidence_sha256": digest((ROOT / "results/week3/long-sequences.json").read_bytes()),
            "bounds": bounds, "distinct_verified_sequences": len(distinct),
            "verification": {k: {"pool_hash": v["pool_hash"], "verdicts": v["verdicts"],
                                  "timeout_ms": v["config"]["verification_timeout_ms"]}
                             for k, v in evidence["verification"].items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=ROOT / "build/long-sequence-search")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_json(args.output, summarize_search(args.archive_dir))


if __name__ == "__main__":
    main()
