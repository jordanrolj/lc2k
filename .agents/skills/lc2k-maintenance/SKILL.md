---
name: lc2k-maintenance
description: Maintains the LC2K LLVM backend, verified recipe pool, and benchmark evidence. Use for LC2K backend changes, proof replay, register-allocation measurement, or benchmark reproduction.
disable-model-invocation: true
---

# LC2K Maintenance

- Use the [README](../../../README.md) for toolchain setup and smoke checks.
  Keep the pinned LLVM version, default leaf ABI, and input validation behavior
  when changing synthesis. Edit the project overlay under `backend/LC2K/`.
  The copy linked into `_deps/llvm-project/` and the generated TableGen files
  in `build/` come from the build.
- For a recipe change, follow the [synthesis guide](../../../docs/SYNTHESIS.md).
  Replay the exact Z3 queries before exporting the pool. Keep the proof bundle,
  generated `LC2KRecipePool.inc`, and benchmark manifest in sync. Rebuild LLVM
  so the checked recipe pool is reflected in `llc`.
- For selection or allocator changes, run the full regressions, synthesis
  tests, and paired benchmark smoke. Keep the toolchain, inputs, allocator,
  and candidate pool fixed across policy comparisons. Use original-site
  recipe IDs and the spill map to investigate differences. Keep static
  and dynamic counts distinct. Label optional cycle estimates with their
  pipeline model.
- When changing the candidate pool, settings, or workloads, freeze a new
  manifest. Record results in a separate output directory and retain the
  earlier results for comparison.
