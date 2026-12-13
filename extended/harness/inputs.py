"""Deterministic full-width input vectors shared by synthesis checks and benchmarks."""
import random

EDGES = (0, 1, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000, 0xAAAAAAAA, 0x55555555)


def input_vectors(arity, random_cases, *, seed=583):
    rng = random.Random(seed + arity)
    if arity == 1:
        edges = [(x,) for x in EDGES]
    elif arity == 2:
        edges = [(x, y) for x in EDGES for y in EDGES]
    elif arity == 3:
        edges = [(x, y, x ^ y) for x in EDGES for y in EDGES]
    else:
        raise ValueError("kernel must have one to three runtime inputs")
    return edges + [tuple(rng.getrandbits(32) for _ in range(arity))
                    for _ in range(random_cases)]


def variable_input_vectors(arity, random_cases, *, seed=583):
    vectors = input_vectors(arity, random_cases, seed=seed)
    suffix = () if arity == 2 else (0x13579BDF,)
    for bit in range(32):
        vectors.extend(((0xDEADBEEF, 1 << bit, *suffix), (1 << bit, 0x9E3779B9, *suffix)))
    return vectors + [(0x80000001, 0x80000001, *suffix)]
