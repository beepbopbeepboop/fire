# CODEGEN: `print(...)` in VALUE position prints one argument and yields 0

`print` used as a value — `r = print(a, b, c)` — is not routed to
`_gen_print` (the statement fast path in `emit_stmts._gen_stmt_ExprStmt` owns
that). It falls through to the ordinary call/value lowering, which prints only
the first argument, emits no separator and no newline, and binds `r` to `0`.

## Measured (2026-12-11, this worktree)

Reference GIMPLE backend (`test_gimple_runner.compile_mojo_to_gimple_exe`, gcc
`-fgimple`, run and compared with CPython on the same text):

    def g():
        r = print(1, 2, 3)
        print(r)
    g()

compiled program prints `10\n`; CPython prints `1 2 3\nNone\n`. Same for one
argument (`r = print(7)` -> `70\n` vs `7\nNone\n`) and for a spread
(`r = print(*[1, 2, 3])` -> `10\n`). The emitted C builds the argument list,
prints `mojo_str_word_fresh((int64_t)1)` with no separator/newline, then assigns
`r = 0`; the remaining arguments never reach a `mojo_print`.

The statement form `print(1, 2, 3)` and `print(*[1, 2, 3])` are correct, so this
is specific to print's VALUE (return-value-consuming) lowering.

## Exact next step

In `_lower_call`/`_lower_named_call`, intercept `fname_raw == 'print'` when the
call is NOT the statement fast path: route it to `_gen_print` (it already
handles `sep=`/`end=`/`file=` and returns nothing) and answer the value as
`None` (`('int64_t', '0')` with `_word_mark_dyn`/the None box as the existing
null-value helpers do), rather than calling a runtime `print` symbol. Add a
test next to `test_gir_spread_static_literal_args.py` compiling and running
`r = print(1, 2, 3); print(r)` and `print(r is None)` against CPython.

## Not the same bug as

* `bugs/CODEGEN_print_runtime_list_spread.md` — the statement form with a
  runtime-sized spread; that one is `_gen_print`'s missing runtime loop.
* `bugs/mid/GIR_selfhost_worklist-part2-part2.md` — the statically sized literal
  spread, fixed 2026-12-11.
