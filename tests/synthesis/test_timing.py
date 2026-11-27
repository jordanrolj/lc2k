"""Hand-computed timing cases for the instruction-trace model."""

import unittest

from harness import assemble, run
from synthesis.timing import estimate
from harness.backend import execute


class TimingTests(unittest.TestCase):
    def estimate(self, source, latency=1):
        result = run(assemble(source).words, trace_execution=True)
        self.assertTrue(result.halted)
        return estimate(result.execution, latency)

    def test_independent_and_dependent_load(self):
        independent = " lw 0 1 data\n add 2 0 3\n halt\ndata .fill 5\n"
        self.assertEqual(self.estimate(independent)["cycles"], 7)
        dependent = independent.replace("add 2", "add 1")
        self.assertEqual(self.estimate(dependent)["cycles"], 8)
        self.assertEqual(self.estimate(dependent, 3)["cycles"], 10)

    def test_taken_branch_and_register_jump(self):
        branch = " beq 0 0 end\n noop\nend halt\n"
        self.assertEqual(self.estimate(branch)["cycles"], 8)
        jump = " lw 0 2 dst\n jalr 2 3\n noop\nend halt\ndst .fill end\n"
        self.assertEqual(self.estimate(jump)["cycles"], 10)

    def test_extra_adds_versus_a_spill_pair(self):
        baseline = """kentry noop
        sw 5 1 -1
        lw 5 1 -1
        noop
        jalr 7 4
"""
        alternative = """kentry noop
        add 1 0 1
        add 1 0 1
        add 1 0 1
        noop
        jalr 7 4
"""
        first, second = [execute(src, [0x80000000], trace_execution=True)[0]
                         for src in (baseline, alternative)]
        self.assertEqual(first.registers[1], second.registers[1])
        self.assertEqual(second.steps - first.steps, 1)
        self.assertEqual((second.loads + second.stores) - (first.loads + first.stores), -2)
        for latency, difference in [(1, 1), (3, -3)]:
            self.assertEqual(estimate(second.execution, latency)["cycles"] -
                             estimate(first.execution, latency)["cycles"], difference)
