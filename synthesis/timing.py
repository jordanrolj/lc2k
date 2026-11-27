"""Instruction-trace estimates for a five-stage, in-order LC2K model."""

MODEL = "five-stage-in-order-v1"


def estimate(execution, memory_cycles):
    """Base issue, fill/drain, blocking data memory, load-use, taken flush."""
    if memory_cycles < 1:
        raise ValueError("memory latency must be at least one cycle")
    previous_load = None
    memory = load_use = flushes = 0
    for _, word, taken in execution:
        op, a, b = (word >> 22) & 7, (word >> 19) & 7, (word >> 16) & 7
        sources = (a, b) if op in (0, 1, 3, 4) else (a,) if op in (2, 5) else ()
        # Include store data in the EX-stage forwarding rule.
        load_use += previous_load in sources
        memory += op in (2, 3)
        flushes += taken
        previous_load = b if op == 2 and b else None
    issue = len(execution)
    fill_drain = 4 if issue else 0
    blocking = (memory_cycles - 1) * memory
    return {"cycles": issue + fill_drain + blocking + load_use + 2 * flushes,
            "instructions": issue, "memory_traffic": memory, "blocking_memory_cycles": blocking,
            "load_use_stalls": load_use, "flush_cycles": 2 * flushes}
