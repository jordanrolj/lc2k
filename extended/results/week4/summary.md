# LC2K Week 4 benchmark report

Validated 160 measured rows and 163,192 simulator executions. The result file contains 0 failed or unsupported rows. Instruction counts include wrapper and HALT; static kernel counts exclude data words.

## Application comparisons

| Workload | Baseline mean instructions | Variant mean instructions | Change (%) | Wins | Ties | Regressions |
|---|---|---|---|---|---|---|
| mask-4 | 53 | 42 | 20.75 | 1007 | 0 | 0 |
| mask-8 | 97 | 72 | 25.77 | 1007 | 0 | 0 |
| dot-2 | 638.54 | 590.79 | 7.48 | 1007 | 0 | 0 |
| dot-4 | 1,266.05 | 1,202.30 | 5.04 | 1007 | 0 | 0 |
| filter-3tap-2out | 2,138.39 | 1,854.10 | 13.29 | 1007 | 0 | 0 |

Positive change means fewer executed instructions in the variant. Each pair uses identical input and oracle hashes.

The largest application reduction is mask-8 at +25.77%.
No application variant regressed in this comparison.

![Application instruction comparisons](figures/applications.png)

## Sparse dot product sensitivity

| Known zero products | Dense mean | Skip mean | Change (%) | Wins | Ties | Regressions |
|---|---|---|---|---|---|---|
| sparse-z0 | 2,522.64 | 2,538.64 | -0.63 | 0 | 0 | 1007 |
| sparse-z2 | 2,522.41 | 1,922.48 | 23.78 | 1007 | 0 | 0 |
| sparse-z4 | 2,521.27 | 1,306.13 | 48.20 | 1007 | 0 | 0 |
| sparse-z6 | 2,522.25 | 690.70 | 72.62 | 1007 | 0 | 0 |
| sparse-z8 | 2,523.15 | 75 | 97.03 | 1007 | 0 | 0 |

At zero known zeros, the skip path adds work. Gains increase as more products can be skipped. Total load/store traffic is shown separately from allocator spills in the normalized tables.

![Sparse dot product](figures/sparsity.png)

## Instruction count and register demand policies

| Kernel | Count mean | Regs mean | Count static kernel | Regs static kernel | Mean stores saved | Mean reloads saved | Mean total loads saved |
|---|---|---|---|---|---|---|---|
| mask-4 | 53 | 53 | 46 | 46 | 0 | 0 | 0 |
| mask-8 | 97 | 97 | 90 | 90 | 0 | 0 | 0 |
| dot-2 | 638.54 | 638.54 | 46 | 46 | 0 | 0 | 0 |
| dot-4 | 1,266.05 | 1,266.05 | 88 | 88 | 0 | 0 | 0 |
| sparse-z0 | 2,522.64 | 2,522.64 | 172 | 172 | 0 | 0 | 0 |
| sparse-z0 | 2,538.64 | 2,538.64 | 204 | 204 | 0 | 0 | 0 |
| sparse-z2 | 2,522.41 | 2,522.41 | 172 | 172 | 0 | 0 | 0 |
| sparse-z2 | 1,922.48 | 1,922.48 | 204 | 204 | 0 | 0 | 0 |
| sparse-z4 | 2,521.27 | 2,521.27 | 172 | 172 | 0 | 0 | 0 |
| sparse-z4 | 1,306.13 | 1,306.13 | 204 | 204 | 0 | 0 | 0 |
| sparse-z6 | 2,522.25 | 2,522.25 | 172 | 172 | 0 | 0 | 0 |
| sparse-z6 | 690.70 | 690.70 | 204 | 204 | 0 | 0 | 0 |
| sparse-z8 | 2,523.15 | 2,523.15 | 172 | 172 | 0 | 0 | 0 |
| sparse-z8 | 75 | 75 | 204 | 204 | 0 | 0 | 0 |
| filter-3tap-2out | 2,138.39 | 2,138.39 | 132 | 132 | 0.00 | 0.00 | 0.00 |
| hash31-single | 49 | 53 | 42 | 46 | 0 | 0 | 0 |
| hash31-interleaved | 88 | 96 | 81 | 89 | 0 | 0 | 0 |
| pressure-15 | 29.90 | 27.91 | 26 | 24 | 0.99 | 0.99 | 0.99 |
| pressure-63 | 38.85 | 41.85 | 35 | 39 | -0.01 | -0.01 | -0.01 |
| mul-variable | 318.65 | 318.65 | 20 | 20 | 0 | 0 | 0 |
| mul-variable-reuse | 321.40 | 321.40 | 22 | 22 | 0 | 0 | 0 |
| mul-variable-live | 326.90 | 326.90 | 28 | 28 | 0 | 0 | 0 |
| mul-variable-extra-live | 434.90 | 434.90 | 74 | 74 | 0 | 0 | 0 |

