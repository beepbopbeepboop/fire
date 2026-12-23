# CODEGEN: `print(*xs)` with a runtime-sized list prints the list, not its elements

`print` is handled by a statement-level fast path (`emit_stmts._gen_stmt_ExprStmt`,
`raw_name == 'print'` -> `emit_infra._gen_print`) that never reaches
`_lower_named_call`. `_gen_print` now expands a **statically sized** `*` spread
(`print(*[1, 2, 3])`, fixed 2026-12-11 by `ast_rewriter.expand_static_star_args`
plus the expansion at `_gen_print`'s entry), but a spread whose length is only a
run-time fact is still lowered as ONE expression and printed as the container's
repr.

## Measured (2026-12-11, this worktree)

Reference GIMPLE backend (`test_gimple_runner.compile_mojo_to_gimple_exe`, gcc
`-fgimple`, program run and compared with CPython on the same text):

    def g():
        xs = [1, 2, 3]
        print(*xs)
    g()

compiled program prints `[1, 2, 3]\n`; CPython prints `1 2 3\n`. The same is
true for `print(*(1, 2))` and for a tuple/list parameter forwarded with `*xs`.
`python3 fire.py run` is correct (the interpreter unpacks at run time), so this
is a compiled-path-only divergence.

Literal spreads are NOT affected any more (`print(*[1, 2, 3])` prints
`1 2 3`), and neither is a statically sized tuple spread.

## Why it is not just "lower the list and print it"

`_gen_print`'s per-argument dispatch is compile-time: each element must go
through the bool/None/str/container/double repr arms it selects on the static
type, and `sep=`/`end=` are emitted between arguments. A runtime list has no
per-element static type, so a fix needs a runtime loop that reads each element
with its own kind (`mojo_list_get_boxed` honours the list's kinds row; `None`
stays the None box), spells it with the same repr helper the word arms use, and
honours `sep`/`end` exactly once per element. There is no such helper today; the
existing `mojo_repr_list` produces the bracketed `[...]` form the bug prints.

## Exact next step

1. Add a runtime helper (e.g. `mojo_print_spread_list(MojoList *xs, char *sep,
   char *end)`) in `runtime/fire_runtime.c` that walks the list, reprs each slot
   by its kind, and writes `sep` between elements and `end` after the last.
2. In `_gen_print`, when an argument is a `*` spread of a non-literal operand,
   materialize it with `_materialize_as_list` (the same view a `for` over the
   value gets) and emit the helper instead of adding the pair to `parts`.
3. Test in `test_gir_spread_static_literal_args.py` (or a new
   `test_gir_print_runtime_spread.py`): `xs = [1, 2, 3]; print(*xs)` and
   `print(*xs, sep="-")`, compiled and run, stdout must equal CPython's.

The literal half of the same shape is pinned by `test_gir_spread_static_literal_args.py`
and the static-literal `*` spread work (`test_gir_spread_static_literal_args.py`).
