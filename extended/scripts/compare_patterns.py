#!/usr/bin/env python3
"""Verify and compare the LC2K expression and multiply-loop prototypes."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.backend import LAYOUT, TRIPLE, check_result, compile_ir, execute
from harness.inputs import input_vectors, variable_input_vectors
from harness.metrics import emitted_metrics
from scripts.search_patterns import DEFAULT_OUTPUT, discover
from synth.mul_template import check_mask_trace, mask_trace
from synth.semantics import MASK

RANDOM_CASES = 1000


def lower(code, inputs, stem):
    names = ["0", *inputs]
    lines = []
    for i, (op, left, right) in enumerate(code):
        a, b = names[left], names[right]
        result = f"%{stem}{i}"
        if op == "ADD":
            lines.append(f"  {result} = add i32 {a}, {b}")
        elif a == "0":
            lines.append(f"  {result} = xor i32 {b}, -1")
        elif a == b:
            lines.append(f"  {result} = xor i32 {a}, -1")
        else:
            intermediate = f"%{stem}{i}.or"
            lines.extend((f"  {intermediate} = or i32 {a}, {b}",
                          f"  {result} = xor i32 {intermediate}, -1"))
        names.append(result)
    return lines, names


def build_kernel(directory, name, text):
    source = directory / f"{name}.ll"
    source.write_text(TRIPLE + LAYOUT + text + "\n")
    return compile_ir(source, directory / f"{name}.as", extra=("-lc2k-synth", "-O2"))


def measure_expression(assembly, vectors, expected):
    metrics = None
    for values in vectors:
        counts = {} if metrics is None else None
        observation, program = execute(assembly, values, pc_counts=counts)
        check_result(observation.registers[1], expected(*values))
        if counts is not None:
            metrics = emitted_metrics(assembly, observation, program, counts)
    return metrics


def word_patterns(directory, discovery):
    result = {}
    specifications = {
        "subtract": (2, lambda a, b: a - b),
        "and-not": (2, lambda a, b: a & ~b),
        "xor": (2, lambda a, b: a ^ b),
        "bit-select": (3, lambda a, b, m: (a & m) | (b & ~m)),
    }
    separate_operations = {
        "and-not": ("  %neg = xor i32 %v2, -1", "  %out = and i32 %v1, %neg"),
        "bit-select": ("  %neg = xor i32 %v3, -1", "  %selected = and i32 %v1, %v3",
                       "  %kept = and i32 %v2, %neg", "  %out = or i32 %selected, %kept"),
    }
    for recipe in discovery["word_patterns"]:
        key = recipe["key"]
        arity, expected = specifications[key]
        inputs = [f"%v{i}" for i in range(1, 1 + arity)]
        lines, names = lower(recipe["instructions"], inputs, "step")
        signature = ", ".join(f"i32 {v}" for v in inputs)
        source = "\n".join([f"define i32 @kernel({signature}) {{", *lines,
                            f"  ret i32 {names[recipe['output']]}", "}"])
        vectors = input_vectors(arity, RANDOM_CASES)
        fused = build_kernel(directory, key, source)
        result[key] = {"executions": len(vectors), "fused": measure_expression(fused, vectors, expected)}
        if key in separate_operations:
            source = "\n".join((f"define i32 @kernel({signature}) {{", *separate_operations[key],
                                "  ret i32 %out", "}"))
            separate = build_kernel(directory, key + "-separate", source)
            result[key]["separate"] = measure_expression(separate, vectors, expected)
            result[key]["executions"] += len(vectors)
    return result


def multiply_fixture(rounds, branch_test, pressure):
    signature = "i32 %x, i32 %y" + (", i32 %z" if pressure else "")
    lines = [f"define i32 @kernel({signature}) {{", "entry:"]
    if pressure:
        lines = ["@held = global i32 0, align 4", *lines, "  %old = load i32, ptr @held, align 4",
                 "  store i32 %z, ptr @held, align 4"]
    if branch_test is not None:
        lines.append("  %not_y = xor i32 %y, -1")
    lines.append("  br label %header0")
    for i in range(rounds):
        lines.append(f"header{i}:")
        if i == 0:
            for name, init in (("sum", "0"), ("term", "%x"), ("mask", "1")):
                lines.append(f"  %{name} = phi i32 [ {init}, %entry ], [ %next_{name}{rounds-1}, %step{rounds-1} ]")
            total, term, mask = "%sum", "%term", "%mask"
        if branch_test is None:
            lines.extend((f"  %bits{i} = and i32 %y, {mask}",
                          f"  %has_bit{i} = icmp ne i32 %bits{i}, 0"))
        else:
            code, names = lower(branch_test["instructions"], ["%y", mask, "%not_y"], f"bit{i}_")
            a, b = (names[index] for index in branch_test["compare"])
            comparison = "eq" if branch_test["equal"] else "ne"
            lines.extend((*code, f"  %has_bit{i} = icmp {comparison} i32 {a}, {b}"))
        lines.extend((f"  br i1 %has_bit{i}, label %add{i}, label %step{i}",
                      f"add{i}:", f"  %added{i} = add i32 {term}, {total}",
                      f"  br label %step{i}", f"step{i}:",
                      f"  %next_sum{i} = phi i32 [ {total}, %header{i} ], [ %added{i}, %add{i} ]",
                      f"  %next_term{i} = add i32 {term}, {term}",
                      f"  %next_mask{i} = add i32 {mask}, {mask}"))
        total, term, mask = f"%next_sum{i}", f"%next_term{i}", f"%next_mask{i}"
        if i + 1 < rounds:
            lines.append(f"  br label %header{i+1}")
    lines.extend((f"  %done = icmp eq i32 {mask}, 0", "  br i1 %done, label %exit, label %header0",
                  "exit:"))
    if pressure:
        for j, value in enumerate(("%y", "%z", "%old")):
            lines.extend((f"  %or{j} = or i32 {total}, {value}", f"  %nor{j} = xor i32 %or{j}, -1"))
        lines.extend(("  %partial = add i32 %nor0, %nor1", "  %checksum = add i32 %partial, %nor2",
                      f"  store i32 {total}, ptr @held, align 4", "  ret i32 %checksum"))
    else:
        lines.append(f"  ret i32 {total}")
    return "\n".join((*lines, "}"))


def compare_multiply(directory, discovery):
    proofs = discovery["multiply_branch"]["candidates"]
    exact, = [candidate for candidate in proofs if candidate["unrestricted_proof"]["status"] == "unsat"]
    masks = mask_trace()
    if not check_mask_trace(masks) or len(masks[::2]) != 17:
        raise AssertionError("grouped loop requires 16 pairs with no intermediate zero mask")
    result = {}
    for pressure in (False, True):
        scope = "pressure" if pressure else "plain"
        arity = 3 if pressure else 2
        inputs = variable_input_vectors(arity, RANDOM_CASES)
        examples = ((6, 7, 11), (1, 0, 11), (0x80000001, 0xFFFFFFFF, 11))
        for variant, rounds, bit_test in (
                ("and-bit-test", 1, None), ("nor-beq", 1, exact), ("two-bits", 2, None)):
            key = f"mul-{scope}-{variant}"
            asm = build_kernel(directory, key, multiply_fixture(rounds, bit_test, pressure))
            example_rows = []
            for argv in [*(p[:arity] for p in examples), *inputs]:
                counts = {}
                x, y = argv[:2]
                old = (x ^ 0x13579BDF) & MASK
                memory = {"g0": old} if pressure else None
                product = (x * y) & MASK
                expected = (sum(~(product | value) for value in (y, argv[2], old)) if pressure else product)
                observation, program = execute(asm, argv, global_words=memory, pc_counts=counts)
                check_result(observation.registers[1], expected)
                if pressure:
                    check_result(observation.memory[program.symbols["g0"]], product)
                if len(example_rows) < len(examples):
                    example_rows.append({"inputs": argv, "metrics": emitted_metrics(asm, observation, program, counts)})
            result[key] = {"executions": len(inputs) + len(examples), "examples": example_rows}
            print(key, [row["metrics"]["dynamic_complete_program_instructions"] for row in example_rows], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    directory = args.output.resolve()
    discovery = discover(directory)
    results = {"schema_version": 1, "random_cases_per_kernel": RANDOM_CASES,
               "word_patterns": word_patterns(directory, discovery),
               "multiply": compare_multiply(directory, discovery)}
    total = sum(row["executions"] for key in ("word_patterns", "multiply") for row in results[key].values())
    results["executions"] = total
    (directory / "simulation.json").write_text(json.dumps(results, indent=2) + "\n")
    print(f"{total:,} simulator executions passed")


if __name__ == "__main__":
    main()
