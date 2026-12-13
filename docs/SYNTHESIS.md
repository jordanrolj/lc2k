# LC2K synthesis and benchmark handoff

The synthesis pipeline extends the Week 1 backend at the original leaf ABI.
Explicit `-lc2k-synthesis=count-first` or `-lc2k-synthesis=register-first` enables
unflagged `and i32`, `or i32`, `mul i32` by the verified constant 15, and
`mul i32` of two runtime words. Week 1 is the default. The discovery tool
reports eligible constants outside the frozen pool and the compiler diagnoses
a missing verified rule at the original instruction site. [Benchmark results](../results/synthesis/REPORT.md)

```mermaid
flowchart LR
    IR["LLVM IR operations"] --> Select["Choose a verified recipe"]
    Proof["Offline Z3 proofs"] --> Select
    Select --> MIR["ADD/NOR machine IR"]
    MIR --> Alloc["LLVM register allocator"]
    Alloc --> Run["LC2K assembly and simulator"]
```

## Implementation map

- **Operation discovery and code generation.** `LC2KRecipes.h` and
  `LC2KRecipes.cpp` classify operations and emit discovery records.
  `LC2KSynthesis.cpp` implements selection policies, multiplies two runtime
  words, and expands recipes into virtual-register instructions.
  `LC2KRecipePool.inc` is the generated pool compiled into LLVM.
  [Backend](../backend/LC2K)
- **LLVM and Clang entry points.** `LC2KTargetMachine.cpp`, `LC2K.h`, and
  `LC2KISelLowering.cpp` wire the passes and the internal recipe operands.
  `LC2KValidate.cpp`, `LC2KValidate.h`, and `lc2k-prepare.cpp` gate synthesis
  and expose discovery. Both CMake lists build the new sources.
  `compile_c.py` exposes the opt-in Clang route.
  [Target pipeline](../backend/LC2K/LC2KTargetMachine.cpp) ·
  [Preparation tool](../backend/tools/lc2k-prepare.cpp) · [C driver](../scripts/compile_c.py)
- **Execution and spill measurements.** `LC2KAsmPrinter.cpp` links frame
  slots to emitted instruction addresses. `harness/backend.py` and
  `harness/simulator.py` support wrapper execution and optional trace capture.
  `harness/__main__.py` keeps the public simulator JSON stable.
  `synthesis/measure.py` checks the spill map and measures scheduled liveness.
  [Assembly printer](../backend/LC2K/LC2KAsmPrinter.cpp) ·
  [Simulator](../harness/simulator.py) · [MIR measurements](../synthesis/measure.py)
- **Search, benchmark, and figures.** `synthesis.py` drives discovery,
  search, and proof replay using `synthesis/recipes.py`. The benchmark runner
  uses independent references and seeded inputs in `synthesis/workloads.py`.
  `synthesis_cycles.py` replays the optional timing model in `synthesis/timing.py`.
  `report_synthesis.py` generates figures from saved runs.
  [Search CLI](../scripts/synthesis.py) · [Benchmark CLI](../scripts/benchmark_synthesis.py) ·
  [Timing CLI](../scripts/synthesis_cycles.py) · [Report CLI](../scripts/report_synthesis.py)
- **Tests and configuration.** `tests/synthesis/` holds IR and C fixtures,
  integration tests, and timing tests. `tests/isa/test_tools.py` checks the
  simulator CLI contract. `scripts/test.py` supports a separate pinned tools
  directory for Week 1 runs. The JSON configs define search and benchmark
  settings. The GitHub workflow runs Week 1 full, proof replay, the synthesis
  tests, and benchmark smoke.
  [Fixtures](../tests/synthesis) · [Search config](../configs/synthesis.json) ·
  [Benchmark config](../configs/synthesis-benchmark.json) · [CI workflow](../.github/workflows/tests.yml)
- **Evidence and documentation.** `results/synthesis/` contains the frozen
  pool and inputs, report figures, simulator rows, and demo artifacts.
  `README.md`, `STATUS.md`, `SUPPORT.md`, and `FILE_GUIDE.md` link the
  repository entry points and explain the boundaries.
  [Evidence](../results/synthesis) · [Status](STATUS.md)

