# Project status

## Week 4 · Complete

The frozen benchmark passed 19,192 smoke simulations and 163,192 full simulations across 160 rows. The report contains 133 paired comparisons, including 54 recipe comparisons across nine fixed sweep contexts. It also contains the bounded-search data, every preservation-mask frontier, and the rolling-hash trace from discovery to executed PCs. [Benchmark report](../results/week4/summary.md) · [Verification record](../results/week4/verification.json) · [Compiler trace](../results/week4/demo.md)

The eight-word masked update fell from 97 to 72 executed instructions after fusion. At 50% zero coefficients, skipping products cut the eight-term dot product's mean from 2,521.27 to 1,306.13 instructions. The two-bit multiply variant reduced the runtime filter's mean from 2,138.39 to 1,854.10. The interleaved rolling hash went from 88 to 96 instructions under register-first selection with no spill traffic in either mode. [Paired measurements](../results/week4/pairs.csv)

An isolated rebuild of the pinned LLVM tools passed 20 backend and C groups, 63 synthesis tests, and seven deliberate rejection checks. The run replayed all 137 archived straight-line proofs and all 35 production multiply checks. It also verified the fused update and the 16 two-bit multiply transitions. The deterministic benchmark rows and rendered PNG figures matched the first run. Local build and reproduction logs are in `build/week4-clean/`. Hosted CI and hardware cycle measurements remain unrun.

## Week 3 · Complete

Both selection policies compile and execute against the same verified pool. The frozen experiment passed 17,472 executions across eight ordinary kernels, two pressure wrappers and four runtime multiply contexts. With zero extra instructions, register-first selected the same IDs and emitted identical assembly as count-first. All 5,936 runtime multiply executions visited the emitted loop header 32 times. [Week 3 walkthrough](WEEK3.md) · [Frozen inputs and tool settings](../results/week3/benchmark-lock.json) · [Paired results](../results/week3/policy-comparison.json)

In the `15x` pressure fixture, register-first chose six ADDs with demand two over five ADDs with demand three. For the first frozen input, it removed one allocator store and reload and reduced complete-program execution from 30 to 28 instructions. The same policy increased instruction counts in the plain and heavier `63x` fixtures. The spill attribution check matched frame slot 0 to the final store and reload, distinguished a global load and followed all three PCs after a one-word insertion. [Spill and liveness evidence](../results/week3/policy-comparison.json)

`bash scripts/reproduce.sh --no-fetch --jobs 4` exited successfully. It passed all 20 backend and C regression groups, replayed 137 straight-line recipes and 35 structured proof checks, and passed 63 synthesis tests. An isolated source snapshot reproduced the paired result byte for byte using the pinned local tools. The altered-lock and mislabeled-load checks rejected their inputs as expected. Local logs are `build/week3-acceptance/reproduce.log` and `build/week3-acceptance/frozen-snapshot.log`.

Hosted CI and a fresh LLVM build on a second host remain unrun for this revision.

### Bounded straight-line search

The bounded search examined 16.51 billion operand extensions and evaluated 334,745,885 live programs. Z3 verified and replayed 9,477 distinct straight-line sequences across 27 operations. The search retained different instruction counts, dependency depths, opcode mixes and peak live values under every input-preservation mask. The broad ADD, Boolean ADD/NOR and one-input ADD/NOT searches completed through lengths 9, 6 and 8 respectively. A focused search completed through 10 ADDs for multipliers 127, 171 and 255, and through 12 instructions for the one-accumulator ADD/NOT grammar. Four additional lengths reached the extension budget. Two proof queries remained inconclusive at the longest timeout and were excluded.

One nine-instruction `63x` sequence doubles an accumulator six times, complements it with NOR, adds `x`, then complements it again. The result is `~(~(64x) + x) = 63x` modulo 2³². The shorter eight-ADD sequence needs three live registers when `x` is preserved. The longer sequence needs two.

The two fixed-recipe sweeps used the same LLVM pipeline with separate tables for the short and low-demand recipes. In the pressure kernel, the product feeds operations with `x`, two other arguments and an old global value. The `63x` comparison used 33 versus 31 executed instructions, including the wrapper. The longer recipe removed one allocator spill store and one reload. In the plain kernel, it used 19 instructions compared with 18. All 42,882 simulator runs passed. The frozen policy benchmark above uses a separate `63x` fixture with five live-through values. [Search bounds, exact recipes, proof queries and measurements](../results/week3/long-sequences.json)

### Expression and multiply-loop prototypes

The bounded expression search verified recipes for subtraction, bit clear, XOR and a three-input masked update. The generated masked-update sequence uses four NORs. LLVM emitted eight NORs when it lowered the same expression one operation at a time. [Recipes and verification records](../results/week3/pattern-exploration/discovery.json)

The multiply comparison tested the existing AND bit test, a branch predicate with one NOR, and a loop with two rounds per iteration. For the plain `6 × 7` fixture, the simulator executed 281, 283 and 247 instructions including the wrapper, respectively. The one-NOR predicate reloaded an extra live value on each round. The two-round layout used 28 static kernel instructions compared with 20 in the baseline. All 12,996 simulator runs passed across the prototypes. [Measurements, including the pressure fixture](../results/week3/pattern-exploration/simulation.json)

From the repository root, run `python3 scripts/compare_patterns.py --output build/pattern-reproduction` with the pinned LLVM tools and Z3 5.1.0. It searches, checks the exact queries with Z3 and compiles paired test IR at `-O2` with the machine verifier.

## Week 2 · Complete

The opt-in LC2K backend compiles unflagged 32-bit AND, OR, nine constant multipliers and multiplication of two runtime operands. All seven Week 2 tasks passed their local acceptance checks. [Walkthrough](WEEK2.md) · [Execution evidence](../results/week2/evidence.json)

| Check | Result |
|---|---|
| LLVM discovery | 22 operation keys and 102 occurrences. The verified export covers all 12 eligible keys and all 18 eligible occurrences. The inventory also records 82 native occurrences, one excluded division and one return in that rejected kernel. |
| Bounded search and verification | Examined 341,845 candidates. Replayed 83 verified straight-line sequences and 35 checks for the loop template. |
| LLVM integration | Selection traces identify all 11 exported straight-line rules and all four runtime multiply sites in the workload. The example MIR shows virtual registers before allocation. |
| Simulator execution | 24,890 integration executions, including 4,456 runtime products across four contexts. Every structured invocation in those four fixtures visited the header 32 times. A separate check passed all 65,536 unsigned-byte pairs. |
| Regression and reproduction | Both original backend suites passed 20 groups. The synthesis suite passed 56 tests. A separate local checkout reproduced the candidate set and byte-identical structured proof and passed the suite using the same pinned LLVM binaries. |

The deliberate failures cover incorrect arithmetic, early loop exit, missing or altered proof files, stale configuration, inconclusive solver answers and unsupported input IR. All final local checks passed. Hosted CI on this revision and a clean LLVM rebuild on a second host were not run.

The [worked example](../results/week2/mul-example.json) records the assembly, the selected AND, 32 visits to the loop header and the full unsigned result of 42 for `6 × 7`.

## Week 1 · Complete

The native backend, leaf ABI, assembler, simulator and restricted C adapter passed their baseline tests on LLVM 20.1.8. The regression suite exercises arithmetic, branches, loops, memory, actual spills and reloads, and rejected IR and C inputs. [Support matrix](SUPPORT.md) · [Week 1 evidence](../results/week1/evidence.json)
