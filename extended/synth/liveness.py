"""Candidate-local liveness for the saved instruction order."""


def register_demand(instructions, output, arity, preservation_mask):
    live = {output} | {
        index + 1 for index in range(arity) if preservation_mask & (1 << index)
    }
    peak = len(live - {0})
    for index in reversed(range(len(instructions))):
        _, lhs, rhs = instructions[index]
        live.discard(arity + index + 1)
        live.update((lhs, rhs))
        peak = max(peak, len(live - {0}))
    return peak


def live_steps(instructions, output, arity):
    """Find the definitions that contribute to the candidate output."""
    live = {output}
    count = 0
    for index in reversed(range(len(instructions))):
        dst = arity + index + 1
        if dst in live:
            _, lhs, rhs = instructions[index]
            live.remove(dst)
            live.update((lhs, rhs))
            count += 1
    return count
