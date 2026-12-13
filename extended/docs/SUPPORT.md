# Supported inputs

The table describes the default backend. The C column covers the pinned, validated frontend route.

| Feature | Direct LLVM IR acceptance | C acceptance |
|---|---|---|
| One leaf kernel, <=3 i32 arguments, i32 return | identity/add fixtures | identity/add fixtures |
| Modular ADD, full-width constants/copies | boundary/random values, overflow | unsigned add |
| Raw NOR / NOT | `nor.ll`, pressure tree | nor.c / not.c |
| LLVM register allocation and real spills/reloads | pressure.ll + saved MIR, random globals, wrong-spill negative | not claimed for C pressure workloads |
| EQ/NE branches, i32 PHIs | branch.ll / branch-ne.ll | C control-flow coverage not claimed |
| Simple bounded loops | loop.ll: 0, 1, 2, 7, 31 iterations | C loop coverage not claimed |
| Nonvolatile aligned i32 globals and constant-index arrays | memory.ll and pressure.ll | globals.c; neighbor isolation |
| Recognized direct-global constant byte-offset GEP | structural bounds/alignment tests | Clang's canonical memory shape |
| Rejection boundary | foreign triple/layout, bytes, multiply, invalid pointers/flags | multiply/byte/pointer source rejection |

The default mode rejects generic AND/OR, multiplication/division/shifts, variable array
indices, pointer arguments, ptrtoint/inttoptr and other casts, user allocas,
dynamic stack frames, function calls/recursion/varargs, libc/I/O, vectors,
floating point, atomics/volatile accesses, narrow/wide integer data, arbitrary
intrinsics, undefined/poison values, unmodeled flags, object emission/linking.
Unsigned source arithmetic avoids C signed-overflow assumptions. Nontermination
is diagnosed by the simulator instruction limit.

The project has one fixed-base leaf frame: r0/r5/r7 reserved, five allocatable
registers, stack base 61440 and maximum 4096 stack words. Images must fit 32768
words. Native LC2K has larger memory, but this explicit project image envelope
keeps absolute addresses and branch fields checked and stack regions separate.

## Generated arithmetic in direct LLVM IR

Pass `-lc2k-synth` to enable these operations in an admitted leaf kernel.

| Operation | Implementation |
|---|---|
| Bitwise AND and OR on `i32` | Generated ADD/NOR grammar, selected before register allocation |
| `mul i32` by 0, 1, 2, 3, 5, 7, 9, 10, 13, 15, 23, 27, 31, 43, 45, 63, 85, 93, 127, 171, 255, −1, −3, −7, −15, −31 or −63 | Verified ADD/NOR sequences, including identities and zero |
| `mul i32 %x, %y` with runtime operands | 32 rounds of bit testing, conditional addition and doubling |

All arithmetic wraps modulo 2³². Multiplication with `nsw` or `nuw`, poison/undef operands, other widths and full 64-bit products are outside the extension. A literal multiplier without an exported rule receives an explicit diagnostic. The restricted C route retains the default support in the table above.

Bare `-lc2k-synth` ranks verified recipes by instruction count first. Pass `-lc2k-synth-policy=synth-regs` to favor lower local demand within the bound set by `-lc2k-extra-instructions`, which defaults to one. [Run and verify generated code](WEEK2.md) · [Compare both policies](WEEK3.md)