## Reproduce

From the repository root, use Python 3.10+, the Week 1 build prerequisites, and
a Z3 executable on `PATH`. The frozen queries were generated using Z3 5.4.1.
Replay checks every original query for UNSAT and can use another compatible
version. Matplotlib is needed for the report figures.

```sh
# Use the SDK override in README.md on the affected macOS SDK.
bash scripts/build.sh
python3 scripts/doctor.py
python3 scripts/test.py --suite smoke
python3 scripts/test.py --suite full
python3 scripts/synthesis.py replay
python3 -m unittest discover -s tests/synthesis -v

python3 scripts/benchmark_synthesis.py smoke --out build/synthesis-smoke
python3 scripts/benchmark_synthesis.py full --out build/synthesis-full
python3 scripts/synthesis_cycles.py build/synthesis-full --out build/synthesis-full/cycles.json

python3 -m venv build/synthesis-report-venv
build/synthesis-report-venv/bin/python -m pip install matplotlib
MPLCONFIGDIR=build/synthesis-mpl build/synthesis-report-venv/bin/python scripts/report_synthesis.py \
  --smoke build/synthesis-smoke --full build/synthesis-full \
  --cycles build/synthesis-full/cycles.json --out build/synthesis-report
```

To use a separate build, pass `--build-dir build/synthesis-clean` to
`scripts/build.sh`. Set `LC2K_BIN_DIR=build/synthesis-clean/bin` for the test
commands and pass `--tools build/synthesis-clean/bin` to the benchmark and
discovery commands. A fresh toolchain build on the development host used
LLVM 20.1.8, release with assertions, the macOS 26.5 SDK, six jobs, and the
already SHA-checked source archive. See [build and test evidence](../results/synthesis/verification.json).

The [frozen manifest](../results/synthesis/manifest.json) specifies the source
hashes, proof pool, LLVM revision, `-O2`, greedy allocation, instruction cap,
seed, and actual argument and memory words. Smoke uses eight edge cases and
four seeded random cases per configuration. Full uses the same eight edges
and 64 random cases. Some random dot-product pairs deliberately contain a zero
factor so the same cases cover dense and sparse paths. The run manifest records
the hash of the actual `llc` executable. The three experiments are rerunnable
from the same pinned inputs.

```sh
python3 scripts/synthesis.py discover tests/synthesis/and.ll tests/synthesis/missing.ll
python3 scripts/synthesis.py --pool build/proposed-proofs.json search \
  --archive build/repeated-search.json --all tests/synthesis/and.ll \
  tests/synthesis/or.ll tests/synthesis/mul15.ll tests/synthesis/multiply.ll

# Automatically searches for the observed mul:17 rule missing from the pool.
python3 scripts/synthesis.py --pool build/missing-proposal.json search \
  --archive build/missing-search.json tests/synthesis/missing.ll
```

Search runs use the same requests at every bound. Search stops are independent
per operation and include the depth, number of completed instruction sequences
considered, number of solver queries and their outcomes, and wall-clock time.
These are single search runs with unspecified OS cache state. The LLVM build
time is recorded separately. The search archive preserves the original
command and observations. [Bounded search runs](../results/synthesis/search.json)

To publish a revised pool, search using `--all` and include sources for
every request being retained. Point `--pool` at the resulting proposal and
run `replay --export` to regenerate the compiler include. Save the replayed
proposal as `results/synthesis/proofs.json`. Review the proof bundle and
generated include together, rebuild LLVM, and freeze a new
manifest with `python3 scripts/benchmark_synthesis.py freeze` before measuring
the revised pool. Compiler runs use the pool compiled into `llc`.

## From IR to a verified choice

1. `lc2k-prepare --discover` walks LLVM instructions before optimization and
   emits opcode, type, flags, constants, classification, block and instruction
   ordinals, and missing search requests. It classifies each operation form.
   The full validator separately enforces the leaf ABI, metadata, and memory
   contract. Validation and synthesis in `llc` use the shared classifier.
