"""Independent arithmetic checks; hand-derived recipes are test fixtures only."""
import itertools
import random
import unittest

from harness import assemble, run
from synth.semantics import (
    ISA_SPEC_HASH, MASK, SequenceError, evaluate_sequence, operation_arity,
    source_expression, source_spec_hash, source_value, validate_sequence,
)


class SemanticsTests(unittest.TestCase):
    def test_independent_bit_truth_tables(self):
        for a, b in itertools.product(range(16), repeat=2):
            expected_and = sum(((a >> n) % 2 == 1 and (b >> n) % 2 == 1) << n
                               for n in range(32))
            expected_or = sum(((a >> n) % 2 == 1 or (b >> n) % 2 == 1) << n
                              for n in range(32))
            self.assertEqual(source_value("and", [a, b]), expected_and)
            self.assertEqual(source_value("or", [a, b]), expected_or)

    def test_source_overflow_and_constant_catalog(self):
        self.assertEqual(source_value("not", [0]), 0xFFFFFFFF)
        self.assertEqual(source_value("not", [-1]), 0)
        self.assertEqual(source_value("mul:2", [0x80000001]), 2)
        self.assertEqual(source_value("mul:15", [0xFFFFFFFF]), 0xFFFFFFF1)
        self.assertEqual(source_value("mul:0", [123]), 0)
        self.assertEqual(operation_arity("mul"), 2)
        self.assertEqual(source_value("mul", [0xFFFFFFFF, 0xFFFFFFFF]), 1)
        self.assertEqual(source_value("mul", [0x80000001, 3]), 0x80000003)
        self.assertEqual(source_expression("mul"), "(bvmul x0 x1)")
        for key in ("mul:-1", "mul:01", "mul:4294967296", "shl:32", "udiv"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                operation_arity(key)

    def test_target_arithmetic_matches_independent_simulator(self):
        rng = random.Random(583)
        values = [0, 1, 0x7FFFFFFF, 0x80000000, MASK, 0x55555555, 0xAAAAAAAA]
        pairs = list(itertools.product(values, repeat=2))
        pairs.extend((rng.getrandbits(32), rng.getrandbits(32)) for _ in range(100))
        for op in ("ADD", "NOR"):
            program = assemble(f"        {op.lower()} 1 2 3\n        halt\n")
            for a, b in pairs:
                machine = run(program.words, initial_registers={1: a, 2: b})
                self.assertEqual(machine.status, "halted")
                self.assertEqual(evaluate_sequence([(op, 1, 2)], [a, b], 3),
                                 machine.registers[3])
        # Deliberately wrong NOR (NAND) must disagree with the independent ISA.
        self.assertNotEqual((~(1 & 0)) & MASK,
                            run(assemble(" nor 1 2 3\n halt\n").words,
                                initial_registers={1: 1}).registers[3])

    def test_zero_length_shared_values_and_explicit_output(self):
        self.assertEqual(evaluate_sequence([], [55], 1), 55)
        self.assertEqual(evaluate_sequence([], [55], 0), 0)
        chain = [("ADD", 1, 1), ("ADD", 1, 2), ("ADD", 3, 3),
                 ("ADD", 4, 4), ("ADD", 5, 3)]
        self.assertEqual(evaluate_sequence(chain, [7], 6), 105)
        self.assertEqual(evaluate_sequence(chain, [7], 1), 7)

    def test_malformed_sequences_fail_before_execution(self):
        cases = [([("MUL", 1, 1)], 1, 2, 32),
                 ([("ADD", 1, 2)], 1, 2, 32),
                 ([("NOR", -1, 1)], 1, 2, 32),
                 ([("ADD", True, 1)], 1, 2, 32),
                 ([("ADD", 1, 1, 2)], 1, 2, 32),
                 ([{"op": "ADD", "lhs": 1, "rhs": 1, "dest": 1}], 1, 2, 32),
                 ([], 1, 2, 32), ([], 1, True, 32), ([], True, 0, 32),
                 ([], 1, 1, 8)]
        for sequence, arity, output, width in cases:
            with self.subTest(sequence=sequence, arity=arity, output=output, width=width):
                with self.assertRaises(SequenceError):
                    validate_sequence(sequence, arity, output, word_bits=width)

    def test_input_contract_and_semantic_hashes(self):
        for inputs in ([True], [1 << 32], [-(1 << 31) - 1], [], [1, 2]):
            with self.assertRaises(ValueError):
                source_value("not", inputs)
        self.assertEqual(len(ISA_SPEC_HASH), 64)
        self.assertNotEqual(source_spec_hash("and"), source_spec_hash("or"))
        self.assertNotEqual(source_spec_hash("mul:2"), source_spec_hash("mul:3"))
        self.assertEqual(source_expression("and"), "(bvand x0 x1)")
        self.assertEqual(source_expression("mul:15"), "(bvmul x0 (_ bv15 32))")


if __name__ == "__main__":
    unittest.main()
