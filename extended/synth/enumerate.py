"""Deterministic, bounded search over straight-line ADD/NOR programs."""
from itertools import combinations_with_replacement
import random
import time

from .liveness import live_steps
from .semantics import operation_arity, source_value
from .verify import verify_candidate

MASK = (1 << 32) - 1
EDGE = (0, 1, MASK, 0x80000000, 0x7FFFFFFF, 0xAAAAAAAA, 0x55555555)


def programs(length, arity, multiply):
    """Enumerate every program in the declared grammar, including identities.

    Multiply search uses ADD of x and earlier values. Zero may be returned
    directly, but ADD with zero is excluded from that search grammar.
    """
    if length == 0:
        for output in range(arity + 1):
            yield (), output
        return

    def extend(steps):
        dst = arity + 1 + len(steps)
        for lhs, rhs in combinations_with_replacement(range(int(multiply), dst), 2):
            for opcode in (("ADD",) if multiply else ("ADD", "NOR")):
                next_steps = (*steps, (opcode, lhs, rhs))
                if len(next_steps) == length:
                    yield next_steps, dst
                else:
                    yield from extend(next_steps)

    yield from extend(())


def fingerprints(key, config, arity):
    if key.startswith("mul:"):
        # Starting with x=1 computes the coefficient mod 2^32 for ADD-only
        # programs. Every survivor still needs an independent full-width proof.
        return ((0,), (1,)), (int(key.split(":")[1]),)
    rng = random.Random(config["seed"])
    inputs = [(x,) if arity == 1 else (x, EDGE[-i - 1]) for i, x in enumerate(EDGE)]
    inputs += [tuple(rng.getrandbits(32) for _ in range(arity))
               for _ in range(config["random_vectors"])]
    columns = ((0,) * len(inputs), *zip(*inputs, strict=True))
    return columns, tuple(source_value(key, sample) for sample in inputs)


def matches(instructions, output, columns, expected):
    values = list(columns)
    for opcode, lhs, rhs in instructions:
        left, right = values[lhs], values[rhs]
        if opcode == "ADD":
            values.append(tuple((a + b) & MASK for a, b in zip(left, right)))
        else:
            values.append(tuple(~(a | b) & MASK for a, b in zip(left, right)))
    return values[output] == expected


def search(key, config, config_hash, z3_path, on_verdict=None):
    if key == "mul":
        raise ValueError("runtime multiplication requires the structured template, not straight-line search")
    arity = operation_arity(key)
    multiply = key.startswith("mul:")
    bound = config["multiply_max_instructions" if multiply else "boolean_max_instructions"]
    columns, expected = fingerprints(key, config, arity)
    start = time.monotonic()
    solutions = []
    stats = {"operation_key": key, "grammar": "add-coefficients" if multiply else "add-nor",
             "max_instructions": bound, "attempted_lengths": [], "completed_lengths": [],
             "candidates_examined": 0, "solver_verdicts": {}, "stop_reason": "exhausted_bound"}
    for length in range(bound + 1):
        stats["attempted_lengths"].append(length)
        for steps, output in programs(length, arity, multiply):
            if time.monotonic() - start >= config["seconds_per_key"]:
                stats["stop_reason"] = "timeout"
                break
            if stats["candidates_examined"] >= config["candidate_budget"]:
                stats["stop_reason"] = "candidate_budget"
                break
            stats["candidates_examined"] += 1
            # Every dead program has an equivalent shorter representative in
            # the enumerated grammar. Do not drop states by output signature.
            if live_steps(steps, output, arity) != length:
                continue
            if not matches(steps, output, columns, expected):
                continue
            proof = verify_candidate(key, steps, output, config_hash=config_hash,
                                     timeout_ms=config["verification_timeout_ms"], z3_path=z3_path)
            if on_verdict is not None:
                on_verdict(key, steps, output, proof)
            verdict = proof["status"]
            counts = stats["solver_verdicts"]
            counts[verdict] = counts.get(verdict, 0) + 1
            if verdict == "error":
                raise ValueError(f"{key}: solver or query error: {proof}")
            if verdict == "unsat" and proof["accepted"] is True:
                solutions.append((steps, output, proof))
                if len(solutions) == config["verified_candidate_limit"]:
                    stats["stop_reason"] = "candidate_limit"
                    break
        else:
            stats["completed_lengths"].append(length)
            continue
        break
    unresolved = any(stats["solver_verdicts"].get(s) for s in ("unknown", "timeout"))
    stats["completeness_status"] = (
        "complete_within_bound" if not unresolved and stats["stop_reason"] == "exhausted_bound"
        else "incomplete"
    )
    stats["elapsed_seconds"] = round(time.monotonic() - start, 6)
    return solutions, stats
