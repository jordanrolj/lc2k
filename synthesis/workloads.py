"""Independent workload oracles and deterministic benchmark inputs."""

import random

from .recipes import EDGE, MASK


def cases_for(name, seed, edge_count, random_count):
    word_counts = {"and-pressure": 8, "multiply-pressure": 8, "masked-update": 13,
                   "masked-update-fused": 13, "dot": 8, "dot-sparse": 8, "rolling-hash": 6,
                   "mul15-pressure": 1}
    arg_counts = {"mul15": 1, "mul-neg3": 1, "mul15-pressure": 3,
                  "masked-update": 0, "masked-update-fused": 0, "dot": 0, "dot-sparse": 0}
    argc, words = arg_counts.get(name, 2), word_counts.get(name, 0)
    rng = random.Random(seed)
    cases = []
    for index in range(edge_count + random_count):
        if index < edge_count:
            args = [EDGE[(index + 4 * j) % len(EDGE)] for j in range(argc)]
            if index == 4 and argc >= 2:
                args[1] = MASK
            memory = [EDGE[(index + 3 * j) % len(EDGE)] for j in range(words)]
            if name in ("dot", "dot-sparse") and index == 0:
                memory = [0] * 8
            if name == "mul15-pressure" and index == 1:
                # Reuse the directed input from the original 15x spill example.
                args, memory = [6, 7, 11], [244751178]
        else:
            args = [rng.getrandbits(32) for _ in range(argc)]
            memory = [rng.getrandbits(32) for _ in range(words)]
            if name in ("dot", "dot-sparse"):
                for i in range(4):
                    # An explicit mix of dense and sparse inputs, including full-width words.
                    if rng.randrange(3) == 0:
                        memory[i + 4 * rng.randrange(2)] = 0
        cases.append({"args": args, "memory": memory,
                      "kind": "edge" if index < edge_count else "random"})
    return cases


def expected(name, case):
    args, memory = case["args"], list(case["memory"])
    loops = []
    if name in ("and", "or", "multiply"):
        x, y = args
        answer = {"and": x & y, "or": x | y, "multiply": x * y}[name]
        if name == "multiply":
            loops = [32]
    elif name == "mul15":
        answer = args[0] * 15
    elif name == "mul-neg3":
        answer = args[0] * -3
    elif name == "mul15-pressure":
        x, a, b = args
        old, = memory
        if x == 0:
            answer = old
            memory[0] = a
        else:
            product = (15 * x) & MASK
            answer = sum(~(product | word) for word in (x, a, b, old))
            memory[0] = product
    elif name in ("and-pressure", "multiply-pressure"):
        x, y = args
        left = (x + sum(memory)) & MASK
        value = left & y if name == "and-pressure" else (left * y) & MASK
        if name == "multiply-pressure":
            loops = [0 if x == MASK else 32]
        if x == MASK:
            answer = left
        elif value == 0:
            answer = 0
        else:
            for word in memory:
                value = ~(value | word) & MASK
            answer = value
    elif name in ("masked-update", "masked-update-fused"):
        for i in range(4):
            old, new, mask = memory[i], memory[4 + i], memory[8 + i]
            memory[i] = (old & ~mask) | (new & mask)
        answer = sum(memory[:4])
    elif name in ("dot", "dot-sparse"):
        pairs = list(zip(memory[:4], memory[4:]))
        answer = sum(x * y for x, y in pairs)
        loops = [32 if name == "dot" or (x and y) else 0 for x, y in pairs]
    elif name == "rolling-hash":
        streams = args.copy()
        for i, word in enumerate(memory):
            streams[i % 2] = (15 * streams[i % 2] + word) & MASK
        answer = sum(streams)
    else:
        raise ValueError(f"unknown workload {name}")
    return answer & MASK, memory, loops
