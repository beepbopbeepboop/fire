# CODEGEN: a subscript read uses one static accessor on a list that gained its kinds row via extend/spread/concat

Status: open, measured 2026-12-09 on `3f585c89c` while closing the runtime
`mojo_list_extend` kinds-row double-stamp (fixed upstream in `87bc29eb8`;
its pinning case `extend_mixed` in `test_container_subscript_static_kinds.py`
passes, and fails against the pre-fix runtime with the doc's exact decimal).
Filed per the worker rule "file bugs you hit but do not fix": the runtime
row is CORRECT in every repro below — the defect is the accessor the
codegen chooses for the subscript read. Sibling of the row-less all-int
list generic-repr crash (the generic walker dereferenced bare ints as
strings; fixed in 5f82916cc), different mechanism
(there: no static element type at `print`, generic walker dereferences
ints; here: a single static element kind exists and is wrong for the
heterogeneous slots).

## Repro (compiled path: `compile_to_gimple` + `gcc -fgimple` against
## `runtime/fire_runtime.c`, the harness in
## `test_container_subscript_static_kinds.py`; CPython is the oracle)

    xs = [1, 2]
    xs.extend([3.5])
    print(xs[0])   # CPython 1;    compiled 5e-324  (int 1 read as double)
    print(xs[2])   # CPython 3.5;  compiled 3.5
    print(xs)      # CPython [1, 2, 3.5]; compiled [1, 2, 3.5]  <-- repr OK

    s = [1, 2.5]
    e = [*s]
    print(e[0])    # CPython 1;    compiled 5e-324
    print(e)       # CPython [1, 2.5]; compiled [1, 2.5]        <-- repr OK

    xs = [1, 2]
    ys = xs + [3.5]
    print(ys[0])   # CPython 1;    compiled 1
    print(ys[2])   # CPython 3.5;  compiled 4615063718147915776 (bits as int)

Controls that PASS on the same build: `xs.append(3.5)` subscript reads,
`e = [0, *s]` subscript reads, and `d = [1, 2.5]; d.extend([9, 8.5])`
(dst already rowed at the literal — the `extend_mixed` case).

## Mechanism (measured in the generated C)

For the first repro the generated C reads BOTH slots through
`mojo_list_get_double_checked(xs, i)`; for the concat repro through the
int accessor. `mojo_list_get_double_checked` just reinterprets the slot
word (`fire_runtime.c:5361`) — the accessor choice is purely static.
`_ls_list` (`mojo/backend_gimple/emit_calls.py:17546`) skips the
compile-time snapshot only for a value the codegen tracks as row-carrying
(`gen._word_has_slot_kinds(ov)`), and such a value takes the boxed runtime
read instead. That tracking is never established here:

- `xs = [1, 2]` is all-int, so at the literal it records no row and no
  slot-kinds tracking. The extend lowering (`emit_methods.py:8381`)
  widens the uniform element kind to the source's ('double') but does
  not mark `xs` row-carrying, so every later subscript read uses the
  one static accessor. At run time `_list_word_push` DOES build the
  row correctly ("iid": pre-existing slots derived via
  `_slot_kind_derive(..., 'i')`, `fire_runtime.c:2901`) — which is why
  `print(xs)` is correct while `xs[0]` is not.
- `[*s]`: the spread lowering (`emit_exprs.py:12034`) builds the fresh
  list with `mojo_list_extend(_t5, s)` but does not propagate `s`'s
  slot-kinds tracking onto the result. `[0, *s]` passes because the
  int head gives the result its own literal tracking.
- Concat: the result takes the left side's uniform element kind ('i'),
  again with no slot-kinds tracking on the result value.

The `append(3.5)` control passes, so the append arm already establishes
whatever tracking keeps its reads on the runtime row — mirror it.

## Next step

In the extend arm (`emit_methods.py:8381`), the spread/display arm
(`emit_exprs.py:12034`) and the concat lowering: when the source may
carry a kinds row (or the destination may gain one), mark the
destination/result with `gen._word_mark_slot_kinds(...)` — propagating
the source's tracking for spread/concat results — so `_ls_list` takes
the boxed runtime-kind read for these values, exactly as it does for a
heterogeneous literal. Confirm against the append arm first: whatever
it marks on `append_double` is the pattern to copy, in the same file
family, rather than new machinery.

Verify: the three repros above against CPython; add them as cases
(`extend_float_onto_rowless`, `spread_fresh`, `concat_mixed`) to
`test_container_subscript_static_kinds.py` in the fixing commit (all 18
current cases must stay green); `test_runtime_diff.py` containers area
as the broader net. No change to `runtime/fire_runtime.c` is needed —
the row is already one correct byte per slot; a C-level probe of
`mojo_list_get_kinds` after the extend is the way to re-prove that if
it is ever in doubt.