![Application policy and spill comparison](figures/policy-pressure.png)

## Full-width runtime multiplication

| Kernel | One-bit kernel code | Two-bit kernel code | One-bit mean instructions | Two-bit mean instructions | Mean spill stores saved | Mean reloads saved |
|---|---|---|---|---|---|---|
| dot-2 | 46 | 64 | 638.54 | 590.79 | -1 | -16 |
| dot-4 | 88 | 126 | 1,266.05 | 1,202.30 | -3 | -48 |
| filter-3tap-2out | 132 | 190 | 2,138.39 | 1,854.10 | 30.80 | -0.20 |

![Runtime multiplication in dot products](figures/runtime-multiplication.png)

| Kernel | One-bit mean branches | Two-bit mean branches | One-bit mean header visits | Two-bit mean header visits |
|---|---|---|---|---|
| dot-2 | 161.85 | 114.10 | 64 | 32 |
| dot-4 | 323.68 | 227.93 | 128 | 64 |
| filter-3tap-2out | 485.40 | 349.63 | 192 | 96 |

| Production context | Mean executed instructions | Mean loop header visits | Mean spill stores | Mean spill reloads |
|---|---|---|---|---|
| mul-variable | 318.65 | 32 | 0 | 0 |
| mul-variable-reuse | 321.40 | 32 | 1 | 1 |
| mul-variable-live | 326.90 | 32 | 3 | 3 |
| mul-variable-extra-live | 434.90 | 32 | 9 | 44 |

The two-bit loop is an experimental inline IR variant. The one-bit version uses the production, proof-bound 32-round template. Exact loop visits and correctness for each input are in the execution evidence.

## Search and proof scope

The frozen pool contains 137 verified candidates. The frontier table contains 77 nondominated cost points across every input-preservation mask. The archived search log contains 49 bounded runs. Search costs and compilation times are separate.

![Verified recipe frontiers](figures/frontier-highlights.png)

Every operation and preservation mask appears in the [frontier pages](figures/frontiers-all-masks.pdf).

![Search effort and coverage](figures/search-effort.png)

## Candidate sweep

54 fixed-context candidate comparisons hold every other recipe fixed. The detailed candidate IDs and paired outcome counts are in pairs.csv.

| Context | Alternatives | Baseline mean | Best mean | Worst mean | Best ID prefix | Better | Tied | Worse |
|---|---|---|---|---|---|---|---|---|
| sweep-15-high | 12 | 46.98 | 45.98 | 46.98 | d37be339219b | 1 | 11 | 0 |
| sweep-15-low | 12 | 15 | 15 | 16 | 02f0678b61f1 | 0 | 11 | 1 |
| sweep-15-medium | 12 | 34.98 | 33.98 | 34.98 | d37be339219b | 1 | 11 | 0 |
| sweep-31-high | 4 | 48.98 | 47.98 | 48.98 | 6ba78b2e328f | 2 | 2 | 0 |
| sweep-31-low | 4 | 17 | 17 | 18 | 6b6c94f234dc | 0 | 2 | 2 |
| sweep-31-medium | 4 | 36.98 | 35.98 | 36.98 | 6ba78b2e328f | 2 | 2 | 0 |
| sweep-63-high | 2 | 49.98 | 48.98 | 49.98 | ba5b3b88abc9 | 1 | 1 | 0 |
| sweep-63-low | 2 | 18 | 18 | 19 | 1c3fab412f80 | 0 | 1 | 1 |
| sweep-63-medium | 2 | 37.98 | 36.98 | 37.98 | ba5b3b88abc9 | 1 | 1 | 0 |

![Fixed-context candidate sweep](figures/candidate-sweep.png)

## Limitations and reproducibility

Real-looking kernels here are controlled direct LLVM IR with fixed-size, constant-index word arrays. The project does not provide a cycle model or general C multiplication. Values in the charts are simulated instruction and memory counts.

The complete normalized data are in [rows.csv](rows.csv), [pairs.csv](pairs.csv), [frontiers.csv](frontiers.csv), and [search.csv](search.csv). Figures are under [figures](figures/). The input manifest is [benchmark-lock.json](benchmark-lock.json).

Compilation was measured as serial warm filesystem, one warm-up process then five fresh llc processes. Across 160 rows, median per-row compile time was 11.80 ms. The range was 8.40–288.80 ms. Offline search and LLVM build time are excluded.

## Validation checks

7 of 7 deliberate bad cases rejected as expected; 3 of 3 paired-consistency checks passed. See [negative checks](checks.json) and [pair checks](pair-checks.json).