2. The offline search enumerates commutative ADD/NOR instruction DAGs over
   inputs, r0, and previous results. Constant multiplication uses ADD-only
   chains and evaluates each chain's coefficient modulo 2³². The search
   filters disconnected instructions and runs edge and seeded input checks
   before Z3. Each proof asserts the existence of a 32-bit counterexample to
   an independent LLVM-operation model in SMT-LIB. UNSAT certifies the recipe.
   SAT, unknown, and timeouts yield no proof. The evidence records the exact
   query, solver version, candidate ID, and hashes of the semantics and
   configuration. Replay reconstructs and checks the evidence before export.
3. Backward liveness starts with the result and an input live-out mask. Every
   recipe records the peak for each mask, excluding r0. The bounded search
   records the non-dominated candidates for each mask and preserves equal-cost
   alternatives. The compiled pool also retains a few dominated OR recipes to
   exercise the length cutoff. Count-first sorts by length, demand, then ID.
   Register-first filters to length ≤ shortest length + Δ and sorts by
   demand, length, then ID. Both log the conservative assumption that all
   original inputs remain live out. A forced ID names one original site and
   must satisfy the same bound.
4. The early LC2K IR pass selects recipes and replaces them with internal
   operand-carrying markers. SelectionDAG selects each marker, and an LC2K
   MachineFunction pass immediately expands it to ADD/NOR virtual registers
   before scheduling and allocation. User-supplied inline assembly is still
   rejected by validation. The scheduled MIR contains only normal LC2K
   instructions. The initial selection trace is tied to the original
   site and the independently replayed proof ID, even if machine optimizations
   subsequently tidy copies or schedule operations differently.
5. The runner solves liveness on the scheduled, PHI-eliminated MIR control
   flow graph and reports the peak number of virtual registers. The pressure
   fixture verifies eight values live through its `apply` block. Allocated MIR
   identifies spill slots, and frame-finalized MIR gives the byte offset for
   each slot. The assembly printer logs its actual final instruction address
   relative to kernel entry, physical registers, opcode kind, slot, and word
   offset. The runner checks that mapping against the assembled instruction
   bytes and counts the simulator's visits. A base-r0 global load fails the
   spill validator even when a forged trace calls it a reload.
6. The benchmark checks the complete r1 word, every initialized global word,
   the reserved-register ABI, the return through the wrapper HALT, and
   per-site loop visits. Count-first and register-first at Δ=0 must select
   the same IDs and emit byte-identical assembly. Failure rows retain a
   status and diagnostic. Paired performance summaries use passing pairs.

## Runtime multiply invariant

At loop round `i` for `0 ≤ i < 32`, `mask = 2ⁱ`, `addend = x·2ⁱ mod 2³²`,
and `sum = x·(y mod 2ⁱ) mod 2³²`. Initialization gives `mask = 1`,
`addend = x`, and `sum = 0`, so all three hold at round zero.

A verified AND tests `y & mask`. That word is zero when bit `i` is clear
and `2ⁱ` when bit `i` is set. Adding the addend only in the second case
advances the prefix product, because
`y mod 2ⁱ⁺¹ = (y mod 2ⁱ) + (bitᵢ · 2ⁱ)`. Doubling addend and mask
advances the other two invariants via modular ADD. The doubled mask is
nonzero through round 30 and becomes zero after round 31. At the exit,
the accumulated prefix covers all 32 bits. This argument establishes
termination and modular correctness independently of how the AND recipe was
proved. The unit suite checks the invariant at every intermediate round
for the Cartesian product of edge words. The simulator counts actual loop
head visits for both the plain and higher-pressure kernels and checks both
paths through the sparse dot product.

## Demo

### Live run

