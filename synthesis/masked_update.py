"""Proof and LLVM IR rendering for the benchmark-only masked update."""

import hashlib

from . import recipes

INPUTS = ("new", "old", "mask")
REFERENCE = "(bvor (bvand old (bvnot mask)) (bvand new mask))"
# The four-NOR bit-select found in 0317a75, with inputs numbered before zero.
OPERANDS = ((2, 3), (0, 4), (1, 2), (5, 6))


def proof_record(config, solver):
    code = [["NOR", lhs, rhs] for lhs, rhs in OPERANDS]
    query = recipes.inequivalence_query(INPUTS, code, REFERENCE, config["solver_timeout_ms"])
    return {
        "source_revision": "0317a75",
        "input_order": list(INPUTS),
        "code": code,
        "reference": REFERENCE,
        "configuration_sha256": recipes.digest(config),
        "semantics_sha256": recipes.digest(recipes.SEMANTICS),
        "solver": solver,
        "verification_status": "unsat",
        "query": query,
        "query_sha256": hashlib.sha256(query.encode()).hexdigest(),
    }


def fused_fixture(baseline):
    """Keep the benchmark's loads, stores, and checksum and replace each merge."""
    for word in range(4):
        original = (
            f"  %inv{word} = xor i32 %mask{word}, -1\n"
            f"  %keep{word} = and i32 %old{word}, %inv{word}\n"
            f"  %take{word} = and i32 %new{word}, %mask{word}\n"
            f"  %merge{word} = or i32 %keep{word}, %take{word}\n"
        )
        if baseline.count(original) != 1:
            raise ValueError(f"expected one masked-update expression for word {word}")
        values = [f"%{name}{word}" for name in INPUTS] + ["0"]
        replacement = []
        for step, (lhs, rhs) in enumerate(OPERANDS):
            either = f"%fused{word}_{step}"
            dest = f"%merge{word}" if step == len(OPERANDS) - 1 else f"{either}_nor"
            if values[rhs] == "0":
                replacement.append(f"  {dest} = xor i32 {values[lhs]}, -1\n")
            else:
                replacement.extend((f"  {either} = or i32 {values[lhs]}, {values[rhs]}\n",
                                    f"  {dest} = xor i32 {either}, -1\n"))
            values.append(dest)
        baseline = baseline.replace(original, "".join(replacement))
    return "; Generated from masked-update.ll and the verified four-NOR recipe.\n" + baseline


def replay(record, baseline, fixture, config, z3):
    if record != proof_record(config, record["solver"]):
        raise ValueError("stale masked-update proof evidence")
    if fixture != fused_fixture(baseline):
        raise ValueError("fused masked-update IR differs from the proved sequence")
    if recipes.solve(z3, record["query"], config["solver_timeout_ms"]) != "unsat":
        raise ValueError("fused masked-update proof replay failed")
