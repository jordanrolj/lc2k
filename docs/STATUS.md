# Verification record

## Verified synthesis

The measured compiler is revision [`64cdb0a`](https://github.com/jordanrolj/lc2k/tree/64cdb0a)
with LLVM 20.1.8. The frozen pool contains 20 Z3-verified recipes for AND, OR,
and multiplication by 15. A 32-round loop handles multiplication of two
runtime words.

On December 9, 2026, the local rerun passed all 20 full regression groups,
all 13 synthesis and timing tests, and all 20 proof replays. The 3,312 full
benchmark rows matched the archive byte for byte after decompression. Both
selection policies chose the same recipes at the tested length limits.
The zero-skipping dot product was a separate application experiment.

- [Build and test evidence](../results/synthesis/verification.json)
- [Benchmark results and archived rows](../results/synthesis/REPORT.md)
- [Implementation and reproduction guide](SYNTHESIS.md)
- [Final project report](../deliverables/report/lc2k-final-report.pdf)

## Baseline backend

On November 22, 2026, revision `7ff7e4c` built from a fresh directory on
Apple Silicon with the macOS 26.5 SDK. Doctor found all five pinned tools.
The backend suite passed 14 groups. Smoke and full each passed 20. The
pressure fixture emitted 45 spill stores and 45 reloads. The
[README](../README.md#build-the-compiler) documents SDK selection.

Five baseline fixtures matched the EECS 370 simulator's assembled words,
final registers, and memory after removing the local frame annotation
from the assembly.

- [Foundation build and test evidence](../results/week1/foundation-20261122.json)
- [ABI, spill, and negative-case evidence](../results/week1/evidence.json)
- [Course simulator cross-check](../results/week1/course-cross-check-20261123.json)
