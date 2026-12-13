"""Frozen direct-IR workloads and independent modular reference calculations.

The fixed-size arrays deliberately use constant indices supported by the LC2K
backend. Cases contain every global word in emitted declaration order.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
import re
from typing import Callable

from harness.backend import LAYOUT, TRIPLE
from harness.benchmark_mir import scheduled_liveness
from harness.inputs import EDGES
from scripts.compare_patterns import lower

ROOT = Path(__file__).resolve().parents[1]
MASK = 0xFFFFFFFF


@dataclass(frozen=True)
class Workload:
    name: str
    family: str
    source: str
    arity: int
    expected_keys: tuple[str, ...]
    globals_count: int
    cases: tuple[dict, ...]
    reference: Callable[[list[int], list[int]], tuple[int, list[int]]]
    metadata: dict


def _global(name, count):
    if count == 1:
        return f"@{name} = global i32 0, align 4"
    return f"@{name} = global [{count} x i32] zeroinitializer, align 4"


def _ptr(name, count, index):
    if count == 1:
        return f"@{name}"
    return f"getelementptr ([{count} x i32], ptr @{name}, i32 0, i32 {index})"


def _load(dest, name, count, index):
    return f"  %{dest} = load i32, ptr {_ptr(name, count, index)}, align 4"


def _store(value, name, count, index):
    return f"  store i32 {value}, ptr {_ptr(name, count, index)}, align 4"


def _source(globals_, signature, lines):
    return TRIPLE + LAYOUT + "\n".join((*globals_, f"define i32 @kernel({signature}) {{", *lines, "}", ""))


def _random_cases(arity, words, random_cases, seed, *, directed=()):
    rng = random.Random(seed)
    cases = []
    for edge in EDGES:
        args = [((edge ^ (i * 0x9E3779B9)) & MASK) for i in range(arity)]
        memory = [((edge + i * 0x01010101) & MASK) for i in range(words)]
        cases.append({"args": args, "memory": memory})
    cases.extend({"args": list(args), "memory": list(memory)} for args, memory in directed)
    for _ in range(random_cases):
        cases.append({"args": [rng.getrandbits(32) for _ in range(arity)],
                      "memory": [rng.getrandbits(32) for _ in range(words)]})
    return tuple(cases)


def _workload(name, family, source, arity, keys, cases, reference, **metadata):
    return Workload(name, family, source, arity, tuple(keys), len(cases[0]["memory"]),
                    cases, reference, metadata)


def _mask_pattern():
    path = ROOT / "results/week3/pattern-exploration/discovery.json"
    data = json.loads(path.read_text())
    pattern, = (row for row in data["word_patterns"] if row["key"] == "bit-select")
    query = path.parent / pattern["proof"]["query_file"]
    if (pattern["proof"]["status"] != "unsat" or pattern["length"] != 4
            or hashlib.sha256(query.read_bytes()).hexdigest() != pattern["proof"]["query_sha256"]):
        raise ValueError("the four-NOR masked merge has no verified prototype")
    return pattern


def _masked_merge(size, variant, cases):
    pattern = _mask_pattern()
    lines = ["entry:"]
    if variant == "separate":
        lines.append("  %inverse = xor i32 %mask, -1")
    total = None
    for i in range(size):
        lines.extend((_load(f"old{i}", "old", size, i),
                      _load(f"new{i}", "new", size, i)))
        if variant == "fused":
            recipe, names = lower(pattern["instructions"],
                                  [f"%new{i}", f"%old{i}", "%mask"], f"merge{i}_")
            lines.extend(recipe)
            merged = names[pattern["output"]]
        else:
            lines.extend((f"  %kept{i} = and i32 %old{i}, %inverse",
                          f"  %selected{i} = and i32 %new{i}, %mask",
                          f"  %merged{i} = or i32 %kept{i}, %selected{i}"))
            merged = f"%merged{i}"
        lines.append(_store(merged, "out", size, i))
        if total is None:
            total = merged
        else:
            lines.append(f"  %sum{i} = add i32 {total}, {merged}")
            total = f"%sum{i}"
    lines.append(f"  ret i32 {total}")

    def reference(args, memory):
        mask = args[0]
        old, new = memory[:size], memory[size:2 * size]
        output = [((a & (~mask & MASK)) | (b & mask)) & MASK for a, b in zip(old, new)]
        return sum(output) & MASK, [*old, *new, *output]

    source = _source((_global("old", size), _global("new", size), _global("out", size)),
                     "i32 %mask", lines)
    keys = ("and", "and", "or") * size if variant == "separate" else ()
    return _workload(f"mask-{size}-{variant}", "mask", source, 1, keys, cases,
                     reference, pair_group=f"mask-{size}", variant=variant,
                     size=size, verified_pattern_id=pattern["proof"]["query_sha256"] if variant == "fused" else None,
                     production_product_sites=0, inline_product_sites=0)


def _multiplication(prefix, x, y, variant):
    from scripts.week4_mul import multiplication_ir
    return multiplication_ir(prefix, x, y, "two-bits" if variant == "two-bit" else variant)


def _dot(size, variant, cases):
    lines = ["entry:"]
    total = "%bias"
    for i in range(size):
        lines.extend((_load(f"lhs{i}", "lhs", size, i),
                      _load(f"rhs{i}", "rhs", size, i)))
        multiplication, product = _multiplication(f"dot{i}", f"%lhs{i}", f"%rhs{i}", variant)
        lines.extend(multiplication)
        lines.append(f"  %sum{i} = add i32 {total}, {product}")
        total = f"%sum{i}"
    lines.extend((_store(total, "out", 1, 0), f"  ret i32 {total}"))

    def reference(args, memory):
        result = (args[0] + sum(a * b for a, b in zip(memory[:size], memory[size:2 * size]))) & MASK
        return result, [*memory[:2 * size], result]

    source = _source((_global("lhs", size), _global("rhs", size), _global("out", 1)),
                     "i32 %bias", lines)
    return _workload(f"dot-{size}-{variant}", "runtime", source, 1,
                     ("and",) * (size * (2 if variant == "two-bit" else 1)),
                     cases, reference, pair_group=f"dot-{size}", variant=variant,
                     size=size, production_product_sites=size if variant == "one-bit" else 0,
                     inline_product_sites=size if variant == "two-bit" else 0,
                     active_products=size,
                     loop_headers=[f"dot{i}.header0" for i in range(size)]
                     if variant == "two-bit" else [])


def _sparse_cases(zero_count, random_cases, seed):
    rng = random.Random(seed)
    cases = []
    for edge in EDGES:
        rhs = [((edge ^ (i * 0x01010101)) & MASK) for i in range(8)]
        lhs = [((edge + i + 1) & MASK) or 1 for i in range(8)]
        for i in range(zero_count):
            lhs[i] = 0
        cases.append({"args": [edge], "memory": [*lhs, *rhs, 0]})
    for _ in range(random_cases):
        lhs = [rng.getrandbits(32) or 1 for _ in range(8)]
        rhs = [rng.getrandbits(32) for _ in range(8)]
        for i in rng.sample(range(8), zero_count):
            lhs[i] = 0
        cases.append({"args": [rng.getrandbits(32)], "memory": [*lhs, *rhs, rng.getrandbits(32)]})
    return tuple(cases)


def _sparse(zero_count, variant, cases):
    size = 8
    lines = ["entry:"]
    total = "%bias"
    for i in range(size):
        lines.extend((_load(f"lhs{i}", "lhs", size, i),
                      _load(f"rhs{i}", "rhs", size, i)))
        if variant == "skip":
            lines.extend((f"  %zero{i} = icmp eq i32 %lhs{i}, 0",
                          f"  br i1 %zero{i}, label %skip{i}, label %multiply{i}",
                          f"multiply{i}:"))
        multiplication, product = _multiplication(f"sparse{i}", f"%lhs{i}", f"%rhs{i}", "one-bit")
        lines.extend(multiplication)
        if variant == "skip":
            lines.extend((f"  br label %next{i}", f"skip{i}:", f"  br label %next{i}",
                          f"next{i}:", f"  %term{i} = phi i32 [ {product}, %multiply{i} ], [ 0, %skip{i} ]"))
            product = f"%term{i}"
        lines.append(f"  %sum{i} = add i32 {total}, {product}")
        total = f"%sum{i}"
    lines.extend((_store(total, "out", 1, 0), f"  ret i32 {total}"))

    def reference(args, memory):
        result = (args[0] + sum(a * b for a, b in zip(memory[:size], memory[size:2 * size]))) & MASK
        return result, [*memory[:2 * size], result]

    source = _source((_global("lhs", size), _global("rhs", size), _global("out", 1)),
                     "i32 %bias", lines)
    return _workload(f"sparse-z{zero_count}-{variant}", "sparse", source, 1,
                     ("and",) * size, cases, reference,
                     pair_group=f"sparse-z{zero_count}", variant=variant, zero_count=zero_count,
                     production_product_sites=8, inline_product_sites=0,
                     active_products=8 if variant == "dense" else 8 - zero_count)


def _filter(variant, cases):
    taps = 3
    lines = ["entry:"]
    for tap in range(taps):
        lines.append(_load(f"coefficient{tap}", "coefficients", taps, tap))
    outputs = []
    for output in range(2):
        products = []
        for tap in range(taps):
            index = output + tap
            lines.append(_load(f"sample{output}_{tap}", "samples", 4, index))
            multiplication, product = _multiplication(
                f"filter{output}t{tap}", f"%sample{output}_{tap}",
                f"%coefficient{tap}", variant)
            lines.extend(multiplication)
            products.append(product)
        lines.extend((f"  %half{output} = add i32 {products[0]}, {products[1]}",
                      f"  %filtered{output} = add i32 %half{output}, {products[2]}",
                      _store(f"%filtered{output}", "out", 2, output)))
        outputs.append(f"%filtered{output}")
    lines.extend((f"  %total = add i32 {outputs[0]}, {outputs[1]}", "  ret i32 %total"))

    def reference(args, memory):
        values = [sum(memory[3 + i + j] * memory[j] for j in range(taps)) & MASK
                  for i in range(2)]
        return sum(values) & MASK, [*memory[:7], *values]

    return _workload(f"filter-3tap-2out-{variant}", "filter",
                     _source((_global("coefficients", taps), _global("samples", 4),
                              _global("out", 2)), "", lines), 0,
                     ("and",) * (12 if variant == "two-bit" else 6), cases, reference,
                     pair_group="filter-3tap-2out", variant=variant, taps=taps, outputs=2,
                     production_product_sites=6 if variant == "one-bit" else 0,
                     inline_product_sites=6 if variant == "two-bit" else 0,
                     active_products=6,
                     loop_headers=[f"filter{i}t{j}.header0" for i in range(2)
                                   for j in range(3)]
                     if variant == "two-bit" else [])


def _hash(interleaved, cases):
    size = 4
    lines = ["entry:"]
    if interleaved:
        lines.extend((_load("initial0", "state", 2, 0),
                      _load("initial1", "state", 2, 1)))
        state = ["%initial0", "%initial1"]
        for i in range(size):
            for lane in range(2):
                index = 2 * i + lane
                lines.extend((_load(f"word{index}", "words", 8, index),
                              f"  %prod{index} = mul i32 {state[lane]}, 31",
                              f"  %next{index} = add i32 %prod{index}, %word{index}"))
                state[lane] = f"%next{index}"
        lines.extend((_store(state[0], "state", 2, 0),
                      _store(state[1], "state", 2, 1),
                      f"  %subtotal = add i32 {state[0]}, {state[1]}",
                      "  %total = add i32 %subtotal, %salt"))
        total = "%total"
    else:
        lines.append(_load("initial", "state", 1, 0))
        total = "%initial"
        for i in range(size):
            lines.extend((_load(f"word{i}", "words", size, i),
                          f"  %prod{i} = mul i32 {total}, 31",
                          f"  %sum{i} = add i32 %prod{i}, %word{i}"))
            total = f"%sum{i}"
        lines.extend((f"  %final = add i32 {total}, %salt", _store("%final", "state", 1, 0)))
        total = "%final"
    lines.append(f"  ret i32 {total}")

    def reference(args, memory):
        if interleaved:
            state = list(memory[:2])
            for i in range(size):
                for lane in range(2):
                    state[lane] = (31 * state[lane] + memory[2 + 2 * i + lane]) & MASK
            return (sum(state) + args[0]) & MASK, [*state, *memory[2:]]
        state = memory[0]
        for word in memory[1:]:
            state = (31 * state + word) & MASK
        state = (state + args[0]) & MASK
        return state, [state, *memory[1:]]

    variant = "interleaved" if interleaved else "single"
    globals_ = ((_global("state", 2), _global("words", 8)) if interleaved
                else (_global("state", 1), _global("words", size)))
    return _workload(f"hash31-{variant}", "hash", _source(globals_, "i32 %salt", lines),
                     1, ("mul:31",) * (2 * size if interleaved else size), cases,
                     reference, variant=variant, streams=2 if interleaved else 1,
                     production_product_sites=0, inline_product_sites=0)


def workloads(random_cases, seed=583):
    """Primary registered cases, with identical inputs inside each paired family."""
    if not 0 <= random_cases <= 10000:
        raise ValueError("random-case budget must be between 0 and 10000")
    rows = []
    for size in (4, 8):
        cases = _random_cases(1, size * 3, random_cases, seed + size)
        rows.extend(_masked_merge(size, variant, cases) for variant in ("separate", "fused"))
    for size in (2, 4):
        cases = _random_cases(1, size * 2 + 1, random_cases, seed + 100 + size)
        rows.extend(_dot(size, variant, cases) for variant in ("one-bit", "two-bit"))
    for zero_count in (0, 2, 4, 6, 8):
        cases = _sparse_cases(zero_count, random_cases, seed + 200 + zero_count)
        rows.extend(_sparse(zero_count, variant, cases) for variant in ("dense", "skip"))
    filter_cases = _random_cases(0, 9, random_cases, seed + 300)
    rows.extend(_filter(variant, filter_cases) for variant in ("one-bit", "two-bit"))
    rows.append(_hash(False, _random_cases(1, 5, random_cases, seed + 400)))
    rows.append(_hash(True, _random_cases(1, 10, random_cases, seed + 401)))
    return tuple(rows)


def _sweep(multiplier, context, cases):
    live_globals = {"low": 0, "medium": 1, "high": 3}[context]
    if context == "low":
        source = _source((), "i32 %x, i32 %a, i32 %b",
                         ("entry:", f"  %product = mul i32 %x, {multiplier}",
                          "  ret i32 %product"))

        def reference(args, memory):
            return (args[0] * multiplier) & MASK, []
    else:
        lines = ["entry:", _load("old", "state", 1, 0)]
        for i in range(live_globals):
            lines.append(_load(f"held{i}", "extra", live_globals, i))
        lines.append(_store("%a", "state", 1, 0))
        for i in range(live_globals):
            lines.append(_store("%a", "extra", live_globals, i))
        lines.extend(("  %zero = icmp eq i32 %x, 0",
                      "  br i1 %zero, label %skip, label %multiply",
                      "skip:"))
        skip_total = "%old"
        for i in range(live_globals):
            lines.append(f"  %skipsum{i} = add i32 {skip_total}, %held{i}")
            skip_total = f"%skipsum{i}"
        lines.extend((f"  ret i32 {skip_total}", "multiply:"))
        lines.append(f"  %product = mul i32 %x, {multiplier}")
        values = ["%x", "%a", "%b", "%old", *(f"%held{i}" for i in range(live_globals))]
        total = None
        for i, value in enumerate(values):
            lines.extend((f"  %joined{i} = or i32 %product, {value}",
                          f"  %nor{i} = xor i32 %joined{i}, -1"))
            if total is None:
                total = f"%nor{i}"
            else:
                lines.append(f"  %sum{i} = add i32 {total}, %nor{i}")
                total = f"%sum{i}"
        lines.extend((_store("%product", "state", 1, 0), f"  ret i32 {total}"))
        source = _source((_global("state", 1), _global("extra", live_globals)),
                         "i32 %x, i32 %a, i32 %b", lines)

        def reference(args, memory):
            product = (args[0] * multiplier) & MASK
            output_memory = [args[1]] * (1 + live_globals)
            if args[0] == 0:
                return sum(memory) & MASK, output_memory
            values = [*args, *memory]
            result = sum((~(product | value)) for value in values) & MASK
            return result, [product, *output_memory[1:]]

    return _workload(f"sweep-{multiplier}-{context}", "sweep", source, 3,
                     (f"mul:{multiplier}",), cases, reference,
                     operation_key=f"mul:{multiplier}", context=context,
                     mir_context=f"sweep-{context}",
                     live_globals=live_globals, target_occurrences=1, variant="policy",
                     production_product_sites=0, inline_product_sites=0)


def sweep_workloads(random_cases, seed=583):
    """One recipe site at fixed low, medium and high surrounding pressure."""
    if not 0 <= random_cases <= 10000:
        raise ValueError("random-case budget must be between 0 and 10000")
    rows = []
    for multiplier in (15, 31, 63):
        for context, globals_count in (("low", 0), ("medium", 2), ("high", 4)):
            cases = _random_cases(3, globals_count, random_cases,
                                  seed + multiplier * 10 + globals_count)
            rows.append(_sweep(multiplier, context, cases))
    return tuple(rows)


def sweep_mir_context(mir, workload, recipe_length):
    """Confirm a single selected multiply and the intended live-through inputs."""
    context = workload.metadata["context"]
    blocks = scheduled_liveness(mir)
    if context == "low":
        multiply, = blocks.values()
        product, = (match[1] for code, _, _ in multiply["instructions"]
                    if (match := re.match(r"\$r1 = COPY (?:killed )?%(\d+)\b", code)))
        skip = None
    else:
        multiply, = (block for block in blocks.values() if block["name"] == "multiply")
        skip, = (block for block in blocks.values() if block["name"] == "skip")
        if not skip["instructions"] or not multiply["instructions"]:
            raise AssertionError("sweep branches disappeared before allocation")
        product, = (match[1] for code, _, _ in multiply["instructions"]
                    if (match := re.match(r"STG (?:killed )?%(\d+), @state\b", code)))

    definitions = {}
    for block in blocks.values():
        for code, regs, _ in block["instructions"]:
            for reg in regs:
                if source := re.search(r"= (COPY \$r[1-3]|LDG @(?:state|extra)(?: \+ \d+)?)\b", code):
                    definitions[reg] = source[1]
    arithmetic = {reg: (position, uses)
                  for position, (code, regs, uses) in enumerate(multiply["instructions"])
                  if re.search(r"= (ADD|NOR)\b", code) for reg in regs}
    recipe = set()
    leaves = {product}
    while generated := leaves & arithmetic.keys():
        recipe.update(generated)
        leaves = (leaves - generated) | set().union(*(arithmetic[reg][1] for reg in generated))
    # SelectionDAG can merge repeated definitions inside a verified recipe.
    if not 0 < len(recipe) <= recipe_length or {definitions.get(reg) for reg in leaves} != {"COPY $r1"}:
        raise AssertionError("sweep's selected multiply does not match its emitted recipe")
    first = min(arithmetic[reg][0] for reg in recipe)
    last = arithmetic[product][0]
    live_before = multiply["live_after"][first - 1] if first else multiply["live_in"]
    live_after = multiply["live_after"][last]
    live_through = {definitions[reg] for reg in live_before & live_after & definitions.keys()}
    expected = set() if skip is None else {"COPY $r1", "COPY $r2", "COPY $r3", "LDG @state"}
    count = workload.metadata["live_globals"]
    if count:
        expected.add("LDG @extra")
        expected.update(f"LDG @extra + {i}" for i in range(1, count))
    if live_through != expected:
        raise AssertionError(f"sweep {context} live-through sources {live_through} differ from {expected}")
    if skip is not None and not ({reg for reg, source in definitions.items() if source.startswith("LDG @")} <= skip["live_in"]):
        raise AssertionError("skip path does not retain the loaded global values")
    return {"peak_live_virtual_gprs": max(len(regs) for block in blocks.values()
                                           for regs in [block["live_in"], *block["live_after"]]),
            "recipe_vregs": sorted(recipe), "live_through_sources": sorted(live_through),
            "scheduled_recipe_instructions": len(recipe), "source_count": len(live_through),
            "skip_block_checked": skip is not None}
