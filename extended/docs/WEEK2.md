# Week 2 · Making multiplication work on LC2K

LC2K has no AND, OR or multiply instruction. This compiler supports all three in direct LLVM IR. It searches for sequences when the computation is small and uses a supplied loop for a product with two runtime operands. LLVM’s register allocator and the LC2K assembler and simulator handle both paths.

## What the compiler discovers

1. **Find the operations.** `lc2k-prepare --discover` reads actual LLVM instructions before generic optimization. It records each operation’s type, operands, flags and location. The inventory distinguishes native instructions, operations that need synthesis and excluded operations such as division.
2. **Search for arithmetic sequences.** For each observed uncovered operation, the offline generator tries programs that read the inputs, architectural zero and previous results. It tries ADD and NOR for bitwise operations and ADD chains for multiplication by constants. Multiplication of two variables requests a generated AND for its bit test.
3. **Prove candidates.** Concrete inputs quickly discard wrong answers. For each survivor, Z3 checks whether *any* 32-bit input gives a different answer from the source operation. Only an UNSAT result qualifies. The saved pool includes the exact queries, search limits and candidate IDs. Export replays the proofs.
4. **Use the rules in LLVM.** With `-lc2k-synth`, the target preserves the admitted operations until SelectionDAG can emit their generated instructions. LLVM allocates registers and handles spills. The final selection trace identifies the actual sequence used. Normal compilation reads the verified export and requires no solver.

The bounded run examined 341,845 programs and retained 83 verified candidates. It found implementations for AND, OR, and multiplication by 0, 1, 2, 3, 5, 7, 9, 10 and 15 in the included workload. The selected AND uses three NORs and OR uses two. The selected five-ADD chain for `15*x` computes `2x`, `3x`, `5x`, `10x`, then `15x`. For input 7 it returns 105. The search limits are three instructions for Boolean operations and six additions for constant multiplication, with per-operation caps on time, candidates examined and candidates retained. An instruction count describes the selected sequence. The search records where it stopped. [Search configuration](../configs/search.json)

## How two runtime values multiply

The loop starts with `sum = 0`, `addend = x` and `mask = 1`. Each round tests `y & mask` with the verified AND. When the bit is set, the loop adds `addend` to the sum. It then doubles both `addend` and `mask` using ordinary LC2K ADD. All arithmetic wraps at 32 bits.

For `6 × 7`, the first three bits of 7 are set, so the loop adds 6, 12 and 24. The remaining bits contribute zero. The result is 42. When the top bit is set, the 32nd round contributes before the mask wraps to zero.

After processing `i` bits, the addend is `x × 2ⁱ` and the sum is `x × (y mod 2ⁱ)`, both modulo 2³². These statements hold at entry. If the next bit is one, its contribution to the product is exactly the current addend. Doubling prepares the addend for the next bit. The mask successively takes each of the 32 one-bit values and then zero, so the final sum includes every bit of `y`. The compiler implements this loop structure explicitly. The AND sequence inside it comes from the search. In the saved assembly, LLVM computes the complement of `y` once before entering the loop. Each round then executes the other two NORs for its current mask.

## Run it

From the repository root, using the pinned LLVM build:

```sh
bash scripts/build.sh
build/llvm/bin/llc -march=lc2k -lc2k-synth -verify-machineinstrs \
  tests/synthesis/fixtures/mul-variable.ll -o build/multiply.as
python3 scripts/run.py build/multiply.as --args 6 7
python3 scripts/run.py build/multiply.as --args 4294967295 4294967295
```

The expected unsigned results are 42 and 1. For pre-allocation machine IR, add `-stop-after=finalize-isel` and use a `.mir` output file. The simulator tests count visits to the compiled loop header and check return to the wrapper for boundary and seeded random inputs. A separate test runs every pair of unsigned bytes (65,536 products) through the compiled 32-bit kernel. Other tests keep both operands and six global values live across multiplication, invoke a second multiply with the first product, and bypass or repeat the product inside a source loop.

## Reproduce the checks

Use Python 3.10+ and the **Z3 5.1.0** executable. Set `LC2K_Z3` if the executable is outside `PATH`. After the first pinned LLVM build:

```sh
bash scripts/reproduce.sh --no-fetch
```

To repeat only proof replay, inventory and synthesis tests:

```sh
python3 -m synth.cli verify --recipes recipes/generated
python3 scripts/discover.py -o build/discovery.json
LC2K_SYNTH_TEST_RANDOM_CASES=1000 python3 -m unittest discover -s tests/synthesis -v
```

To repeat the bounded search in a separate directory:

```sh
python3 scripts/discover.py --regenerate-requests -o build/discovery-search.json
python3 -m synth.cli search --requests build/discovery-search.json --recipes build/replayed-recipes
python3 -m synth.cli prove-template --recipes build/replayed-recipes
python3 -m synth.cli verify --recipes build/replayed-recipes
```

## Read the implementation and evidence

| File | What to look for |
|---|---|
| [discover.py](../scripts/discover.py) and [workloads.json](../configs/workloads.json) | Which IR fixtures were inspected and which operations triggered search |
| [semantics.py](../synth/semantics.py) and [enumerate.py](../synth/enumerate.py) | The meaning of an operation and the sequences the search can try |
| [verify.py](../synth/verify.py) and [cli.py](../synth/cli.py) | How a solver result is accepted, replayed and exported |
| [LC2KRecipes.cpp](../backend/LC2K/LC2KRecipes.cpp) and [LC2KISelLowering.cpp](../backend/LC2K/LC2KISelLowering.cpp) | Where observed operations enter the target and generated steps become machine instructions |
| [mul_template.py](../synth/mul_template.py) | Wraparound semantics, bit-by-bit proof obligations and the exact termination check |
| [LC2KMul32.cpp](../backend/LC2K/LC2KMul32.cpp) | The loop blocks, PHI nodes and verified bit test for a runtime product |
| [Generated manifest](../backend/generated/manifest.json) | Selected candidate IDs and their proof inputs |
| [Worked example](../results/week2/mul-example.json) | The executed `6 × 7` example, with the loop, fixed overhead and wrapper counts shown separately |
| [Integration tests](../tests/synthesis/test_integration.py) | Independent simulator results, selection traces and loop-round checks |
| [Week 2 results](../results/week2/evidence.json) | Scope, executed checks, counts and a worked multiplication example |
