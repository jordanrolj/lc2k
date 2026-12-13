"""Map emitted LC2K memory instructions to the wrapped image and executed PCs."""
import re

from . import assemble


def memory_sites(assembly, program):
    kernel = assemble(assembly)
    base = program.symbols["kentry"] - kernel.symbols["kentry"]
    lines = assembly.splitlines()
    data_addresses = set(program.data_addresses)
    sites = []
    for pc in program.code_addresses:
        word = program.words[pc]
        opcode, register = (word >> 22) & 7, (word >> 19) & 7
        kind = None
        slot = None
        offset = word & 0xFFFF
        if offset & 0x8000:
            offset -= 0x10000
        if pc < base:
            if opcode in (2, 3):
                kind = "wrapper"
        else:
            address = pc - base
            line = lines[kernel.source_lines[address] - 1]
            comment = line.partition("#")[2].strip()
            if (word >> 16) != (kernel.words[address] >> 16):
                raise AssertionError("wrapped PC does not match its kernel instruction")
            if comment.startswith("allocator "):
                marker = re.fullmatch(r"allocator (spill|reload) slot=(\d+)", comment)
                if (not marker or opcode != {"spill": 3, "reload": 2}[marker[1]]
                        or register != 5 or not -4096 <= offset < 0):
                    raise AssertionError("invalid allocator spill provenance")
                slot = int(marker[2])
                kind = "allocator"
            elif opcode in (2, 3):
                symbol = line.partition("#")[0].split()[-1]
                if register == 0 and re.fullmatch(r"[gc]\d+", symbol):
                    if program.symbols.get(symbol) != offset or offset not in data_addresses:
                        raise AssertionError("memory operand does not address its emitted data word")
                    kind = "global" if symbol.startswith("g") else "constant"
                else:
                    kind = "other"
        if kind is not None:
            sites.append({"pc": pc, "operation": "load" if opcode == 2 else "store",
                          "kind": kind, "frame_index": slot, "word_offset": offset})
    return sites


def emitted_metrics(assembly, result, program, counts, *, sites=None):
    if sites is None:
        sites = memory_sites(assembly, program)
    dynamic = [0] * 8
    for pc, frequency in counts.items():
        dynamic[(program.words[pc] >> 22) & 7] += frequency
    if (sum(dynamic), dynamic[2], dynamic[3]) != (result.steps, result.loads, result.stores):
        raise AssertionError("PC trace disagrees with simulator counters")
    traffic = {kind: {"load": 0, "store": 0}
               for kind in ("wrapper", "allocator", "global", "constant", "other")}
    for site in sites:
        traffic[site["kind"]][site["operation"]] += counts.get(site["pc"], 0)
    if (sum(t["load"] for t in traffic.values()), sum(t["store"] for t in traffic.values())) != (result.loads, result.stores):
        raise AssertionError("memory provenance does not cover all executed loads and stores")
    return {
        "static_complete_program_instructions": len(program.code_addresses),
        "static_kernel_instructions": sum(pc >= program.symbols["kentry"] for pc in program.code_addresses),
        "dynamic_complete_program_instructions": result.steps,
        "dynamic_add": dynamic[0], "dynamic_nor": dynamic[1], "dynamic_beq": dynamic[4],
        "dynamic_loads": result.loads, "dynamic_stores": result.stores,
        "dynamic_memory_by_kind": traffic,
        "spill_classification": "final frame-slot annotations mapped to executed PCs",
        "static_allocator_spill_stores": sum(s["kind"] == "allocator" and s["operation"] == "store" for s in sites),
        "static_allocator_reload_loads": sum(s["kind"] == "allocator" and s["operation"] == "load" for s in sites),
        "dynamic_allocator_spill_stores": traffic["allocator"]["store"],
        "dynamic_allocator_reload_loads": traffic["allocator"]["load"],
    }
