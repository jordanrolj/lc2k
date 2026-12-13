#!/usr/bin/env python3
"""Search and verify a small set of LC2K expression and branch patterns."""
import argparse
from itertools import combinations
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from synth.liveness import register_demand
from synth.mul_template import check_mask_trace, mask_trace
from synth.semantics import MASK, isa_expression, validate_sequence
from synth.verify import replay_query

DEFAULT_OUTPUT = ROOT / "build/pattern-exploration"
PROOF_TIMEOUT_MS = 2000
PROGRAM_LIMIT_PER_LENGTH = 1_000_000


def programs(arity, length, operations):
    """Enumerate backwards, keeping each definition used by the output."""
    choices = [tuple((op, left, right) for op in operations
                     for left in range(arity + i + 1)
                     for right in range(left, arity + i + 1))
               for i in range(length)]
    code = [None] * length

    def visit(i, live):
        if i < 0:
            yield tuple(code)
            return
        destination = 1 << (arity + i + 1)
        if not live & destination:
            return
        live ^= destination
        for step in choices[i]:
            code[i] = step
            _, left, right = step
            yield from visit(i - 1, live | (1 << left) | (1 << right))

    yield from visit(length - 1, 1 << (arity + length))


def values(code, inputs, mask):
    registers = [0, *inputs]
    for op, left, right in code:
        a, b = registers[left], registers[right]
        registers.append((a + b if op == "ADD" else ~(a | b)) & mask)
    return registers


def prove(directory, key, arity, code, source, actual, *, guard=None, invariant=None, expected="unsat"):
    validate_sequence(code, arity, arity + len(code))
    formal_inputs = arity - int(invariant is not None)
    query = ["(set-logic QF_BV)", f"(set-option :timeout {PROOF_TIMEOUT_MS})",
             "(define-fun v0 () (_ BitVec 32) #x00000000)"]
    query.extend(f"(declare-fun v{i} () (_ BitVec 32))" for i in range(1, formal_inputs + 1))
    if invariant is not None:
        query.append(f"(define-fun v{arity} () (_ BitVec 32) {invariant})")
    for i, (op, left, right) in enumerate(code, arity + 1):
        query.append(f"(define-fun v{i} () (_ BitVec 32) {isa_expression(op, f'v{left}', f'v{right}')})")
    if guard is not None:
        query.append(f"(assert {guard})")
    query.extend((f"(assert (distinct {source} {actual}))", "(check-sat)"))
    result = replay_query("\n".join(query) + "\n", timeout_ms=PROOF_TIMEOUT_MS)
    query_file = f"{key}.smt2"
    (directory / query_file).write_text(result["query"])
    outcomes = (expected,) if isinstance(expected, str) else expected
    if result["status"] not in outcomes:
        raise ValueError(f"{key}: expected {expected}, got {result['status']}: {result['reason']}")
    return {"status": result["status"], "solver_version": result["solver_version"],
            "query_file": query_file, "query_sha256": result["query_sha256"]}


def expressions(directory):
    rng = random.Random(583)
    subtract_samples = [(0, 1), (1, 0), (MASK, 1), (0x80000000, 1)]
    subtract_samples += [tuple(rng.getrandbits(32) for _ in range(2)) for _ in range(6)]
    goals = [
        ("subtract", 2, lambda a, b: a - b, "(bvsub v1 v2)", ("ADD", "NOR"), 3),
        ("and-not", 2, lambda a, b: a & ~b, "(bvand v1 (bvnot v2))", ("NOR",), 3),
        ("xor", 2, lambda a, b: a ^ b, "(bvxor v1 v2)", ("NOR",), 5),
        ("bit-select", 3, lambda a, b, m: (a & m) | (b & ~m),
         "(bvor (bvand v1 v3) (bvand v2 (bvnot v3)))", ("NOR",), 5),
    ]
    for name, arity, reference, source, grammar, bound in goals:
        if grammar == ("NOR",):
            rows = 1 << arity
            tables = tuple(sum(((i >> j) & 1) << i for i in range(rows)) for j in range(arity))
            samples, word_mask = [tables], (1 << rows) - 1
        else:
            samples, word_mask = subtract_samples, MASK
        expected = [(sample, reference(*sample) & word_mask) for sample in samples]
        best = None
        all_inputs = (1 << arity) - 1
        counts = []
        for length in range(bound + 1):
            examined = matches = 0
            for code in programs(arity, length, grammar):
                outputs = range(arity + 1) if length == 0 else (arity + length,)
                for result in outputs:
                    examined += 1
                    if examined > PROGRAM_LIMIT_PER_LENGTH:
                        raise ValueError(f"{name}: exceeded exploration budget at length {length}")
                    if any(values(code, sample, word_mask)[result] != target for sample, target in expected):
                        continue
                    matches += 1
                    demand = register_demand(code, result, arity, all_inputs)
                    rank = (length, demand, code, result)
                    if best is None or rank < best:
                        best = rank
            counts.append({"length": length, "programs": examined, "sample_matches": matches})
        if best is None:
            raise ValueError(f"{name}: no candidate found through length {bound}")
        length, peak, code, result = best
        demands = [register_demand(code, result, arity, mask) for mask in range(1 << arity)]
        yield {"key": name, "grammar": grammar, "search_by_length": counts,
               "instructions": code, "output": result, "length": length,
               "peak_live_with_all_inputs_preserved": peak, "peak_live_by_mask": demands,
               "proof": prove(directory, name, arity, code, source, f"v{result}")}


