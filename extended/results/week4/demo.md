# A complete LC2K hash update trace

The `hash31-interleaved` kernel updates two interleaved word hashes with eight `31 × state + word` steps. Its source is controlled LLVM IR with one 32-bit input and ten mutable global words. The result below comes from one frozen input, followed by the aggregate execution counts for all 1007 inputs. [Source IR](demo/ir.ll) · [Discovery record](demo/discovery.json) · [Machine trace](demo/trace.json)

## Discovery and proof

`lc2k-prepare --discover` observed 8 `mul:31` occurrences in the source and regenerated the same operation request. The verified pool hash is `165913b92b6790800a8c375c72bbd5846fb0a527102d67f28db7268a783117fe`. Both selections preserve the multiply input, mask 1. Count-first selected `2eb42aa0e8c28a342a3cb0aec983fcee02b5d6267611198cb42021276aef9e39` with 7 target instructions and demand 3. Register-first with `Δ=1` selected `6ba78b2e328fd05241c10dd26aa90443e5c5459dabdfe30eb032b75f20eae12a` with 8 instructions and demand 2. Each choice has a saved UNSAT proof and exact query. [Count proof](../../recipes/generated/proofs/2eb42aa0e8c28a342a3cb0aec983fcee02b5d6267611198cb42021276aef9e39.json) · [Count query](../../recipes/generated/queries/2eb42aa0e8c28a342a3cb0aec983fcee02b5d6267611198cb42021276aef9e39.smt2) · [Register proof](../../recipes/generated/proofs/6ba78b2e328fd05241c10dd26aa90443e5c5459dabdfe30eb032b75f20eae12a.json) · [Register query](../../recipes/generated/queries/6ba78b2e328fd05241c10dd26aa90443e5c5459dabdfe30eb032b75f20eae12a.smt2) · [Candidate sequences](demo/candidates.json)

## LLVM and simulator

LLVM expanded the chosen recipe before allocation. The scheduled MIR peaks at 4 and 4 live virtual GPRs. The allocated MIR and assembly show the final machine instructions. [Count scheduled MIR](demo/count-scheduled.mir) · [Count allocated MIR](demo/count-allocated.mir) · [Count assembly](demo/count.as) · [Register scheduled MIR](demo/registers_delta_one-scheduled.mir) · [Register allocated MIR](demo/registers_delta_one-allocated.mir) · [Register assembly](demo/registers_delta_one.as)

The frozen example input has argument `0`. The independent reference expected return word `1515866569`, and the simulator returned `1515866569`. The two updated state words were `[2105375876, 3705457989]` in both the reference and the replayed simulator memory. The remaining global words matched their independent reference values. The recorded memory sites map final global accesses and allocator stores and reloads to executed PCs. [Per-PC provenance](demo/trace.json)

| Measured layer | Count-first | Register-first, `Δ=1` |
|---|---:|---:|
| Local recipe instructions | 7 | 8 |
| Local register demand | 3 | 2 |
| Peak live virtual GPRs in scheduled MIR | 4 | 4 |
| Static kernel instructions | 81 | 89 |
| Example executed instructions, wrapper and HALT included | 88 | 96 |
| Aggregate executed instructions across 1007 inputs | 88616 | 96672 |
| Example allocator spill stores / reloads | 0 / 0 | 0 / 0 |
| Example total loads / stores | 15 / 2 | 15 / 2 |

`synth-regs` with `Δ=0` selected the same candidate `2eb42aa0e8c28a342a3cb0aec983fcee02b5d6267611198cb42021276aef9e39` and emitted identical assembly. In this kernel, the `Δ=1` choice changes local demand while the complete-program instruction count increases. The trace reports actual spills separately from local demand and total LW/SW traffic. These counts are simulated instructions, not hardware cycle measurements.
