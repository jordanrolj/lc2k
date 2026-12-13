"""Proof evidence for the supplied 32-round mask-and-double multiplication loop.

The mask-and-double algorithm is prescribed, not discovered by search. Its AND
component is generated and proved independently. The argument is induction in
the ring of 32-bit words: after i rounds a=x*2^i and acc=x*(y mod 2^i).
SMT checks the component-dependent branch, prefix decomposition, and ADD
updates at every bit; exact modular mask progression proves termination.
This argument does not prove LLVM lowering, allocation, or the simulator.
"""
from __future__ import annotations

import hashlib
import json

from .semantics import (
    ISA_SPEC_HASH, MASK, isa_expression, source_expression, source_spec_hash, validate_sequence,
)
from .verify import PINNED_Z3_VERSION, replay_query, verify_candidate

TEMPLATE_ID = "mul32-mask-double-v1"
ROUNDS = 32


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()


def template_definition():
    """Canonical supplied algorithm; there are no hand-written AND instructions."""
    return {"schema_version": 1, "template_id": TEMPLATE_ID, "word_bits": 32,
            "operation_key": "mul", "source_operation": "mul_i32_variable",
            "source_expression": "(bvmul x0 x1)", "rounds": ROUNDS,
            "initial": {"acc": 0, "a": "x", "mask": 1},
            "body": ["bit_test = generated_and(y, mask)",
                     "if bit_test != 0: acc = ADD(acc, a)",
                     "a = ADD(a, a)", "mask = ADD(mask, mask)"],
            "continue": "mask != 0", "result": "acc",
            "generated_components": ["and"], "native_components": ["ADD", "BEQ", "PHI"],
            "algorithm_origin": "prescribed 32-round mask-and-double algorithm; not synthesized"}


TEMPLATE_HASH = _digest(template_definition())


def mask_trace():
    values = [1]
    for _ in range(ROUNDS):
        values.append((values[-1] + values[-1]) & MASK)
    return values


def check_mask_trace(values):
    """Check all 32 transitions and that the loop has no earlier exit."""
    return (isinstance(values, list) and len(values) == ROUNDS + 1 and
            all(type(value) is int and 0 <= value <= MASK for value in values) and
            values[0] == 1 and values[-1] == 0 and
            all(values[i] == 2**i for i in range(ROUNDS)) and
            all(values[i + 1] == (2 * values[i]) % (2**32) for i in range(ROUNDS)))


def _header(timeout_ms):
    if type(timeout_ms) is not int or timeout_ms <= 0:
        raise ValueError("timeout_ms must be a positive integer")
    return ["(set-logic QF_BV)", f"(set-option :timeout {timeout_ms})"]


def build_round_query(index, instructions, output, *, timeout_ms=1000,
                      accumulator_opcode="ADD", term_opcode="ADD", mask_opcode="ADD"):
    """Check one full-width round with the actual generated AND component.

    Opcode keyword arguments exist for deliberate negative tests. Production
    certificates always use the fixed template's native ADD updates.
    """
    if type(index) is not int or not 0 <= index < ROUNDS:
        raise ValueError("round index must be in [0,31]")
    checked = validate_sequence(instructions, 2, output)
    mask, old_prefix, new_prefix = 2**index, 2**index - 1, 2**(index + 1) - 1
    lines = [f"; {TEMPLATE_ID}: bit round {index}", *_header(timeout_ms),
             "(declare-fun y () (_ BitVec 32))",
             "(declare-fun acc () (_ BitVec 32))",
             "(declare-fun a () (_ BitVec 32))",
             "(define-fun v0 () (_ BitVec 32) #x00000000)",
             "(define-fun v1 () (_ BitVec 32) y)",
             f"(define-fun v2 () (_ BitVec 32) (_ bv{mask} 32))"]
    for i, (opcode, lhs, rhs) in enumerate(checked):
        lines.append(f"(define-fun v{i + 3} () (_ BitVec 32) "
                     f"{isa_expression(opcode, f'v{lhs}', f'v{rhs}')})")
    actual_add = isa_expression(accumulator_opcode, "acc", "a")
    actual_double = isa_expression(term_opcode, "a", "a")
    actual_mask = isa_expression(mask_opcode, "v2", "v2")
    lines.extend([
        f"(define-fun bit () Bool (distinct v{output} #x00000000))",
        "(define-fun reference_bit () Bool (distinct (bvand y v2) #x00000000))",
        f"(define-fun next_acc () (_ BitVec 32) (ite bit {actual_add} acc))",
        "(define-fun reference_acc () (_ BitVec 32) (ite reference_bit (bvadd acc a) acc))",
        f"(assert (or (distinct next_acc reference_acc)",
        f"  (distinct {actual_double} (bvmul a (_ bv2 32)))",
        f"  (distinct {actual_mask} (_ bv{(2 * mask) & MASK} 32))",
        f"  (distinct (bvand y (_ bv{new_prefix} 32))",
        f"    (bvadd (bvand y (_ bv{old_prefix} 32)) (ite bit v2 #x00000000)))))",
        "(check-sat)"])
    return "\n".join(lines) + "\n"