def branch_search(directory):
    masks = mask_trace()
    if not check_mask_trace(masks):
        raise ValueError("multiply masks do not satisfy the one-hot invariant")
    rng = random.Random(584)
    ys = (0, 1, 2, 3, MASK, 0x80000000, 0xAAAAAAAA, 0x55555555,
          *(rng.getrandbits(32) for _ in range(10)))
    samples = [(y, m, ~y & MASK, bool(y & m)) for m in masks[:-1] for y in ys]
    result = {}
    guard = "(and (distinct v2 v0) (= (bvand v2 (bvsub v2 #x00000001)) v0))"
    source = "(distinct (bvand v1 v2) v0)"
    for length in (0, 1):
        candidates = []
        tested = 0
        for code in programs(3, length, ("ADD", "NOR")):
            outputs = [values(code, sample[:3], MASK) for sample in samples]
            for lhs, rhs in combinations(range(4 + length), 2):
                if length and rhs != 3 + length:
                    continue
                for equal in (True, False):
                    tested += 1
                    if all(((v[lhs] == v[rhs]) == equal) == sample[-1] for v, sample in zip(outputs, samples)):
                        candidates.append((code, lhs, rhs, equal))
        result[str(length)] = {"tested": tested, "sample_matches": len(candidates)}
        for i, (code, lhs, rhs, equal) in enumerate(candidates):
            actual = f"({'=' if equal else 'distinct'} v{lhs} v{rhs})"
            key = f"mul-bit-test-{length}-{i}"
            record = {"instructions": code, "compare": [lhs, rhs], "equal": equal,
                      "one_hot_proof": prove(directory, f"{key}-one-hot", 3, code, source, actual,
                                             guard=guard, invariant="(bvnot v1)"),
                      "unrestricted_proof": prove(directory, f"{key}-unrestricted", 3, code, source, actual,
                                                   invariant="(bvnot v1)", expected=("sat", "unsat"))}
            result.setdefault("candidates", []).append(record)
    result["xor_zero_proof"] = prove(directory, "xor-branch", 2, (),
                                    "(= (bvxor v1 v2) v0)", "(= v1 v2)")
    return result


def discover(directory):
    directory.mkdir(parents=True, exist_ok=True)
    results = {"schema_version": 1, "word_bits": 32, "word_pattern_seed": 583,
               "multiply_branch_seed": 584, "program_limit_per_length": PROGRAM_LIMIT_PER_LENGTH,
               "verification_timeout_ms": PROOF_TIMEOUT_MS,
               "word_patterns": list(expressions(directory)), "multiply_branch": branch_search(directory)}
    (directory / "discovery.json").write_text(json.dumps(results, indent=2) + "\n")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    results = discover(args.output.resolve())
    for item in results["word_patterns"]:
        print(item["key"], item["length"], "instructions", item["instructions"], item["proof"]["status"])
    for candidate in results["multiply_branch"].get("candidates", ()):
        print("bit test", candidate["instructions"], candidate["compare"],
              candidate["unrestricted_proof"]["status"])


if __name__ == "__main__":
    main()
