"""Deterministic LC2K recipe search and proof replay."""

from __future__ import annotations

import hashlib
import itertools
import json
import random
import subprocess
import time

MASK = 0xffffffff
EDGE = (0, 1, 2, 0x7fffffff, 0x80000000, MASK, 0xaaaaaaaa, 0x55555555)
SEMANTICS = {
    "width": 32, "zero": 0, "add": "bvadd", "nor": "bvnot(bvor)",
    "and": "bvand", "or": "bvor", "mul.constant": "bvmul",
    "operand_numbering": "inputs, zero, previous outputs",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def arity(operation):
    if operation in ("and", "or"):
        return 2
    if operation.startswith("mul:") and 0 <= int(operation[4:]) <= MASK:
        return 1
    raise ValueError(f"unknown recipe operation {operation}")


def evaluate(code, inputs):
    values = [*inputs, 0]
    for op, a, b in code:
        x, y = values[a], values[b]
        values.append((x + y if op == "ADD" else ~(x | y)) & MASK)
    return values[-1]


def reference(operation, inputs):
    x = inputs[0]
    if operation == "and":
        return x & inputs[1]
    if operation == "or":
        return x | inputs[1]
    return x * int(operation[4:]) & MASK


def demand(code, n, live_inputs):
    live = set(live_inputs) | {n + len(code)}
    peak = len(live)
    for i in range(len(code) - 1, -1, -1):
        _, a, b = code[i]
        live.remove(n + 1 + i)
        live.update(value for value in (a, b) if value != n)
        peak = max(peak, len(live))
    return peak


def inequivalence_query(inputs, code, expected, timeout):
    values = [*inputs, "#x00000000"]
    lines = ["(set-logic QF_BV)", f"(set-option :timeout {timeout})"]
    lines += [f"(declare-fun {x} () (_ BitVec 32))" for x in inputs]
    for i, (op, a, b) in enumerate(code):
        x, y = values[a], values[b]
        expr = f"(bvadd {x} {y})" if op == "ADD" else f"(bvnot (bvor {x} {y}))"
        values.append(f"t{i}")
        lines.append(f"(define-fun t{i} () (_ BitVec 32) {expr})")
    lines += [f"(assert (distinct {values[-1]} {expected}))", "(check-sat)"]
    return "\n".join(lines) + "\n"


def query(operation, code, timeout):
    n = arity(operation)
    if operation.startswith("mul:"):
        expected = f"(bvmul x #x{int(operation[4:]):08x})"
    else:
        expected = f"(bv{operation} x y)"
    return inequivalence_query(("x", "y")[:n], code, expected, timeout)


def solve(z3, smt, timeout):
    try:
        proc = subprocess.run([z3, "-in"], input=smt, text=True,
                              capture_output=True, timeout=timeout / 1000 + 2)
    except subprocess.TimeoutExpired:
        return "timeout"
    if proc.returncode or proc.stdout.strip() not in ("sat", "unsat", "unknown"):
        raise ValueError(f"invalid solver response: {proc.stderr or proc.stdout}")
    return proc.stdout.strip()


def candidate(operation, code, config, version):
    n = arity(operation)
    if not code:
        raise ValueError("empty recipe")
    for i, (op, a, b) in enumerate(code):
        if op not in ("ADD", "NOR") or not 0 <= a <= b < n + 1 + i:
            raise ValueError("invalid recipe instruction")
    costs = [demand(code, n, [i for i in range(n) if mask & (1 << i)])
             for mask in range(1 << n)]
    return {
        "id": digest([operation, code]), "operation": operation, "code": code,
        "length": len(code), "demand_by_live_mask": costs,
        "semantics_sha256": digest(SEMANTICS), "configuration_sha256": digest(config),
        "solver": version, "query": query(operation, code, config["solver_timeout_ms"]),
    }


def connected(code, n):
    used = {value for _, a, b in code for value in (a, b)}
    return all(value in used for value in range(n + 1, n + len(code)))


def sequences(operation, length):
    n = arity(operation)

    def visit(code, coefficients):
        if len(code) == length:
            yield code, (coefficients[-1] if coefficients is not None else None)
            return
        for b in range(n + 1 + len(code)):
            for a in range(b + 1):
                if coefficients is not None:
                    value = (coefficients[a] + coefficients[b]) & MASK
                    # The ADD-only chain computes the coefficient of x.
                    yield from visit((*code, ("ADD", a, b)), (*coefficients, value))
                else:
                    for op in ("ADD", "NOR"):
                        yield from visit((*code, (op, a, b)), None)

    yield from visit((), (1, 0) if n == 1 else None)


def frontier(pool):
    kept = set()
    for record in pool:
        for i, demand_at_mask in enumerate(record["demand_by_live_mask"]):
            cost = (record["length"], demand_at_mask)
            others = ((other["length"], other["demand_by_live_mask"][i]) for other in pool)
            if not any(a <= cost[0] and b <= cost[1] and (a, b) != cost for a, b in others):
                kept.add(record["id"])
    return [r for r in pool if r["id"] in kept]


def search(operation, limit, config, z3, version):
    n = arity(operation)
    rng = random.Random(config["seed"])
    samples = list(itertools.product(EDGE, repeat=n))
    samples += [tuple(rng.getrandbits(32) for _ in range(n))
                for _ in range(config["random_filter_inputs"])]
    expected = [(values, reference(operation, values)) for values in samples]
    proofs, outcomes = [], {}
    examined = 0
    stop = "length_bound"
    start = time.perf_counter()
    for length in range(1, limit + 1):
        for code, coefficient in sequences(operation, length):
            if examined >= config["candidate_budget_per_operation"]:
                stop = "candidate_budget"
                break
            examined += 1
            if coefficient is not None and coefficient != int(operation[4:]):
                continue
            if not connected(code, n) or any(evaluate(code, v) != answer for v, answer in expected):
                continue
            record = candidate(operation, code, config, version)
            result = solve(z3, record["query"], config["solver_timeout_ms"])
            outcomes[result] = outcomes.get(result, 0) + 1
            if result == "unsat":
                proofs.append(record)
            if sum(outcomes.values()) >= config["proof_budget_per_operation"]:
                stop = "proof_budget"
                break
        if stop != "length_bound":
            break
    return {
        "operation": operation, "max_length": limit, "candidates_examined": examined,
        "solver_outcomes": outcomes, "stop": stop, "seconds": time.perf_counter() - start,
        "verified": [r["id"] for r in proofs], "frontier": [r["id"] for r in frontier(proofs)],
    }, proofs


def solver_version(z3):
    return subprocess.check_output([z3, "--version"], text=True).strip()


def replay(bundle, config, z3):
    if bundle["configuration_sha256"] != digest(config) or bundle["semantics_sha256"] != digest(SEMANTICS):
        raise ValueError("stale proof bundle hashes")
    records = bundle["recipes"]
    ids = set()
    for record in records:
        code, operation = record["code"], record["operation"]
        if not connected(code, arity(operation)):
            raise ValueError("proof contains dead recipe instructions")
        fresh = candidate(operation, code, config, record["solver"])
        if record != fresh or record["id"] in ids:
            raise ValueError("stale or duplicate recipe evidence")
        if solve(z3, fresh["query"], config["solver_timeout_ms"]) != "unsat":
            raise ValueError(f"proof replay failed for {fresh['id']}")
        ids.add(record["id"])
    return records


def header(records):
    lines = ["// Generated by scripts/synthesis.py after UNSAT proof replay."]
    for i, r in enumerate(records):
        steps = ", ".join(f"{{RecipeOpcode::{op}, {a}, {b}}}" for op, a, b in r["code"])
        lines.append(f"constexpr RecipeStep Steps{i}[] = {{{steps}}};")
    lines.append(f"constexpr std::array<Recipe, {len(records)}> RecipePool = {{")
    for i, r in enumerate(records):
        lines.append(f'    Recipe{{"{r["operation"]}", "{r["id"]}", Steps{i}, {r["demand_by_live_mask"][-1]}}},')
    return "\n".join([*lines, "};", ""])
