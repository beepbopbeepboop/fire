# GIR self-host worklist part 2 part 1 part 2 part 2: stage1 gcc rejects the delegating `binder_bound=binder_bound` call in gimple_codegen.py

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). The same stage1 gcc run that fails in
`fire_compiler.py` (see `GIR_selfhost_worklist-part2-part1-part2-part1`) also fails in the generated C
for `gimple_codegen.py`, which the parent doc recorded on 2026-12-13:

- `gimple_codegen.py:5696` — `expected expression before '-' token` in the delegating wrapper
  `_expand_sole_spread_into_fixed_slots` (the `binder_bound=binder_bound` call), followed by
  `gimple_codegen.py:5697` `non-trivial conversion in 'integer_cst'` (a stray `_t3 = -2;` line).

Line numbers are from the scratch build log and may have drifted; locate the wrapper by name.

## Goal

Reproduce the `expected expression before '-'` error with a minimal delegating function that passes a
keyword argument whose value is a bare name, and fix the lowering that emits a `-` where an expression
is expected. A stray `-2` integer constant next to it suggests a keyword-argument or unary-operator
lowering defect; confirm which before fixing.

## Acceptance

- The minimal repro, compiled through `gimple_codegen.compile_to_gimple(<repro.mojo>, do_imports=False)`
  and checked with `gcc -fsyntax-only` on the output, produces no `expected expression` and no
  `non-trivial conversion` error.
- The wrapper's own emitted C no longer has the `-` / `-2` fragment at the `binder_bound=` call.

## Done when

New test `test_gir_selfhost_stage1_binder_bound_gcc.py` (added by this part). It writes a minimal
function that delegates with `binder_bound=binder_bound` to `.tmp/`, runs `compile_to_gimple` on it,
runs `gcc -fsyntax-only` on the output, and asserts gcc exits 0 with neither diagnostic. It FAILS at
HEAD.

    python3 tools/memslot.py --gb 8 --label stage1-binder-bound -- python3 test_gir_selfhost_stage1_binder_bound_gcc.py

## Status

Filed 2026-12-13 by the replan of `GIR_selfhost_worklist-part2-part1-part2`. Nothing landed yet. The
emitted C for the wrapper has not been read, so the root cause is unknown.
