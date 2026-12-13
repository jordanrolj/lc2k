# LLVM LC2K Backend

This project adds LC2K as an experimental target in LLVM 20.1.8. It
compiles a restricted 32-bit LLVM IR and C subset to LC2K assembly and
executes the result in a Python simulator. The opt-in synthesis mode uses
verified recipes for AND, OR, and multiplication by 15. A 32-round loop
handles multiplication of two runtime words. See the [supported inputs](docs/SUPPORT.md)
and [calling convention](docs/CONTRACT.md).

## Set up

```sh
git clone --branch main https://github.com/jordanrolj/lc2k.git
cd lc2k
```

For the compiler build, install Python 3.10 or newer, CMake 3.20 or newer,
Ninja, Git, curl, tar, Bash, and Clang with C++17 support and system
development headers. The build script downloads and verifies the pinned
LLVM and Clang source, so the first build needs internet access and several
GiB of disk space. The compiler, simulator, and core tests use the Python
standard library.

On Ubuntu 24.04, the build dependencies are available through apt.

```sh
sudo apt update
sudo apt install python3 cmake ninja-build git curl tar clang build-essential
```

On macOS, use the Xcode Command Line Tools for Clang and the SDK. If you
use Homebrew, install the remaining build tools with
`brew install python cmake ninja`.

Recipe search, proof replay, and the synthesis tests require **Z3** on
`PATH`. Install it with `sudo apt install z3` on Ubuntu or `brew install z3`
on macOS. The compiler ships with the verified
pool, so compiling with synthesis enabled uses only the built LLVM tools.
Matplotlib is needed to regenerate the benchmark figures.

## Build the compiler

Run these commands from the repository root.

```sh
python3 scripts/doctor.py --setup-only
bash scripts/build.sh
python3 scripts/doctor.py
```

The build places `llc`, `opt`, `clang`, `llvm-config`, and `lc2k-prepare`
in `build/llvm/bin/`. It uses two build jobs by default. Pass `--jobs N` to
change that count, or use `--no-fetch` when the verified source is already
in `_deps/`. Build and test logs go to `build/logs/`.

**macOS SDK selection.** LLVM 20.1.8 hit a libc++ compilation error in
`RDFGraph.cpp` with the macOS 27.2 SDK. The project was verified with the
macOS 26.5 SDK. If you have that SDK installed, select it before configuring
the build. After a failed build with another SDK, move `build/llvm` aside
first so CMake can configure a fresh directory.

```sh
lc2k_sdk=$(xcrun --sdk macosx26.5 --show-sdk-path) &&
  SDKROOT="$lc2k_sdk" bash scripts/build.sh
```

## Compile and run

Compile the sample LLVM IR kernel, then run the emitted assembly with two
arguments. The simulator prints JSON with `status` equal to `halted` and
`result_u32` equal to `12`.

```sh
build/llvm/bin/llc -march=lc2k -verify-machineinstrs \
  tests/backend/add.ll -o build/add.as
python3 scripts/run.py build/add.as --args 5 7
```

The restricted C frontend uses the pinned Clang and validates its IR before
passing it to the LC2K backend. This example returns `0` after 32-bit wraparound.

```sh
python3 scripts/compile_c.py tests/frontend/add.c -o build/c-add.as
python3 scripts/run.py build/c-add.as --args 4294967295 1
```

To try **verified synthesis**, compile the AND fixture with count-first
selection and print the chosen recipe ID.

```sh
build/llvm/bin/llc -march=lc2k -O2 -verify-machineinstrs \
  -lc2k-synthesis=count-first -lc2k-synthesis-trace \
  tests/synthesis/and.ll -o build/and.as
python3 scripts/run.py build/and.as --args 0x80000000 0xffffffff
```

The compiler emits three `nor` instructions for the AND. The simulator
returns `2147483648` (`0x80000000`) in `r1` and halts after 13 instructions
including the entry wrapper. The archived assembly also runs with Python alone.

```sh
python3 -m harness exec results/synthesis/demo/standalone.as
```

## Test the project

```sh
python3 scripts/test.py --suite isa        # Python only
python3 scripts/test.py --suite full      # After building LLVM
python3 scripts/synthesis.py replay       # With Z3 on PATH
python3 -m unittest discover -s tests/synthesis -v
python3 scripts/benchmark_synthesis.py smoke --out build/synthesis-smoke
```

Use the [synthesis guide](docs/SYNTHESIS.md) to reproduce the full experiments.
The [benchmark report](results/synthesis/REPORT.md) includes the archived results.
See the [file guide](docs/FILE_GUIDE.md) for the source map and the
[verification record](docs/STATUS.md) for tested configurations.

## Extended instruction selection study

The [extended study](extended/README.md) includes a larger verified recipe
pool, proofs for the runtime multiply loop, and the compiler and simulator
used for the extended benchmarks. Its pressure fixture shows how the longer
`15×` recipe removed a spill store and reload. Its application benchmarks
cover a fused masked update, an alternative multiply loop, a filter, and
rolling hashes.

Run the extended study from `extended/` with its own build directory and
pinned solver. Follow the [Week 4 reproduction guide](extended/docs/WEEK4.md)
to replay its proofs and regenerate the tables and figures. The setup above
runs the compiler used in the final report, including its C benchmarks and
cycle estimates. Each study uses the compiler and input manifest recorded in
its results.

- [Extended Week 2 synthesis](extended/docs/WEEK2.md)
- [Extended Week 3 policy comparison](extended/docs/WEEK3.md)
- [Extended Week 4 results](extended/results/week4/summary.md)
- [Extended compiler trace](extended/results/week4/demo.md)

After building the extended compiler, run the root timing model on its frozen
`15×` pressure example from the repository root.

```sh
python3 scripts/extended_pressure_cycles.py
```

The example reproduces 30 versus 28 executed instructions and one versus zero
spill store/reload pairs. The model estimates 40 versus 37 cycles at one-cycle
memory latency and 60 versus 53 at three-cycle memory latency. [Timing output](results/integration/pressure-cycles.json)

## Final project deliverables

- [Final project report](deliverables/report/lc2k-final-report.pdf) and
  [LaTeX source](deliverables/report/lc2k-final-report.tex)
- [Presentation PDF](deliverables/lc2k%20final%20presentation.pdf) and
  [PowerPoint with notes and embedded demo](deliverables/lc2k%20final%20presentation.pptx)
- [Standalone compiler demo](deliverables/lc2k%20compiler%20demo.mp4)

The report evaluates compiler commit [`64cdb0a`](https://github.com/jordanrolj/lc2k/tree/64cdb0a).
Rebuild the report with a TeX distribution that includes `acmart`, BibTeX,
and `latexmk`.

```sh
latexmk -cd -pdf -outdir=../../build/report deliverables/report/lc2k-final-report.tex
```
