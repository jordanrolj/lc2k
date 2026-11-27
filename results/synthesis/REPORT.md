# LC2K synthesis benchmark results

Smoke passed **552** observations and full passed **3,312** across **46** compiler configurations. All row statuses in the full run were `{'pass': 3312}`. The archived search verified **20** distinct recipe IDs.

![Recipe length against local register demand](recipe-costs.svg)

![Search coverage against candidates examined and elapsed time](search-coverage.svg)

![Absolute counts and paired spill differences](paired-counts.svg)

## Policy and candidate comparison

- **Masked update** averaged 63.00 versus 63.00 executed instructions. Mean absolute spill-store and reload differences were 0.00 and 0.00. Instruction wins, ties, and regressions were 0, 72, and 0.
- **Dot product** averaged 1413.08 versus 1413.08 executed instructions. Mean absolute spill-store and reload differences were 0.00 and 0.00. Instruction wins, ties, and regressions were 0, 72, and 0.
- **Sparse dot product** averaged 877.33 versus 877.33 executed instructions. Mean absolute spill-store and reload differences were 0.00 and 0.00. Instruction wins, ties, and regressions were 0, 72, and 0.
- **Rolling hash** averaged 53.00 versus 53.00 executed instructions. Mean absolute spill-store and reload differences were 0.00 and 0.00. Instruction wins, ties, and regressions were 0, 72, and 0.

The candidate sweep and all Δ=0 comparisons are recorded in [summary.json](summary.json).

## Full-width runtime multiplication

- **Multiply** peaked at 5 live scheduled virtual registers. It emitted 27 static instructions including the wrapper, 0 static spill stores, and 0 static reloads. It averaged 320.42 executed instructions, 0.00 spill stores, 0.00 reloads, and 6.00 total memory accesses. Loop visit histogram {32: 72}.
- **Multiply under pressure** peaked at 14 live scheduled virtual registers. It emitted 78 static instructions including the wrapper, 9 static spill stores, and 9 static reloads. It averaged 425.19 executed instructions, 8.97 spill stores, 39.33 reloads, and 63.29 total memory accesses. Loop visit histogram {32: 71, 0: 1}.

## Application variant

The sparse dot product is benchmark-only IR. Its return and memory matched the dense dot product across 72 passing pairs. Static size rose from 97 to 118 instructions, while the mean executed count changed from 1413.08 to 877.33. Mean memory traffic changed from 122.00 to 19.19. The executed count improved on 72 inputs, tied on 0, and regressed on 0.

## Optional cycle estimates

- With 1-cycle data memory, the dense and sparse dot products averaged 1796.08 and 1082.88 cycles under `five-stage-in-order-v1`.
- With 3-cycle data memory, the dense and sparse dot products averaged 2040.08 and 1121.26 cycles under `five-stage-in-order-v1`.

Only passing pairs contribute to comparisons. Counts exclude static data and include the wrapper and HALT in execution. Search seconds time the offline tool. The separate fresh toolchain build is recorded in [verification.json](verification.json).

[Smoke rows](smoke/rows.jsonl.gz) · [Full rows](full/rows.jsonl.gz) · [Frozen inputs](manifest.json) · [Search archive](search.json)
