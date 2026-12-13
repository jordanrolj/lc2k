# Week 4 · LC2K benchmark study

This study measures how source expressions, multiply loop structure, and recipe selection affect complete LC2K kernels. Each comparison uses the same 32-bit inputs and checks the return value and every global word against an independent reference. The [results](../results/week4/summary.md) give counts for each kernel and input class. The [compiler trace](../results/week4/demo.md) follows a rolling hash from discovery through simulation.

## Kernels

| Kernel | Shape | Comparisons |
|---|---|---|
| Masked state update | Four and eight words | Separate AND/OR lowering and a verified fused expression. A set mask bit takes the corresponding new bit. |
| Dense dot product | Two and four pairs of runtime words | The production multiply loop and a verified two-bit loop expressed in LLVM IR. |
| Sparse dot product | Eight pairs with zero, two, four, six, or eight zero coefficients | Unconditional multiplication and a branch around zero products, at each exact density. |
| Runtime-coefficient filter | Two adjacent outputs, three taps each | Both multiply loop structures in a kernel that reuses samples and coefficients. |
| Rolling hash | One four-word stream and two interleaved four-word streams | Count and register policies on the verified `31x` alternatives. |
| Pressure and multiply controls | `15x`, `63x`, and four runtime multiply contexts | Preserve the original calibration and measure the cost of keeping arguments and globals live. |

The inputs use fixed global word indices in direct LLVM IR. The two-bit and fused variants are controlled IR comparisons. The production backend uses its existing recipe pool and 32-round runtime multiply. The experiment counts actual loop entry PCs. Each executed production product visits its header 32 times, and each executed two-bit product visits its paired header 16 times.

## Measurement

- The [experiment lock](../results/week4/benchmark-lock.json) records source, input, oracle, and toolchain hashes, compiler flags, seeds, ABI, and the simulator limit. Smoke uses 100 seeded random inputs per workload or density, and full uses 1,000. Both add directed edge inputs. The workloads decide the valid zero counts before compilation.
- The policy comparison uses `synth-count` and register demand with allowances of zero, one, and two extra instructions. Allocation, emission, and simulation are identical across those builds. The zero allowance is checked against the count policy's selected IDs and emitted assembly.
- The fixed candidate sweep forces all 21 retained `15x`, `31x`, and `63x` candidates within two instructions of the shortest verified recipe. Each is run at three levels of pressure. Diagnostics verify a single forced site. The scheduled MIR identifies zero, five, or seven source values live across the product, respectively. LLVM can merge repeated definitions in a selected recipe, so the recorded scheduled length can be smaller than the local recipe length.
- Static counts include instructions and exclude data words. Dynamic complete-program counts include the wrapper and its `halt`. Kernel-only dynamic counts use the mapped kernel region. Spill loads and stores are attributed to allocator frame slots and validated against final PCs. Total memory traffic counts allocator, wrapper, literal, and global accesses. The simulator reports instructions and memory accesses.
- Compilation timings use five serial invocations of `llc` per variant after a warm-up, with warm filesystem caches. The reported times exclude offline proof search, simulation, and LLVM's build. The [search archive](../results/week4/search-coverage.json) records enumeration effort and verified coverage across 49 saved bounds, including the budget stops and unresolved solver queries.

## Reproduce the checks and figures

Use the pinned compiler and Z3 dependencies in the project README. Install Matplotlib in a local virtual environment for the figure generator.

```sh
python3 -m venv build/week4-plots-venv
build/week4-plots-venv/bin/python -m pip install -r configs/week4-plot-requirements.txt
LC2K_PLOT_PYTHON=build/week4-plots-venv/bin/python bash scripts/reproduce.sh
```

The command builds the compiler, replays the frozen recipes, runs the original regression suites and the deliberate rejection checks, executes the full matrix, and regenerates the report and demo in the printed directory. Pass `--no-fetch` when the pinned source is already available. The individual commands below use existing compiler binaries.

```sh
python3 scripts/bench_week4.py --suite smoke --output build/my-week4-smoke
python3 scripts/bench_week4.py --candidate-sweep --output build/my-week4-sweep
build/week4-plots-venv/bin/python scripts/plot.py --results build/my-week4-smoke --output build/my-week4-report
```

The original Week 3 experiment was frozen at commit `822e477`. Its lock records the compiler source from that revision.

The Week 4 report uses the compilation timings from an isolated rebuild of LLVM 20.1.8. Comparison with the first run matched all deterministic benchmark rows and PNG figures. The proof replay forwards the archived SMT-LIB and time limits. It sets Z3's SAT seed to five for one long `255x` query, which reached its archived time limit under the default search order during a concurrent build. [Clean reproduction record](../results/week4/verification.json)
