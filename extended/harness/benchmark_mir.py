"""Check LC2K benchmark contexts in the pinned LLVM's textual MIR dumps."""
from collections import Counter
import re


VREG = re.compile(r"%(\d+)\b")
BLOCK = re.compile(r"bb\.(\d+)(?:\.([^\s:]+))?(?: \([^\n]+\))?:")


def scheduled_blocks(mir):
    blocks = {}
    if "\nbody:" not in mir or not re.search(r"(?m)^\s*hasCalls:\s+false$", mir):
        raise AssertionError("expected scheduled leaf MIR")
    for line in mir.split("\nbody:", 1)[1].splitlines()[1:]:
        line = line.strip()
        match = BLOCK.fullmatch(line)
        if match:
            block = {"name": match[2], "successors": [], "instructions": []}
            blocks[match[1]] = block
        elif line.startswith("successors:"):
            block["successors"] = re.findall(r"%bb\.(\d+)", line)
        elif line and line != "..." and not line.startswith("liveins:"):
            code = line.split("::", 1)[0].strip()
            defs, separator, operands = code.partition(" = ")
            if not separator:
                defs, operands = "", defs
            if re.search(r"\bPHI\b|\bundef %\d+", operands):
                raise AssertionError("expected defined post-PHI virtual operands")
            block["instructions"].append((code, set(VREG.findall(defs)), set(VREG.findall(operands))))
    return blocks


def scheduled_liveness(mir):
    """Count virtual GPRs live before/after each instruction, excluding fixed registers."""
    blocks = scheduled_blocks(mir)
    live_in = {number: set() for number in blocks}
    while True:
        changed = False
        for number, block in reversed(list(blocks.items())):
            live = set().union(*(live_in[n] for n in block["successors"]))
            after = []
            for _, defs, uses in reversed(block["instructions"]):
                after.append(live)
                live = (live - defs) | uses
            block["live_after"] = after[::-1]
            if live != live_in[number]:
                live_in[number] = live
                changed = True
        if not changed:
            break
    for number, block in blocks.items():
        block["live_in"] = live_in[number]
    return blocks


def check_context(mir, context, recipe_length):
    blocks = scheduled_liveness(mir)
    peak = max(len(regs) for block in blocks.values()
               for regs in [block["live_in"], *block["live_after"]])
    evidence = {"peak_live_virtual_gprs": peak}
    if context == "structured":
        header, = (b for b in blocks.values() if (b["name"] or "").endswith(".header"))
        continuation, = (b for b in blocks.values() if (b["name"] or "").endswith(".continuation"))
        across_loop = header["live_in"] & continuation["live_in"]
        globals_loaded = set().union(*(defs for b in blocks.values() for code, defs, _ in b["instructions"]
                                      if re.search(r"\bLDG @live\b", code)))
        across_arguments = sorted(int(m[1]) for b in blocks.values() for code, defs, _ in b["instructions"]
                                  if defs & across_loop and (m := re.search(r"= COPY \$r([1-3])$", code)))
        if not globals_loaded <= across_loop:
            raise AssertionError("expected global inputs to remain live across the multiply loop")
        evidence.update(live_at_header=sorted(header["live_in"]), across_loop=sorted(across_loop),
                        globals_across_loop=sorted(globals_loaded), arguments_across_loop=across_arguments)
    elif context in ("x-dies", "x-survives", "pressure-4", "pressure-5"):
        sources = {reg: code.split(" = ")[1] for b in blocks.values() for code, defs, _ in b["instructions"]
                   for reg in defs if re.search(r"= (COPY \$r[1-3]\b|LDG @)", code)}
        if context.startswith("pressure-"):
            block, = (b for b in blocks.values() if b["name"] == "multiply")
            product, = (m[1] for code, _, _ in block["instructions"]
                        if (m := re.match(r"STG (?:killed )?%(\d+), @state\b", code)))
            expected_sources = {"COPY $r1", "COPY $r2", "COPY $r3", "LDG @state, implicit $r0"}
            if context == "pressure-5":
                expected_sources.add("LDG @extra, implicit $r0")
        else:
            block, = blocks.values()
            product, = (m[1] for code, _, _ in block["instructions"]
                        if (m := re.match(r"\$r1 = COPY (?:killed )?%(\d+)\b", code)))
            expected_sources = set()
            if context == "x-survives":
                x, = (reg for reg, origin in sources.items() if origin == "COPY $r1")
                tail, = (uses for code, defs, uses in block["instructions"]
                         if product in defs and "= NOR " in code)
                product, = tail - {x}
                expected_sources = {"COPY $r1"}
        arithmetic = {reg: (i, uses) for i, (code, defs, uses) in enumerate(block["instructions"])
                      if re.search(r"= (ADD|NOR)\b", code) for reg in defs}
        recipe = set()
        leaves = {product}
        while derived := leaves & arithmetic.keys():
            recipe.update(derived)
            leaves = (leaves - derived) | set().union(*(arithmetic[v][1] for v in derived))
        if len(recipe) != recipe_length or {sources[v] for v in leaves} != {"COPY $r1"}:
            raise AssertionError("scheduled multiply does not match the selected recipe length and input")
        first, last = min(arithmetic[v][0] for v in recipe), arithmetic[product][0]
        live_after = block["live_after"][last]
        live_before = block["live_after"][first - 1] if first else block["live_in"]
        across = {v: sources[v] for v in sorted(live_before & live_after & sources.keys())}
        if set(across.values()) != expected_sources:
            raise AssertionError(f"{context}: unexpected live-through sources {across}")
        evidence.update(product_vreg=product, recipe_vregs=sorted(recipe), live_through=across)
    return evidence


def check_allocated_spills(allocated, sites):
    """Cross-check emitter provenance with allocated MIR memory operands and frame offsets."""
    frame = {}
    for slot, offset, size in re.findall(
        r"\{ id: (\d+), name: [^,]*, type: spill-slot, offset: (-?\d+), size: (\d+),", allocated
    ):
        if int(size) != 4 or int(offset) % 4:
            raise AssertionError("spill slots must occupy aligned LC2K words")
        frame[int(slot)] = int(offset) // 4
    expected = Counter()
    for kind, offset, slot in re.findall(
        r"\b(LD|ST) [^\n]*?\$r5, (-?\d+)\s+:: [^\n]*?%stack\.(\d+)\b", allocated
    ):
        if frame.get(int(slot)) != int(offset):
            raise AssertionError("allocated spill offset disagrees with its frame object")
        expected[("load" if kind == "LD" else "store", int(slot), int(offset))] += 1
    actual = Counter((site["operation"], site["frame_index"], site["word_offset"])
                     for site in sites if site["kind"] == "allocator")
    if expected != actual or any(site["kind"] == "other" for site in sites):
        raise AssertionError(f"allocated MIR and emitted memory provenance disagree: {expected} vs {actual}")
    return frame
