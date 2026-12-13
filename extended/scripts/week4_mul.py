#!/usr/bin/env python3
"""Generate two-bit LC2K multiply IR and prove its full-width loop transitions.

The one-bit choice emits an ordinary LLVM ``mul i32`` and is handled by the
existing, proof-bound Week 2 backend. The two-bit choice is a separately
labelled controlled IR variant. Every arithmetic operation remains LLVM IR
until the normal LC2K SelectionDAG and register allocator process it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.tools.check_generated_export import inspect
from synth.cli import pool_identity_hash, read_json, write_json, write_text
from synth.semantics import isa_expression, validate_sequence
from synth.verify import PINNED_Z3_VERSION, replay_query, verify_candidate

TEMPLATE_ID = "mul32-two-bits-v1"
PAIR_COUNT = 16
DEFAULT_OUTPUT = ROOT / "build/week4-two-bit-proof"


def header_names(prefix: str, variant: str) -> tuple[str, ...]:
    """Loop-entry block names that survive pinned LLVM code generation.

    The second bit test's source block can merge into its predecessor. The
    first header remains the loop backedge target and executes 16 times.
    """
    if variant == "one-bit":
        return ()
    if variant != "two-bits":
        raise ValueError(f"unknown multiplication variant {variant}")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9.]*", prefix):
        raise ValueError("prefix must be a distinct LLVM name starting with a letter")
    return (f"{prefix}.header0",)


def multiplication_ir(prefix: str, x: str, y: str, variant: str) -> tuple[list[str], str]:
    """Return self-contained IR lines and the product SSA name.

    The caller appends these lines in an open basic block and can append its
    continuation immediately after the returned lines. ``one-bit`` uses the
    production multiply path. ``two-bits`` ends in ``<prefix>.exit``.
    """
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9.]*", prefix):
        raise ValueError("prefix must be a distinct LLVM name starting with a letter")
    if not all(re.fullmatch(r"%[A-Za-z0-9._]+|-?\d+", value) for value in (x, y)):
        raise ValueError("multiply inputs must be SSA names or i32 integer literals")
    if variant == "one-bit":
        result = f"%{prefix}.product"
        return [f"  {result} = mul i32 {x}, {y}"], result
    header_names(prefix, variant)

    def value(name: str) -> str:
        return f"%{prefix}.{name}"

    def label(name: str) -> str:
        return f"{prefix}.{name}"

    lines = [f"  br label %{label('init')}", f"{label('init')}:",
             f"  br label %{label('header0')}", f"{label('header0')}:",
             f"  {value('acc')} = phi i32 [ 0, %{label('init')} ], "
             f"[ {value('next_sum1')}, %{label('step1')} ]",
             f"  {value('term')} = phi i32 [ {x}, %{label('init')} ], "
             f"[ {value('next_term1')}, %{label('step1')} ]",
             f"  {value('mask')} = phi i32 [ 1, %{label('init')} ], "
             f"[ {value('next_mask1')}, %{label('step1')} ]"]
    total, term, mask = value("acc"), value("term"), value("mask")
    for bit in range(2):
        if bit:
            lines.append(f"{label('header1')}:")
        lines.extend((f"  {value(f'bits{bit}')} = and i32 {y}, {mask}",
                      f"  {value(f'has_bit{bit}')} = icmp ne i32 {value(f'bits{bit}')}, 0",
                      f"  br i1 {value(f'has_bit{bit}')}, label %{label(f'add{bit}')}, "
                      f"label %{label(f'step{bit}')}",
                      f"{label(f'add{bit}')}:",
                      f"  {value(f'added{bit}')} = add i32 {total}, {term}",
                      f"  br label %{label(f'step{bit}')}",
                      f"{label(f'step{bit}')}:",
                      f"  {value(f'next_sum{bit}')} = phi i32 [ {total}, %{label(f'header{bit}')} ], "
                      f"[ {value(f'added{bit}')}, %{label(f'add{bit}')} ]",
                      f"  {value(f'next_term{bit}')} = add i32 {term}, {term}",
                      f"  {value(f'next_mask{bit}')} = add i32 {mask}, {mask}"))
        total, term, mask = (value(f"next_sum{bit}"), value(f"next_term{bit}"),
                             value(f"next_mask{bit}"))
        if bit == 0:
            lines.append(f"  br label %{label('header1')}")
    lines.extend((f"  {value('done')} = icmp eq i32 {mask}, 0",
                  f"  br i1 {value('done')}, label %{label('exit')}, label %{label('header0')}",
                  f"{label('exit')}:"))
    return lines, total


def build_pair_query(pair: int, and_instructions: list, and_output: int,
                     timeout_ms: int = 2000) -> str:
    """Seek a counterexample to both conditional ADDs and mask/term updates."""
    if not 0 <= pair < PAIR_COUNT:
        raise ValueError("pair index must be between 0 and 15")
    code = validate_sequence(and_instructions, 2, and_output)
    first = 1 << (2 * pair)
    second = (first << 1) & 0xFFFFFFFF
    old_prefix = first - 1
    next_prefix = (first << 2) - 1 if pair != PAIR_COUNT - 1 else 0xFFFFFFFF
    lines = [f"; {TEMPLATE_ID}: pair {pair}", "(set-logic QF_BV)",
             f"(set-option :timeout {timeout_ms})",
             "(declare-fun y () (_ BitVec 32))",
             "(declare-fun acc () (_ BitVec 32))",
             "(declare-fun term () (_ BitVec 32))",
             f"(define-fun mask0 () (_ BitVec 32) (_ bv{first} 32))",
             "(define-fun mask1 () (_ BitVec 32) (bvadd mask0 mask0))",
             "(define-fun term1 () (_ BitVec 32) (bvadd term term))"]
    for bit, mask in ((0, "mask0"), (1, "mask1")):
        lines.extend((f"(define-fun b{bit}v0 () (_ BitVec 32) #x00000000)",
                      f"(define-fun b{bit}v1 () (_ BitVec 32) y)",
                      f"(define-fun b{bit}v2 () (_ BitVec 32) {mask})"))
        for i, (opcode, lhs, rhs) in enumerate(code, 3):
            lines.append(f"(define-fun b{bit}v{i} () (_ BitVec 32) "
                         f"{isa_expression(opcode, f'b{bit}v{lhs}', f'b{bit}v{rhs}')})")
        lines.append(f"(define-fun bit{bit} () Bool (distinct b{bit}v{and_output} #x00000000))")
    lines.extend((
        "(define-fun sum0 () (_ BitVec 32) (ite bit0 (bvadd acc term) acc))",
        "(define-fun sum1 () (_ BitVec 32) (ite bit1 (bvadd sum0 term1) sum0))",
        "(define-fun ref0 () Bool (distinct (bvand y mask0) #x00000000))",
        "(define-fun ref1 () Bool (distinct (bvand y mask1) #x00000000))",
        "(define-fun ref_sum () (_ BitVec 32) (bvadd (ite ref1 term1 #x00000000) "
        "(bvadd acc (ite ref0 term #x00000000))))",
        f"(assert (or (distinct sum1 ref_sum)",
        f"  (distinct mask1 (_ bv{second} 32))",
        f"  (distinct (bvadd mask1 mask1) (_ bv{(first << 2) & 0xFFFFFFFF} 32))",
        "  (distinct (bvadd term1 term1) (bvmul term (_ bv4 32)))",
        f"  (distinct (bvand y (_ bv{next_prefix} 32))",
        f"    (bvadd (bvand y (_ bv{old_prefix} 32))",
        f"      (bvadd (ite ref0 mask0 #x00000000) (ite ref1 mask1 #x00000000))))))",
        "(check-sat)"))
    return "\n".join(lines) + "\n"


def mask_trace() -> list[int]:
    trace = [1]
    for _ in range(PAIR_COUNT):
        trace.append((trace[-1] * 4) & 0xFFFFFFFF)
    return trace


def verify_two_bit_template(output: Path, timeout_ms: int = 2000) -> dict:
    """Save reproducible UNSAT queries for the separately generated loop."""
    if type(timeout_ms) is not int or timeout_ms <= 0:
        raise ValueError("timeout must be positive")
    pool = read_json(ROOT / "recipes/generated/pool.json")
    export = read_json(ROOT / "backend/generated/manifest.json")
    integrity = inspect(ROOT)
    if not integrity["valid"] or not integrity["structured_valid"]:
        raise ValueError("active generated export failed its integrity check")
    component_id = export["structured"]["component_candidates"]["and"]
    candidate, = (c for c in pool["candidates"] if c["candidate_id"] == component_id)
    if (pool_identity_hash(pool["candidates"]) != export["pool_hash"]
            or candidate["verification_status"] != "unsat"):
        raise ValueError("stale verified AND component")
    config_hash = candidate["search_config_hash"]
    proof = verify_candidate("and", candidate["instructions"], candidate["output_value"],
                             config_hash=config_hash, timeout_ms=timeout_ms)
    if proof["status"] != "unsat" or proof["accepted"] is not True:
        raise ValueError("generated AND component failed fresh verification")
    output.mkdir(parents=True, exist_ok=True)
    checks = []
    for pair in range(PAIR_COUNT):
        query = build_pair_query(pair, candidate["instructions"], candidate["output_value"], timeout_ms)
        result = replay_query(query, timeout_ms=timeout_ms)
        if result["status"] != "unsat" or result["accepted"] is not True:
            raise ValueError(f"pair {pair} is unproved ({result['status']})")
        path = output / f"pair-{pair:02d}.smt2"
        write_text(path, query)
        checks.append({"pair": pair, "query": path.name,
                       "sha256": hashlib.sha256(query.encode()).hexdigest(),
                       "status": "unsat", "solver_version": result["solver_version"]})
    trace = mask_trace()
    if (trace != [1 << (2 * i) for i in range(PAIR_COUNT)] + [0]
            or any(value == 0 for value in trace[:-1])):
        raise ValueError("two-bit mask does not terminate after 16 pairs")
    ir, product = multiplication_ir("proof", "%x", "%y", "two-bits")
    descriptor = {"schema_version": 1, "template_id": TEMPLATE_ID,
                  "source_operation": "mul_i32_variable", "word_bits": 32,
                  "pairs": PAIR_COUNT, "bit_rounds": PAIR_COUNT * 2,
                  "generator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  "generated_ir_sha256": hashlib.sha256(("\n".join(ir) + "\n").encode()).hexdigest(),
                  "generated_product_name": product,
                  "pool_hash": export["pool_hash"], "and_candidate_id": component_id,
                  "and_query_sha256": proof["query_sha256"],
                  "and_proof_status": "unsat", "solver_version": PINNED_Z3_VERSION,
                  "mask_trace": trace, "first_zero_pair": PAIR_COUNT,
                  "checks": checks,
                  "proof_method": "induction using two SMT-checked bit transitions per pair, "
                  "modular ADDs, and exact mask termination",
                  "scope": "controlled LLVM IR template and generated AND component; compiler and simulator require separate checks"}
    write_json(output / "proof.json", descriptor)
    return descriptor


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout-ms", type=int, default=2000)
    args = parser.parse_args()
    try:
        result = verify_two_bit_template(args.output, args.timeout_ms)
    except (OSError, ValueError, KeyError) as error:
        print(f"two-bit proof: {error}", file=sys.stderr)
        return 1
    print(f"{result['template_id']}: {len(result['checks'])} UNSAT pair checks; "
          f"first zero after {result['first_zero_pair']} pairs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
