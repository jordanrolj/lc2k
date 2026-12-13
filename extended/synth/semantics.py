"""Trusted, deliberately finite source and target arithmetic specifications.

All production semantics are 32-bit modular arithmetic. Source expressions use
native mathematical operations, independently of the ADD/NOR candidate grammar.
The simulator remains an independent implementation and imports nothing here.

SSA references are integers: 0 is architectural zero, 1..arity are inputs, and
instruction i defines arity+i+1. Consequently duplicate definitions cannot be
encoded. The output reference is explicit, including for length-zero programs.
No constants besides zero are free target operands.
"""
from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json
from pathlib import Path
import re

WORD_BITS = 32
MASK = (1 << WORD_BITS) - 1
SEMANTICS_VERSION = "lc2k-add-nor-source-v1"
Instruction = tuple[str, int, int]


class SequenceError(ValueError):
    """A candidate is outside the admitted width or SSA grammar."""


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# Include implementation bytes conservatively: changes to concrete semantics,
# validation, or symbolic templates invalidate previously saved certificates.
_IMPLEMENTATION_HASH = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
ISA_SPEC_HASH = _digest({
    "version": SEMANTICS_VERSION, "word_bits": WORD_BITS,
    "ADD": "(a+b) modulo 2^32", "NOR": "bitwise complement of (a OR b)",
    "free_constants": [0], "implementation_sha256": _IMPLEMENTATION_HASH,
})


def _operation(key: str) -> tuple[str, int, int | None]:
    if key in ("and", "or"):
        return key, 2, None
    if key == "not":
        return key, 1, None
    if key == "mul":
        # This source function is implemented by the declared loop template,
        # not searched by the short straight-line candidate enumerator.
        return "mul-variable", 2, None
    if isinstance(key, str) and re.fullmatch(r"mul:(0|[1-9][0-9]*)", key):
        constant = int(key[4:])
        if constant <= MASK:
            return "mul", 1, constant
    raise ValueError(f"unsupported or noncanonical source operation: {key!r}")


def operation_arity(key: str) -> int:
    return _operation(key)[1]


def source_expression(key: str) -> str:
    """Return the independent source-side SMT expression over x0[,x1]."""
    operation, _, constant = _operation(key)
    if operation == "and":
        return "(bvand x0 x1)"
    if operation == "or":
        return "(bvor x0 x1)"
    if operation == "not":
        return "(bvnot x0)"
    if operation == "mul-variable":
        return "(bvmul x0 x1)"
    return f"(bvmul x0 (_ bv{constant} 32))"


def source_spec_hash(key: str) -> str:
    return _digest({"version": SEMANTICS_VERSION, "key": key,
                    "arity": operation_arity(key), "word_bits": WORD_BITS,
                    "expression": source_expression(key),
                    "implementation_sha256": _IMPLEMENTATION_HASH})


def _inputs(values: Sequence[int], arity: int) -> tuple[int, ...]:
    if not isinstance(values, (list, tuple)) or len(values) != arity:
        raise ValueError(f"expected {arity} input bit patterns")
    result = []
    for value in values:
        if type(value) is not int or not -(1 << 31) <= value <= MASK:
            raise ValueError(f"input is not a signed or unsigned 32-bit word: {value!r}")
        result.append(value & MASK)
    return tuple(result)


def source_value(key: str, inputs: Sequence[int]) -> int:
    """Evaluate the trusted source expression, without executing a recipe."""
    operation, arity, constant = _operation(key)
    values = _inputs(inputs, arity)
    if operation == "and":
        return values[0] & values[1]
    if operation == "or":
        return values[0] | values[1]
    if operation == "not":
        return (~values[0]) & MASK
    if operation == "mul-variable":
        return (values[0] * values[1]) & MASK
    return (values[0] * constant) & MASK


def validate_sequence(instructions: Sequence[Instruction], arity: int, output: int,
                      *, word_bits: int = WORD_BITS) -> tuple[Instruction, ...]:
    """Validate and copy the implicit-destination SSA form; do not change order.

    Dead instructions are permitted here for faithful semantic replay. The cost
    and export layers must remove dead instructions before counting a candidate.
    """
    if type(word_bits) is not int or word_bits != WORD_BITS:
        raise SequenceError("only 32-bit production recipes are admitted")
    if type(arity) is not int or not 0 <= arity <= 3:
        raise SequenceError("arity must be an integer in [0,3]")
    if not isinstance(instructions, (list, tuple)):
        raise SequenceError("instructions must be an ordered list or tuple")
    checked = []
    for index, instruction in enumerate(instructions):
        destination = arity + index + 1
        if not isinstance(instruction, (list, tuple)) or len(instruction) != 3:
            raise SequenceError(f"instruction {index} must be [opcode,lhs,rhs]")
        opcode, lhs, rhs = instruction
        if opcode not in ("ADD", "NOR"):
            raise SequenceError(f"instruction {index}: unsupported opcode {opcode!r}")
        for operand in (lhs, rhs):
            if type(operand) is not int or not 0 <= operand < destination:
                raise SequenceError(f"instruction {index}: undefined/forward operand {operand!r}")
        checked.append((opcode, lhs, rhs))
    if type(output) is not int or not 0 <= output <= arity + len(checked):
        raise SequenceError(f"undefined output reference {output!r}")
    return tuple(checked)


def evaluate_sequence(instructions: Sequence[Instruction], inputs: Sequence[int],
                      output: int, *, word_bits: int = WORD_BITS) -> int:
    """Execute concrete target semantics, independently of source_value."""
    if not isinstance(inputs, (list, tuple)):
        raise SequenceError("inputs must be a list or tuple")
    checked = validate_sequence(instructions, len(inputs), output, word_bits=word_bits)
    values = [0, *_inputs(inputs, len(inputs))]
    for opcode, lhs, rhs in checked:
        if opcode == "ADD":
            values.append((values[lhs] + values[rhs]) & MASK)
        else:
            values.append((~(values[lhs] | values[rhs])) & MASK)
    return values[output]


def isa_expression(opcode: str, lhs: str, rhs: str) -> str:
    """Target-side symbolic semantics; names are generated by the verifier."""
    if opcode == "ADD":
        return f"(bvadd {lhs} {rhs})"
    if opcode == "NOR":
        return f"(bvnot (bvor {lhs} {rhs}))"
    raise SequenceError(f"unsupported target opcode: {opcode!r}")
