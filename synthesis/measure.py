"""Scheduled virtual-register liveness and allocated LC2K memory provenance."""

from collections import Counter
import json
import re

from harness import assemble
from harness.backend import wrap

VREG = re.compile(r"%([0-9]+)\b")
BLOCK = re.compile(r"^  bb\.(\d+)(?:\.([^: (]+))?.*:$")
ALLOC_STACK_OP = re.compile(r"\b(LD|ST)\b[^:]*%stack\.(\d+)")
FINAL_STACK_OP = re.compile(r"\b(LD|ST)\b[^:]*\$r5, (-?\d+) :: .*%stack\.(\d+)")


def trace_rows(stderr, prefix):
    return [json.loads(line[len(prefix):]) for line in stderr.splitlines()
            if line.startswith(prefix)]


def mir_body(mir):
    return mir.split("\nbody:", 1)[1].split("\n", 1)[1].split("\n...", 1)[0]


def scheduled_pressure(mir):
    """Solve liveness on the scheduled, PHI-eliminated machine CFG."""
    blocks = {}
    for line in mir_body(mir).splitlines():
        if header := BLOCK.fullmatch(line):
            block = {"name": header[2] or "", "successors": [], "instructions": []}
            blocks[int(header[1])] = block
        elif line.strip().startswith("successors:"):
            block["successors"] = [int(b) for b in re.findall(r"%bb\.(\d+)", line)]
        elif line.strip() and not line.strip().startswith("liveins:"):
            instruction = line.split(" :: ", 1)[0]
            if " PHI " in instruction:
                raise ValueError("scheduled MIR still contains a PHI")
            lhs, sep, rhs = instruction.partition(" = ")
            defs = {int(r) for r in VREG.findall(lhs)} if sep else set()
            uses = {int(r) for r in VREG.findall(rhs if sep else lhs)}
            block["instructions"].append((defs, uses))
    if not blocks or not any(b["instructions"] for b in blocks.values()):
        raise ValueError("no scheduled MIR instructions")
    incoming = {b: set() for b in blocks}

    def live_out(block):
        return set().union(*(incoming[b] for b in block["successors"]))

    changed = True
    while changed:
        changed = False
        for number, block in reversed(blocks.items()):
            live = live_out(block)
            for defs, uses in reversed(block["instructions"]):
                live = (live - defs) | uses
            if incoming[number] != live:
                incoming[number] = live
                changed = True

    result = {}
    for number, block in blocks.items():
        live = live_out(block)
        through = live & incoming[number]
        peak = len(live)
        for defs, uses in reversed(block["instructions"]):
            through -= defs
            live = (live - defs) | uses
            peak = max(peak, len(live))
        result[number] = {"name": block["name"], "peak_virtual": peak,
                          "live_through_virtual": sorted(through)}
    return {"peak_virtual": max(b["peak_virtual"] for b in result.values()), "blocks": result}


def finalized_spills(mir):
    slots = {int(i): int(offset) for i, offset in re.findall(
        r"id: (\d+),[^\n]*type: spill-slot, offset: (-?\d+), size: 4,", mir)}
    rows = Counter()
    for opcode, offset, slot in FINAL_STACK_OP.findall(mir_body(mir)):
        slot, offset = int(slot), int(offset)
        if slots.get(slot) != offset * 4:
            raise ValueError("frame byte offset differs from emitted word offset")
        rows["reload" if opcode == "LD" else "spill", slot, offset] += 1
    return rows


def address_map(assembly, trace, allocated, finalized):
    """Link MFI-authenticated assembly records to decoded instruction addresses."""
    allocated_ops = Counter(opcode for opcode, _ in ALLOC_STACK_OP.findall(mir_body(allocated)))
    final_ops = finalized_spills(finalized)
    for opcode, kind in (("LD", "reload"), ("ST", "spill")):
        if sum(n for (k, _, _), n in final_ops.items() if k == kind) > allocated_ops[opcode]:
            raise ValueError("finalized spill traffic exceeds allocated MIR")
    program = assemble(wrap(assembly))
    entry = program.symbols["kentry"]
    spill_pc = {"spill": set(), "reload": set()}
    loops = {}
    mapped = Counter()
    records = []
    for record in trace:
        pc = entry + record["word"]
        kind = record["kind"]
        if pc not in program.code_addresses:
            raise ValueError(f"trace maps outside emitted code at {pc}")
        word = program.words[pc]
        opcode = word >> 22 & 7
        if kind == "block":
            if program.symbols[f"b{record['block']}"] != pc or opcode != 7:
                raise ValueError("block trace disagrees with assembled label")
            prefix = "lc2k.mul.head."
            if record["ir"].startswith(prefix):
                site = record["ir"][len(prefix):]
                if site in loops:
                    raise ValueError(f"ambiguous loop header {site}")
                loops[site] = pc
            continue
        base, register = (word >> 19) & 7, (word >> 16) & 7
        offset = (word & 0xffff) - ((word & 0x8000) << 1)
        if (kind not in spill_pc or opcode != (2 if kind == "reload" else 3) or
                base != 5 or base != record["base"] or offset != record["offset"] or
                register != record["register"] or pc in spill_pc[kind]):
            raise ValueError(f"spill trace disagrees with assembled instruction at {pc}")
        spill_pc[kind].add(pc)
        mapped[kind, record["slot"], offset] += 1
        records.append({**record, "pc": pc, "stack_address": 61440 + offset})
    if mapped != final_ops:
        raise ValueError("assembly spill map differs from finalized allocated MIR")
    # The leaf ABI reserves r5 for the frame. Independently require that the
    # provenance map covers every framed memory access in the assembled image.
    for pc in program.code_addresses:
        word = program.words[pc]
        opcode = word >> 22 & 7
        if (word >> 19 & 7) == 5 and opcode in (2, 3):
            if pc not in spill_pc["reload" if opcode == 2 else "spill"]:
                raise ValueError(f"unmapped frame memory instruction at {pc}")
    return program, spill_pc, loops, records
