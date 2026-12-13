"""Independent register-demand fixtures for LC2K's read-before-write ADD/NOR."""
import unittest

from synth.liveness import register_demand


class LivenessTests(unittest.TestCase):
    def check_masks(self, code, output, arity, expected):
        self.assertEqual([register_demand(code, output, arity, mask)
                          for mask in range(1 << arity)], expected)

    def test_fifteen_times_x(self):
        # The five-step version holds 3x across the doublings to 12x.
        short = [('ADD', 1, 1), ('ADD', 1, 2), ('ADD', 3, 3),
                 ('ADD', 4, 4), ('ADD', 3, 5)]
        # Every intermediate can reuse the accumulator after its final read.
        low_demand = [('ADD', 1, 1), ('ADD', 1, 2), ('ADD', 3, 3),
                      ('ADD', 1, 4), ('ADD', 5, 5), ('ADD', 1, 6)]
        self.check_masks(short, 6, 1, [2, 3])
        self.check_masks(low_demand, 7, 1, [2, 2])

    def test_two_input_de_morgan_and(self):
        code = [('NOR', 1, 1), ('NOR', 2, 2), ('NOR', 3, 4)]
        self.check_masks(code, 5, 2, [2, 3, 3, 4])

    def test_output_alias_and_zero_length(self):
        self.check_masks([], 0, 1, [0, 1])
        self.check_masks([], 1, 1, [1, 1])
        self.check_masks([], 0, 2, [0, 1, 1, 2])
        self.check_masks([], 1, 2, [1, 1, 2, 2])
        self.check_masks([], 2, 2, [1, 2, 1, 2])

    def test_computed_zero_occupies_a_register(self):
        # Two NORs compute zero into a fresh register alongside x.
        self.check_masks([('NOR', 0, 0), ('NOR', 2, 2)], 3, 1, [1, 2])


if __name__ == "__main__":
    unittest.main()
