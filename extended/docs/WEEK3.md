# Week 3 · Choosing verified LC2K recipes

Both policies use one pool of 137 verified ADD/NOR sequences for AND, OR and 27 constant multipliers. The pool combines the original Week 2 recipes with 54 representatives from the longer search. It covers every nondominated instruction-count and register-demand pair recorded for each preservation mask. The additional archive keeps up to two distinct programs at each cost point and one at lengths of ten or more. The search stopped at the recorded bounds and budgets. [Shared pool](../recipes/generated/pool.json) · [Archive](../recipes/week3-alternatives.json) · [Search evidence](../results/week3/long-sequences.json)

## Selection and measurement

`synth-count` ranks by instruction count, then peak local register demand, then candidate ID. `synth-regs` ranks by demand, then instruction count, then ID. Its allowance `Δ` limits the length to the shortest verified recipe for that operation plus `Δ`. Both policies conservatively preserve every recipe input and expand their chosen sequence before register allocation.

The benchmark freezes the input IR, arguments, mutable global values, LLVM settings, five allocatable registers, leaf ABI and simulator step limit. Its 14 direct LLVM IR fixtures cover eight ordinary kernels, two pressure wrappers and four runtime multiplication contexts. The paired experiment uses instruction-first selection and register-first selection with allowances of zero, one and two. All four builds of each fixture use the same SelectionDAG and greedy allocation pipeline. [Experiment lock](../results/week3/benchmark-lock.json) · [Paired measurements](../results/week3/policy-comparison.json)

Every run checks the return word and relevant global memory against independent arithmetic. LLVM emits the chosen candidate ID, local costs and preservation mask. The runner saves scheduled MIR just before greedy allocation, allocated MIR after stack-map liveness and final assembly. The scheduled MIR records peak live virtual GPRs and identifies the live-through values at the `15x` pair, the pressure kernels and the runtime multiply loops.

## What the two policies did

The examples below use the first frozen input for each fixture. Executed instructions include the call wrapper and its HALT. Static kernel counts include executable instructions after allocation and exclude data words. Each spill pair lists executed allocator stores and reloads.

| Workload | Local instructions / live registers, count → regs (`Δ=1`) | Executed instructions, count → regs | Spill stores / reloads, count → regs |
|---|---:|---:|---:|
| `15x`, input dies | 5 / 3 → 6 / 2 | 15 → 16 | 0 / 0 → 0 / 0 |
| `15x`, input stays live | 5 / 3 → 6 / 2 | 16 → 17 | 0 / 0 → 0 / 0 |
| `15x`, four live-through values | 5 / 3 → 6 / 2 | 30 → 28 | 1 / 1 → 0 / 0 |
| `63x`, five live-through values | 8 / 3 → 9 / 2 | 39 → 42 | 3 / 3 → 3 / 3 |

For the `15x` pressure fixture, scheduled MIR shows `%x`, two other arguments and a loaded global live across the product. The peak falls from six virtual GPRs to five. The `synth-count` frame has slot 0 at byte offset −4. The final `sw` and `lw` both address that slot at word offset −1 from `r5`, and the simulator executes them at PCs 19 and 26. The global load at PC 14 has a separate provenance category. Inserting a `noop` shifts the three PCs by one and preserves their classification. Marking the global load as a reload makes the check fail. Across all inputs for this fixture, register-first removes 299 stores and 299 reloads.

The `63x` fixture shows a different outcome. Register-first lowers the scheduled peak from seven virtual GPRs to six. The extra global value keeps both peaks above the five-register budget. The first input still executes three spill stores and reloads in each mode. Across all inputs, register-first executes seven additional stores and seven additional reloads in that fixture. [Detailed results](../results/week3/policy-comparison.json)

### Two runtime operands

All policies use `mul32-mask-double-v1` and its proof-bound AND candidate. The simulator observes 32 visits to the emitted loop header for every input. These counts describe complete kernel execution, including the wrapper, for the first frozen input in each context.

| Context | Static kernel instructions | Executed instructions | Executed spill stores / reloads |
|---|---:|---:|---:|
| Plain `6 × 7` | 20 | 281 | 0 / 0 |
| One operand used twice | 22 | 280 | 1 / 1 |
| Both operands and a third argument live afterward | 28 | 289 | 3 / 3 |
| Three arguments and six globals live across the loop | 74 | 397 | 9 / 44 |

## Reproduce

Use the pinned LLVM build and Z3 5.1.0 from the repository root.

```sh
bash scripts/reproduce.sh --no-fetch
```

With the tools already built, run the matrix or either policy directly.

```sh
python3 scripts/bench.py
python3 scripts/bench.py --mode synth-count
python3 scripts/bench.py --mode synth-regs --extra-instructions 1
```

The runner prints its output directory under `build/logs/`. Open `comparison.json` for the summary. Each policy and workload directory contains `input.ll`, `scheduled.mir`, `allocated.mir`, `kernel.as`, the compiler command records, `memory-sites.json` and `execution.jsonl`. The latter has per-input results, instruction counts and executed PCs. Proof replay uses the saved pool and queries, so the full check can run without repeating the large search.
