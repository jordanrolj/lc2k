# LLVM LC2K backend

This project compiles a small subset of LLVM IR for LC2K, an eight-register teaching architecture. LC2K has ADD and NOR but no multiply instruction. The backend uses LLVM 20.1.8 for instruction selection and register allocation, then runs the resulting assembly in the project's assembler and simulator.

Week 2 adds an offline tool that discovers operations in LLVM IR, searches for short LC2K instruction sequences and checks their arithmetic with Z3. With `-lc2k-synth`, LLVM can use these sequences for AND, OR and selected constant multipliers. Multiplication of two runtime values uses a 32-round loop with a verified AND to test each multiplier bit. The result is the low 32 bits of the product.

Week 3 compares two ways to choose from the same verified sequences. One favors fewer instructions and the other may spend an extra instruction to keep fewer values live. The benchmark uses LLVM machine IR and simulator traces to show when that choice changes actual spills and executed instruction counts.

Week 4 measures those choices in rolling hashes and compares verified expression and loop variants in masked updates, dot products, and a small filter. The results show executed instructions, loads, stores, and allocator spills on paired inputs.

## Build and try it

Install Python 3.10+, CMake 3.20+, Ninja, Git, curl, tar and a C++17-capable Clang toolchain. The first build downloads the pinned LLVM source and builds the compiler. Normal compilation uses the included generated rules. Replaying the proofs also requires the Z3 5.1.0 executable.

```sh
bash scripts/build.sh
build/llvm/bin/llc -march=lc2k -lc2k-synth -verify-machineinstrs \
  tests/synthesis/fixtures/mul-variable.ll -o build/multiply.as
python3 scripts/run.py build/multiply.as --args 6 7
```

The runner loads the two arguments, executes the compiled kernel and reports `result_u32`. For this example the expected value is **42**.

## Test and explore

```sh
python3 scripts/test.py --suite smoke
python3 -m synth.cli verify --recipes recipes/generated
python3 -m unittest discover -s tests/synthesis -v
```

For the full local check, follow the [Week 4 reproduction instructions](docs/WEEK4.md). The command builds the pinned tools, replays the proofs, runs the original regression suites, and regenerates the benchmark tables, figures, and compiler trace.

- [Week 4 results](results/week4/summary.md) shows the measured kernel comparisons and links to the CSVs.

- [Week 2 walkthrough](docs/WEEK2.md) explains what the search found, how the multiply loop works and how to repeat the experiment.
- [Week 3 comparison](docs/WEEK3.md) shows how to run both policies and trace a spill from LLVM to the simulator.
- [Supported inputs](docs/SUPPORT.md) lists the direct IR and restricted C features. [Machine and ABI contract](docs/CONTRACT.md) describes registers, memory and the calling convention.
- [File guide](docs/FILE_GUIDE.md) maps the backend, assembler, simulator and tests. [Source references](docs/SOURCES.md) records the upstream revisions.
- [Week 2 results](results/week2/evidence.json) records the checks and example output.