The original instruction is `and i32 %x, %y` at site `b0i0` in
[and.ll](../tests/synthesis/and.ll). Its proof asks whether the three NORs
differ from `bvand` for any pair of 32-bit words. The selected ID begins
`059c5bbdd72c` and has a local cost of three instructions and four live
values under the all-inputs-live assumption. The scheduled MIR has two
live virtual registers at peak because the original operands die in the
plain fixture. The same verified candidates tie under both policies, while
the pressure fixture spills with exactly the same local recipe costs.

```sh
python3 scripts/synthesis.py discover tests/synthesis/and.ll
python3 scripts/synthesis.py replay
build/llvm/bin/llc -march=lc2k -O2 -verify-machineinstrs \
  -lc2k-synthesis=count-first -lc2k-synthesis-trace \
  -stop-before=greedy tests/synthesis/and.ll -o build/and-scheduled.mir
build/llvm/bin/llc -march=lc2k -O2 -verify-machineinstrs \
  -lc2k-synthesis=count-first -lc2k-synthesis-trace \
  tests/synthesis/and.ll -o build/and.as
python3 scripts/run.py build/and.as --args 0x80000000 0xffffffff
```

The trace prints `b0i0` and the selected ID. The three NORs use virtual
registers in `build/and-scheduled.mir` and physical registers in
`build/and.as`. The simulator prints
`"status": "halted"`, `"result_u32": 2147483648`, and
`"dynamic_instructions": 13`. The simulator count includes the wrapper
and HALT. To run the same example with only Python, use its archived
standalone assembly, which already includes the wrapper and arguments.

```sh
python3 -m harness exec results/synthesis/demo/standalone.as
```

[Discovery](../results/synthesis/demo/discovery.json) ·
[Proof pool](../results/synthesis/proofs.json) ·
[Selection trace](../results/synthesis/demo/selection.txt) ·
[Scheduled MIR](../results/synthesis/demo/scheduled.mir) ·
[Standalone assembly](../results/synthesis/demo/standalone.as) ·
[Simulator result](../results/synthesis/demo/result.json)

The higher-pressure example includes [allocated MIR](../results/synthesis/demo/pressure.allocated.mir),
[frame-finalized MIR](../results/synthesis/demo/pressure.finalized.mir),
and the [verified spill address map](../results/synthesis/demo/pressure.mapping.json).

The [final report](../deliverables/report/lc2k-final-report.pdf) and
[presentation PDF](../deliverables/lc2k%20final%20presentation.pdf) describe
the measured outcomes. The [benchmark report](../results/synthesis/REPORT.md)
links the figures and archived rows.

**Fused masked update.** The benchmark uses a Z3-verified four-NOR
expression per word. With identical inputs and the same selection policy,
the four-word update executed 45 instructions, down from 63, and produced
the same return value and memory on all 72 inputs.
[Proof](../results/synthesis/integration/masked-update-proof.json) ·
[Benchmark results](../results/synthesis/integration/summary.json)

## Timing model and restricted C examples

The timing model is an in-order five-stage pipeline with one base issue per
executed instruction and four fill/drain cycles, EX forwarding, a one-cycle
bubble for an immediately dependent load consumer, and a two-cycle flush for
a taken BEQ or any JALR. The model uses separate instruction fetch and data
memory. Data memory blocks issue for each additional cycle of load or store
latency. These penalties are additive, with memory waits and control flushes
charged independently. The tests check isolated and dependent loads at
one- and three-cycle latencies, a taken branch, a register jump, and a
controlled tradeoff that replaces one spill/reload pair with three ADDs.
That replacement costs one cycle at latency one and saves three at latency
three. These figures estimate cycles for this model. The benchmark summary
retains measured ISA instruction counts and memory traffic.

The optional freestanding C route accepts the two `uint32_t` application
fixtures via `python3 scripts/compile_c.py --synthesis count-first`. Their
four-iteration loops use fixed global arrays and full Clang unrolling. The
adapter accepts the resulting aligned, in-bounds constant byte displacements
through the existing address validator and accepts the synthesized
operations through explicit opt-in validation. The pinned frontend tests
check all 72 frozen cases for each kernel, including the masked writes and
untouched words. Dynamic indexing and general C loop lowering remain outside
the documented C subset.
