#!/usr/bin/env python3
"""Replay benchmark prototype proofs and exercise deliberate failure cases."""
import argparse
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.tools.check_generated_export import inspect
from harness.backend import LAYOUT, TRIPLE, check_result, compile_ir, execute
from scripts.bench import WORKLOADS, check_known_spill, frozen_cases
from scripts.search_patterns import prove
from scripts.week4_mul import verify_two_bit_template
from synth.cli import EXPORT, RECIPES, read_json, write_json


def prototype_proofs(output):
    patterns = ROOT / "results/week3/pattern-exploration"
    saved, = (p for p in read_json(patterns / "discovery.json")["word_patterns"] if p["key"] == "bit-select")
    output.mkdir(parents=True)
    # Match the archived SMT text and regenerate it from the same sequence used in the fixture.
    info = prove(output, "bit-select", 3, saved["instructions"],
                 "(bvor (bvand v1 v3) (bvand v2 (bvnot v3)))", f"v{saved['output']}")
    if info != saved["proof"] or (patterns / "bit-select.smt2").read_bytes() != (output / "bit-select.smt2").read_bytes():
        raise AssertionError("masked-expression proof is stale")
    grouped = verify_two_bit_template(output / "two-bit")
    proof = {"bit_select": {**info, "instructions": saved["instructions"]}, "two_bit": grouped}
    write_json(output / "proofs.json", proof)
    return proof


def expect_rejection(action, error_type, reason):
    try:
        action()
    except error_type as error:
        if reason not in str(error):
            raise AssertionError(f"unexpected rejection: {error}") from error
        return {"status": "rejected_as_expected", "diagnostic": reason}
    raise AssertionError(f"checker accepted deliberate failure: {reason}")


def verify_failures(output):
    output.mkdir(parents=True)
    flags = ("-O2", "-lc2k-synth")
    header = TRIPLE + LAYOUT
    and_source = ROOT / "tests/synthesis/fixtures/and.ll"
    asm = compile_ir(and_source, output / "and.as", extra=flags)
    wrong = asm.replace("        nor ", "        add ", 1)
    if asm == wrong:
        raise AssertionError("could not corrupt the emitted Boolean computation")
    (output / "wrong-result.as").write_text(wrong)
    checks = {}
    # This input makes the changed NOR affect the returned AND.
    checks["wrong_result"] = expect_rejection(
        lambda: check_result(execute(wrong, [0xFFFFFFFF, 0xFFFFFFFF])[0].registers[1], 0xFFFFFFFF),
        AssertionError, "expected 0xffffffff")

    missing = output / "missing.ll"
    missing.write_text(header + "define i32 @kernel(i32 %x) { %p = mul i32 %x, 65537\n ret i32 %p }\n")
    checks["missing_rule"] = expect_rejection(
        lambda: compile_ir(missing, output / "missing.as", extra=flags), RuntimeError, "mul:65537")

    export_path = EXPORT / "manifest.json"
    export = read_json(export_path)
    temporary = (output / "stale-export").resolve()
    for name in {*export["files"], str(export_path.relative_to(ROOT))}:
        copy = temporary / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, copy)
    if not inspect(temporary)["valid"]:
        raise AssertionError("proof copy must start intact")
    stale = temporary / export["structured"]["proof_path"]
    stale.write_bytes(stale.read_bytes() + b"\n")
    damaged = inspect(temporary)
    if damaged["valid"] or damaged["structured_valid"]:
        raise AssertionError("configure checker accepted a modified proof")
    checks["stale_proof"] = {"status": "rejected_as_expected", "diagnostic": damaged["reason"]}

    overlong = next(c for c in read_json(RECIPES / "pool.json")["candidates"]
                    if c["operation_key"] == "mul:15" and c["instruction_count"] == 6)
    sweep_flags = (*flags, "-lc2k-synth-policy=synth-regs", "-lc2k-extra-instructions=0",
                   "-lc2k-sweep-key=mul:15", f"-lc2k-sweep-candidate-id={overlong['candidate_id']}")
    checks["outside_delta"] = expect_rejection(
        lambda: compile_ir(ROOT / "tests/synthesis/fixtures/mul-15.ll", output / "too-long.as",
                           extra=sweep_flags), RuntimeError, "exceeds the configured extra-instruction bound")
    checks["outside_delta"]["candidate_id"] = overlong["candidate_id"]

    pressure, = (w for w in WORKLOADS if w.name == "pressure-15")
    spill = output / "spill"
    spill.mkdir()
    shutil.copyfile(ROOT / pressure.source, spill / "input.ll")
    compile_ir(spill / "input.ll", spill / "kernel.as", extra=flags)
    trace = check_known_spill(spill, frozen_cases(pressure))
    checks["nonspill_load"] = {"status": "rejected_as_expected", "trace": trace}

    infinite = "kentry noop\nspin beq 0 0 spin\n"
    (output / "nonterminating.as").write_text(infinite)
    checks["nontermination"] = expect_rejection(
        lambda: execute(infinite, max_steps=100), AssertionError, "execution timeout")

    unsupported = output / "unsupported.ll"
    unsupported.write_text(header + "define i32 @kernel(i32 %x) { %p = shl i32 %x, 1\n ret i32 %p }\n")
    checks["unsupported_shift"] = expect_rejection(
        lambda: compile_ir(unsupported, output / "unsupported.as", extra=flags),
        RuntimeError, "shl")
    write_json(output / "checks.json", checks)
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    proof = prototype_proofs(args.output / "proofs")
    checks = verify_failures(args.output / "negative")
    print(f"Replayed bit select and {len(proof['two_bit']['checks'])} full-width paired rounds")
    print(f"Confirmed {len(checks)} deliberate rejections")


if __name__ == "__main__":
    main()
