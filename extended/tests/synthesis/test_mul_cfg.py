"""CFG splitting must preserve successor PHIs and each multiply's loop state."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from harness import run
from harness.backend import LAYOUT, ROOT, TOOLS, TRIPLE, execute


class MultiplyControlFlowTests(unittest.TestCase):
    def compile_kernel(self, body):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "kernel.ll"
            path.write_text(TRIPLE + LAYOUT + body)
            llc = Path(os.environ.get("LC2K_BIN_DIR", TOOLS)) / "llc"
            compiled = subprocess.run([llc, "-march=lc2k", "-lc2k-synth", "-verify-machineinstrs",
                                       path, "-o", "-"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        headers = [json.loads(line.split("LC2K_MUL_LOOP ", 1)[1])["label"]
                   for line in compiled.stdout.splitlines() if "LC2K_MUL_LOOP " in line]
        return compiled.stdout, headers

    def check_run(self, assembly, headers, args, expected, visits_per_header):
        counts = {}
        run, program = execute(assembly, args, pc_counts=counts)
        self.assertEqual(run.registers[1], expected & 0xffffffff)
        for label in headers:
            self.assertEqual(counts.get(program.symbols[label], 0), visits_per_header)

    def test_two_dependent_products_in_one_block(self):
        assembly, headers = self.compile_kernel("""
define i32 @kernel(i32 %x, i32 %y) {
  %xy = mul i32 %x, %y
  %xyx = mul i32 %xy, %x
  ret i32 %xyx
}
""")
        self.assertEqual(len(set(headers)), 2)
        for x, y in [(7, 9), (0xffffffff, 0x80000000), (0, 0x12345678)]:
            self.check_run(assembly, headers, (x, y), x * y * x, 32)

    def test_reenter_and_bypass_product_through_source_phi(self):
        assembly, headers = self.compile_kernel("""
define i32 @kernel(i32 %x, i32 %y, i32 %count) {
entry:
  br label %header
header:
  %acc = phi i32 [ %x, %entry ], [ %product, %body ]
  %i = phi i32 [ 0, %entry ], [ %next, %body ]
  %done = icmp eq i32 %i, %count
  br i1 %done, label %exit, label %body
body:
  %product = mul i32 %acc, %y
  %next = add i32 %i, 1
  br label %header
exit:
  ret i32 %acc
}
""")
        self.assertEqual(len(headers), 1)
        for x, y, count in [(3, 5, 0), (3, 5, 1), (3, 5, 4), (0xffffffff, 0x80000001, 7)]:
            self.check_run(assembly, headers, (x, y, count), x * y**count, 32 * count)

    def test_user_symbols_can_share_internal_marker_names(self):
        assembly, headers = self.compile_kernel("""
@__lc2k_generated_and = global i32 255, align 4
define i32 @kernel(i32 %x, i32 %y) {
lc2k.mul.header:
  %bits = load i32, ptr @__lc2k_generated_and, align 4
  %low = and i32 %x, %bits
  %result = mul i32 %low, %y
  ret i32 %result
}
""")
        self.assertEqual(len(headers), 1)
        self.check_run(assembly, headers, (0xffffff09, 7), 9 * 7, 32)

    def test_every_pair_of_unsigned_bytes(self):
        assembly, headers = self.compile_kernel("""
define i32 @kernel(i32 %x, i32 %y) {
  %result = mul i32 %x, %y
  ret i32 %result
}
""")
        self.assertEqual(len(headers), 1)
        _, program = execute(assembly)
        # Reuse the assembled image. Only the two wrapper input words vary.
        x_word, y_word = program.symbols["in1"], program.symbols["in2"]
        for x in range(256):
            for y in range(256):
                result = run(program.words, initial_memory={x_word: x, y_word: y}, max_steps=4096)
                self.assertEqual((result.status, result.pc, result.registers[1]),
                                 ("halted", 7, x * y), (x, y))