def _endpoint_queries(timeout_ms):
    header = _header(timeout_ms)
    initial = ["; invariant base i=0", *header,
               "(declare-fun x () (_ BitVec 32))", "(declare-fun y () (_ BitVec 32))",
               "(assert (or (distinct #x00000000 (bvmul x (bvand y #x00000000)))",
               "            (distinct x (bvmul x #x00000001))))", "(check-sat)"]
    final = ["; all 32 multiplier bits have been processed", *header,
             "(declare-fun y () (_ BitVec 32))",
             "(assert (distinct (bvand y #xffffffff) y))", "(check-sat)"]
    return [("initial", "\n".join(initial) + "\n"),
            ("final", "\n".join(final) + "\n")]


def verify_template(and_candidate, pool_hash, config_hash, *, timeout_ms=1000, z3_path="z3"):
    """Build self-contained deterministic proof evidence, accepting UNSAT only."""
    instructions, output = and_candidate["instructions"], and_candidate["output_value"]
    if and_candidate.get("operation_key") != "and":
        raise ValueError("the multiplication bit test must bind a generated AND candidate")
    checked = validate_sequence(instructions, 2, output)
    identity = {"schema_version": 1, "operation_key": "and", "word_bits": 32,
                "input_order": ["x0", "x1"], "available_constants": [0],
                "instructions": [list(step) for step in checked], "output_value": output,
                "source_expression": source_expression("and"),
                "source_spec_hash": source_spec_hash("and"), "isa_spec_hash": ISA_SPEC_HASH,
                "search_config_hash": config_hash}
    if (_digest({name: and_candidate[name] for name in identity}) != _digest(identity) or
            and_candidate["candidate_id"] != _digest(identity) or
            and_candidate["verification_status"] != "unsat" or
            and_candidate["solver_version"] != PINNED_Z3_VERSION):
        raise ValueError("multiplication AND component identity or provenance is stale")
    component = verify_candidate("and", instructions, output, timeout_ms=timeout_ms,
                                 config_hash=config_hash, z3_path=z3_path)
    if component["status"] != "unsat" or component["accepted"] is not True:
        raise ValueError(f"multiplication AND component is unproved ({component['status']})")
    queries = [("component-and", component["query"]), *_endpoint_queries(timeout_ms)]
    queries.extend((f"round-{i:02d}", build_round_query(i, instructions, output,
                                                     timeout_ms=timeout_ms)) for i in range(ROUNDS))
    checks = []
    for name, query in queries:
        result = replay_query(query, timeout_ms=timeout_ms, z3_path=z3_path)
        if result["status"] != "unsat" or result["accepted"] is not True:
            raise ValueError(f"multiplication {name} proof is inconclusive or false ({result['status']})")
        checks.append({"name": name, "query": query,
                       "query_sha256": hashlib.sha256(query.encode()).hexdigest(),
                       "status": "unsat", "solver_version": result["solver_version"]})
    trace = mask_trace()
    if not check_mask_trace(trace):
        raise ValueError("multiplication mask trace does not terminate after exactly 32 rounds")
    coefficients = [{"round": i, "a_coefficient": pow(2, i, 2**32),
                     "next_a_coefficient": pow(2, i + 1, 2**32)} for i in range(ROUNDS)]
    if any((2 * step["a_coefficient"]) % 2**32 != step["next_a_coefficient"]
           for step in coefficients):
        raise ValueError("multiplication invariant coefficient update is inconsistent")
    return {"schema_version": 1, "template_id": TEMPLATE_ID, "template_hash": TEMPLATE_HASH,
            "operation_key": "mul", "source_operation": "mul_i32_variable", "word_bits": 32,
            "rounds": ROUNDS, "verification_status": "verified", "pool_hash": pool_hash,
            "component_candidates": {"and": and_candidate["candidate_id"]},
            "component_query_sha256": component["query_sha256"],
            "isa_spec_hash": ISA_SPEC_HASH, "source_spec_hash": source_spec_hash("mul"),
            "search_config_hash": config_hash, "solver_version": PINNED_Z3_VERSION,
            "proof_method": "algebraic_induction_with_SMT_rounds_and_exact_modular_mask_trace",
            "invariant": ["a_i = x*2^i modulo 2^32",
                          "acc_i = x*(y modulo 2^i) modulo 2^32"],
            "induction_argument": [
                "Initially a=x, acc=0, mask=1, so the invariant holds for i=0.",
                "Each checked round proves prefix_(i+1)=prefix_i+b_i*2^i and the selected bit condition.",
                "With the invariant, acc'=x*prefix_i+b_i*(x*2^i)=x*(prefix_i+b_i*2^i) by distributivity modulo 2^32.",
                "Native doubling gives a'=x*2^(i+1); the exact coefficient progression is checked.",
                "The mask trace has its first zero after 32 rounds, independently of x and y.",
                "At i=32 the checked prefix is y, hence acc=x*y modulo 2^32."],
            "induction_coefficients": coefficients, "mask_trace": trace,
            "first_zero_round": ROUNDS, "checks": checks,
            "scope": "supplied algorithm + bound component; LLVM lowering/allocation/execution require independent tests"}
