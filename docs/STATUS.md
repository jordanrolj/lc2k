# Status

The Week 2–4 synthesis work is implemented and reproduced locally on the pinned
toolchain. The frozen pool has 20 Z3-verified recipes for AND, OR, and multiplication
by 15. A separate 32-round lowering handles multiplication of two runtime words.
The synthesis suite includes policy ranking, rejection tests, MIR spill mapping,
and paired simulator runs. Both policies chose the same IDs and had the same
measured counts in the frozen study. The benchmark-only sparse dot product
preserved results and changed measured instruction and memory traffic.
The review workflow includes proof replay, synthesis tests, and a benchmark
smoke run alongside the Week 1 tests. GitHub main includes the verified compiler
at `64cdb0a`. On December 9, all 20 full regression groups and 13 synthesis and
timing tests passed locally, all 20 proofs replayed in Z3, and the full benchmark
reproduced all 3,312 archived rows byte for byte after decompression.
[Final project report](../deliverables/report/lc2k-final-report.pdf) ·
[Final presentation](../deliverables/lc2k%20final%20presentation.pdf)
[Implementation and reproduction guide](SYNTHESIS.md) ·
[Benchmark results](../results/synthesis/REPORT.md)

## Week 1 foundation

Week 1 is implemented and tested. W1-01–08 are ready for review. G1 team
approval and teammate reproduction remain pending.

On November 22, the pinned LLVM 20.1.8 toolchain built from a fresh build
directory at `7ff7e4c` on Apple Silicon using the macOS 26.5 SDK. The default
27.2 SDK produced a libc++ error in LLVM's `RDFGraph.cpp`. The README records
the working SDK selection. Full doctor passed all five tools, the backend suite
passed 14 groups, and smoke and full each passed 20 groups. The separate ABI
audit reproduced add, loop, memory, and 45 spill stores and 45 reloads in the
pressure case. See the [foundation build and test evidence](../results/week1/foundation-20261122.json).
Five Week 1 fixtures also matched the EECS 370 simulator's assembled words,
final registers and memory after removing the local frame comment from the
assembly. [Course simulator cross-check](../results/week1/course-cross-check-20261123.json)

Earlier recorded Week 1 passes (exit 0):

- Pinned LLVM 20.1.8 build with assertions and registered LC2K; doctor all five tools.
  `build/logs/build-20261111T045216.688418Z/commands.jsonl`.
- Smoke 20 groups: `build/logs/test-20261111T045236.887059Z/manifest.json`.
- Full 20 groups: `build/logs/test-20261111T045243.890030Z/manifest.json`.
  19 ISA + 7 wrapper + 25 frontend tests; 1049 vectors per IR/C kernel;
  1071 pressure cases, 35 loop cases, constants and deliberate negatives.
- Real 45 spill stores / 45 reloads; 14 colored slots, byte/word offsets audited.
  `build/logs/independent-w1-review/`; tracked summary `results/week1/evidence.json`.

Current acceptance runs passed with the SDK configuration above. Earlier fixes
for signed constants, llc input-layout normalization, and pinned C metadata and
attributes are recorded in `results/week1/evidence.json`. Teammate reproduction,
hosted CI verification, and team contract review are pending.

Supported: leaf i32 ADD/NOR/NOT/constants, allocation/spills, IR EQ/NE/PHIs/loops,
constant-index i32 globals; validated C identity/add/NOT/NOR/globals. See
SUPPORT.md for exact exclusions. Machine-specific host details are omitted from
the public repository.

Documentation follow-up: [FILE_GUIDE.md](FILE_GUIDE.md) explains every maintained
file, generated outputs, and an addition example. Documentation checks are
recorded in `build/logs/file-guide-check.json`; compiler suites were not rerun
for this documentation-only change.

For G1 review, have another team member reproduce add, loop, memory, and pressure
and review CONTRACT.md with the group.
