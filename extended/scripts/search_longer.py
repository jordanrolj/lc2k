#!/usr/bin/env python3
"""Search longer LC2K sequences and archive verified alternatives offline."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from synth.cli import (candidate_costs, candidate_identity, digest, frozen_proof,
                       generator_file_hashes, pool_identity_hash, stable_digest,
                       write_json, write_text)
from synth.liveness import live_steps
from synth.semantics import MASK, operation_arity, validate_sequence
from synth.verify import verify_candidate

SOURCE = "synth/search_longer.cpp"
POSITIVE = (2, 3, 5, 7, 9, 10, 13, 15, 23, 27, 31, 43, 45, 63, 85, 93, 127, 171, 255)
NEGATIVE = (-1, -3, -7, -15, -31, -63)
TARGETS = {"add": POSITIVE, "boolean": (), "affine": (*POSITIVE, *(n & MASK for n in NEGATIVE))}
LENGTHS = {"add": 10, "boolean": 7, "affine": 9}
FOCUSED_TARGETS = {
    "add-high": (127, 171, 255),
    "accumulator": (*POSITIVE, *(n & MASK for n in NEGATIVE)),
}
FOCUSED_LENGTHS = {"add-high": 11, "accumulator": 12}


def enumeration_jobs(directory, config):
    binary = directory / "enumerate"
    for grammar, bound in config["maximum_lengths"].items():
        for length in range(1, bound + 1):
            stem = directory / "raw" / f"{grammar}-{length}"
            command = [str(binary), grammar, str(length), str(config["extension_budget_per_length"]),
                       str(config["seconds_per_length"]), *map(str, config["targets"][grammar])]
            yield grammar, length, command, stem


def run_enumeration(job, timeout):
    _, _, command, stem = job
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout + 5)
    write_text(stem.with_suffix(".tsv"), result.stdout)
    write_text(stem.with_suffix(".stderr"), result.stderr)
    if result.returncode:
        raise ValueError(f"{stem.name}: enumerator exited {result.returncode}: {result.stderr.strip()}")


def read_results(job):
    grammar, length, command, stem = job
    lines = stem.with_suffix(".tsv").read_text().splitlines()
    summary, stop, extensions, complete, matches, profiles, seconds = lines[0].split("\t")
    if summary != "summary" or stop not in {"complete", "extension_budget", "time_budget"}:
        raise ValueError(f"{stem.name}: malformed enumerator summary")
    if int(extensions) > int(command[3]) or (stop == "extension_budget" and extensions != command[3]):
        raise ValueError(f"{stem.name}: output does not match the recorded extension budget")
    stats = {
        "grammar": grammar, "length": length, "command": command, "exit_code": 0,
        "stop_reason": stop, "operand_extensions_examined": int(extensions),
        "live_programs_evaluated": int(complete), "sample_matches": int(matches),
        "cost_profiles": int(profiles), "seconds": float(seconds),
        "shortlisted_sequences": len(lines) - 1,
    }
    proposals = []
    for line in lines[1:]:
        key, depth, nors, bucket_size, *data = line.split("\t")
        arity = operation_arity(key)
        mask_count = 1 << arity
        instructions = []
        for encoded in data[mask_count:]:
            op, lhs, rhs = encoded.split(",")
            instructions.append((op, int(lhs), int(rhs)))
        output = arity + length
        instructions = validate_sequence(instructions, arity, output)
        costs = candidate_costs(instructions, output, arity)
        peaks = {str(mask): int(value) for mask, value in enumerate(data[:mask_count])}
        if (len(instructions) != length or costs["register_demand_by_preservation_mask"] != peaks
                or live_steps(instructions, output, arity) != length):
            raise ValueError(f"{stem.name}: bad liveness or dead step in {key} candidate")
        depths = [0] * (arity + 1)
        for _, lhs, rhs in instructions:
            depths.append(1 + max(depths[lhs], depths[rhs]))
        if depths[output] != int(depth) or sum(op == "NOR" for op, _, _ in instructions) != int(nors):
            raise ValueError(f"{stem.name}: wrong dependency depth or opcode count for {key}")
        proposals.append((key, instructions, output, {
            "grammar": grammar, "sample_matches_in_profile": int(bucket_size),
        }))
    return stats, proposals


def verified_entry(recipe, origins, config_hash, timeout, directory):
    key, instructions, output = recipe
    identity = candidate_identity(key, instructions, output, config_hash)
    candidate_id = stable_digest(identity)
    proof = verify_candidate(key, instructions, output, config_hash=config_hash, timeout_ms=timeout)
    proof_path = f"proofs/{candidate_id}.json"
    write_json(directory / proof_path, frozen_proof(proof))
    verdict = proof["status"]
    if verdict != "unsat" or not proof["accepted"]:
        return verdict, None
    query_path = f"queries/{candidate_id}.smt2"
    write_text(directory / query_path, proof["query"])
    arity = operation_arity(key)
    depths = [0] * (arity + 1)
    for _, lhs, rhs in instructions:
        depths.append(1 + max(depths[lhs], depths[rhs]))
    return verdict, {
        **identity, **candidate_costs(instructions, output, arity),
        "candidate_id": candidate_id, "verification_status": verdict,
        "query_path": query_path, "proof_path": proof_path, "query_sha256": proof["query_sha256"],
        "proof_sha256": digest((directory / proof_path).read_bytes()),
        "solver_version": proof["solver_version"], "critical_path_in_instructions": depths[output],
        "nor_count": sum(op == "NOR" for op, _, _ in instructions), "found_in": origins,
    }


def summarize(candidates):
    by_key = defaultdict(list)
    for candidate in candidates:
        by_key[candidate["operation_key"]].append(candidate)
    result = {}
    for key, group in sorted(by_key.items()):
        frontiers = {}
        for mask in range(1 << operation_arity(key)):
            def rank(candidate):
                return (candidate["instruction_count"],
                        candidate["register_demand_by_preservation_mask"][str(mask)])

            points = []
            costs = sorted({rank(c) for c in group})
            for length, peak in costs:
                if points and peak >= points[-1]["peak_live"]:
                    continue
                chosen = sorted((c for c in group if rank(c) == (length, peak)),
                                key=lambda c: (c["critical_path_in_instructions"], c["candidate_id"]))
                points.append({"length": length, "peak_live": peak,
                               "candidate_ids": [c["candidate_id"] for c in chosen[:3]]})
            frontiers[str(mask)] = points
        result[key] = {"verified_alternatives": len(group),
                       "frontiers_by_preservation_mask": frontiers}
    return result


def replay(directory, workers):
    pool = json.loads((directory / "pool.json").read_text())
    timeout = pool["config"]["verification_timeout_ms"]
    config_hash = stable_digest(pool["config"])
    candidates = pool["candidates"]
    if not candidates or pool["pool_hash"] != pool_identity_hash(candidates):
        raise ValueError("missing candidates or stale pool hash")

    def check(candidate):
        key, code, output = (candidate[field] for field in ("operation_key", "instructions", "output_value"))
        expected = candidate_identity(key, code, output, config_hash)
        if any(candidate[field] != value for field, value in expected.items()):
            raise ValueError(f"{key}: stale candidate identity")
        if candidate["candidate_id"] != stable_digest(expected):
            raise ValueError(f"{key}: stale candidate ID")
        expected_costs = candidate_costs(code, output, operation_arity(key))
        if any(candidate[field] != value for field, value in expected_costs.items()):
            raise ValueError(f"{key}: stale candidate costs")
        saved_query = (directory / candidate["query_path"]).read_text()
        saved_proof = (directory / candidate["proof_path"]).read_bytes()
        proof = verify_candidate(key, code, output, config_hash=config_hash, timeout_ms=timeout)
        if proof["status"] in {"unknown", "timeout"}:
            return proof["status"]
        if not (proof["accepted"] and proof["status"] == "unsat" and proof["query"] == saved_query
                and proof["query_sha256"] == candidate["query_sha256"]
                and digest(saved_proof) == candidate["proof_sha256"]
                and frozen_proof(proof) == json.loads(saved_proof)):
            raise ValueError(f"{key}: candidate {candidate['candidate_id']} failed replay ({proof['status']})")
        return "unsat"

    with ThreadPoolExecutor(max_workers=workers) as executor:
        statuses = list(executor.map(check, candidates))
    pending = [c for c, status in zip(candidates, statuses, strict=True) if status != "unsat"]
    if pending:
        print(f"Retrying {len(pending)} inconclusive proofs serially with their original queries", flush=True)
    for candidate in pending:
        status = check(candidate)
        if status != "unsat":
            raise ValueError(f"{candidate['candidate_id']} remained inconclusive ({status})")
    print(f"Replayed {len(candidates)} UNSAT proofs", flush=True)


def search(directory, args):
    config = {"schema_version": 1, "maximum_lengths": FOCUSED_LENGTHS if args.focused else LENGTHS,
              "targets": FOCUSED_TARGETS if args.focused else TARGETS,
              "extension_budget_per_length": args.extensions, "seconds_per_length": args.seconds_per_length,
              "verification_timeout_ms": args.verification_timeout_ms, "representatives_per_profile": 2}
    jobs = list(enumeration_jobs(directory, config))
    build = ["c++", "-std=c++17", "-O3", "-Wall", "-Wextra", "-pedantic", SOURCE,
             "-o", str(directory / "enumerate")]
    if not args.reuse_raw:
        (directory / "raw").mkdir(parents=True)
        subprocess.run(build, cwd=ROOT, check=True)
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            for _ in executor.map(lambda job: run_enumeration(job, args.seconds_per_length), jobs):
                pass
    stats = []
    unique = defaultdict(list)
    for job in jobs:
        row, proposals = read_results(job)
        stats.append(row)
        for key, code, output, origin in proposals:
            unique[key, code, output].append(origin)
    write_json(directory / "enumeration.json", {"build_command": build, "config": config, "runs": stats})
    print(f"Enumerated {sum(r['operand_extensions_examined'] for r in stats):,} operand extensions. "
          f"Verifying {len(unique):,} distinct shortlisted sequences.", flush=True)
    config_hash = stable_digest(config)
    verdicts = Counter()
    candidates = []

    def prove(item):
        recipe, origins = item
        return verified_entry(recipe, origins, config_hash, config["verification_timeout_ms"], directory)

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        for index, (status, candidate) in enumerate(executor.map(prove, unique.items()), 1):
            verdicts[status] += 1
            if candidate is not None:
                candidates.append(candidate)
            if index % 500 == 0:
                print(f"Checked {index:,}/{len(unique):,} sequences", flush=True)
    if verdicts["error"] or not candidates:
        raise ValueError(f"solver failed or produced no proofs: {dict(verdicts)}")
    candidates.sort(key=lambda c: (c["operation_key"], c["instruction_count"], c["candidate_id"]))
    pool = {"schema_version": 1, "config": config, "verdicts": dict(verdicts), "candidates": candidates,
            "pool_hash": pool_identity_hash(candidates),
            "source_sha256": {**generator_file_hashes(), SOURCE: digest((ROOT / SOURCE).read_bytes()),
                              "scripts/search_longer.py": digest(Path(__file__).read_bytes())}}
    write_json(directory / "pool.json", pool)
    write_json(directory / "frontiers.json", summarize(candidates))
    print(dict(verdicts), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--extensions", type=int, default=3_000_000_000)
    parser.add_argument("--seconds-per-length", type=int, default=75)
    parser.add_argument("--verification-timeout-ms", type=int, default=1000)
    parser.add_argument("--reuse-raw", action="store_true")
    parser.add_argument("--focused", action="store_true",
                        help="search large multipliers and keep one accumulator register")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if min(args.workers, args.extensions, args.seconds_per_length, args.verification_timeout_ms) < 1:
        parser.error("worker count and search budgets must be positive")
    directory = args.output
    if not directory.resolve().is_relative_to(ROOT / "build"):
        parser.error("--output must be in the local build directory")
    if args.replay:
        replay(directory, args.workers)
    else:
        search(directory, args)


if __name__ == "__main__":
    main()
