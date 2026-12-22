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

## Done when

`python3 test_gir_print_runtime_spread.py` passes: every program in its
`PROGRAMS` (the sole run-time spread shapes, plus `sep=None`/`end=None`) matches
CPython. This doc is deleted only when the MIXED-argument case below also lands,
with a program in the same test (`print(a, *xs, b)`, including an empty `xs`).

## Status (2026-12-22): sole run-time spread FIXED, mixed-argument spread still open

Landed:

- `runtime/fire_runtime.c` `mojo_str_spread_list(MojoList *xs, const char *sep)`:
  the str() text of a run-time list's elements joined by `sep`, each element
  spelled by its own kind (`mojo_list_get_boxed` + `mojo_str_word_fresh`). A
  str slot prints its text, not the quoted list repr.
- `mojo/backend_gimple/emit_infra.py` `_gen_print`: when the print's ONLY
  argument is a `*` spread that survived static splicing, the operand goes
  through `_materialize_as_list` and the text from `mojo_str_spread_list` is
  printed through the same `print_fn` (`file=`) and `_emit_end` (`end=`) as any
  print. The `sep=` resolution is now one shared `_resolve_sep_var`.
- Same change, found while testing the sep path: `sep=None` and `end=None` were
  matched with `isinstance(..., NoneLiteral)`, which never fires (the None arrives
  as another node), so `print(4, 5, sep=None)` printed `405` and
  `print(x, end=None)` printed a spurious `0`. Both now use `gen._is_none_literal`
  and resolve to CPython's defaults (`' '` and newline). This also changes the
  static-args path, which had the same bug.
- Test: `test_gir_print_runtime_spread.py` (11 programs, compiled and compared
  with CPython). Before the fix the list, tuple-param and list-with-sep cases
  each printed the container repr (measured with `compile_mojo_to_gimple_exe`).

Still open (the rest of the next step):

- A run-time spread mixed with other arguments, `print(a, *xs, b)`, still goes
  through the static path and prints `xs`'s repr as one value. The separator
  count depends on `len(xs)` (an empty `xs` must print one separator between `a`
  and `b`, not two), so it needs a runtime separator state: the spread's
  elements, and the `sep` before each one, emitted only once something has been
  printed. The sole-spread helper cannot express that; the natural next step is
  a per-element helper that returns whether it printed (`mojo_print_spread_elems`
  taking `print_fn`'s target and a "already printed" flag), and emitting the
  surrounding separators under that flag.
- Coverage: `test_gir_spread_static_literal_args.py` has 13 failing subtests on
  master (cross-module and method-callee float/tagged spreads, and the
  `imported_*_evidence` shapes). They fail identically without this change and
  belong to the docs that already track them (`CODEGEN_imported_float_param_evidence`,
  `CODEGEN_closure_float_param_evidence`, `CODEGEN_method_ctor_arity_typeerror`).

The literal half of the same shape is pinned by `test_gir_spread_static_literal_args.py`
and the doc `bugs/GIR_selfhost_worklist-part2-part2.md`.
