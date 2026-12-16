# CODEGEN: `int(v)` on a struct prints the right value but the generated C loses the `__int__` dispatch

**Status: OPEN, unclaimed.** Filed 2026-12-15 by the fix-rescue-perf-nested-
module-compile-walk worker, which hit it while verifying the master tree and
did NOT fix it (outside that task's claim; the worker's own census fix is
separate and landed in the same round).

## What fails

`test_gimple.py`'s `int_dispatch_on_struct_ordinary_path` (added 2026-12-09,
`56c8eeac2`, from `COMPILE_FAIL_Tools_gdb_libpython`: `int(x)` on a user
struct must call its `__int__` in the ordinary lowering).

Fixture: a `struct Value` with `__int__` returning `self._k + 5`;
`f(v: Value) -> Int: return int(v)`; `main` prints `f(Value(37))`.

Measured at master tip `487c56c6c` (full `test_gimple.py` under memslot gb8,
2026-12-15; the same three-failure set was independently recorded at base
`39536758b` by the a20n503 lane, in
`bugs/focus/CODEGEN_python_stdlib_closure_compilation.md` Status 2026-12-15,
which attributed no cause):

    FAIL  int_dispatch_on_struct_ordinary_path: the value is right but the
    generated C does not show the dispatch call (or still routes through
    mojo_make_int)

Expected: PASS — the generated C shows the `Value___int__` dispatch call and
no `mojo_make_int` (the test's two assertions: stdout `42\n`, then the C
shape). The program prints `42` (the correct answer), so the FIRST assertion
passes; the SECOND fails: the generated C either lacks the `Value___int__`
dispatch call or still contains `mojo_make_int`. The test's own message names
both halves as suspects — which half is true is the first thing to measure.

The generator-path twin `generator_struct_int_dispatch_via_cpp_path` PASSES
in the same run, so the defect is in the ORDINARY lowering path, not in the
shared dispatch machinery itself.

## Why it matters

A right value through the wrong path is a coincidence-shaped bug: the dispatch
contract (`int(v)` on a struct calls `Value___int__`) is what the test pins,
and `mojo_make_int`-shaped routing happens to yield 42 here only because
`__int__`'s answer is reachable another way for THIS fixture. Other shapes
(a `__int__` with side effects, a non-trivial return conversion) will diverge.

## Timeline / regression window

- 2026-12-09: test added (`56c8eeac2`), presumably green at its landing.
- 2026-12-13: PASSING — it is NOT in the 10-failure baseline recorded in
  `bugs/focus/GATE_recover_land_remainder.md` (full `test_gimple.py` 486/10
  at `bdc029cd8`) nor in `bugs/focus/GIR_selfhost_compiled_output_diverges.md`
  (486/10 at `b02161c90`).
- 2026-12-15 11:18: PASSING at `6dd0813f6` (= `8a12586d3^`) — measured, see
  bisect below.
- 2026-12-15 14:33: FAILING at master tip `081708628` (and still at `487c56c6c`;
  no `mojo/backend_gimple/*` commit between the two).

So the regression landed **2026-12-15 between 11:18 and 14:33** — the bisect
pins it to that window, not to the wider 12-13 range.

## Suspects (the 11:18..14:33 window)

- `8a12586d3` (11:18) "Fix bound method call return type and cache call
  expression types": `emit_calls.py` `_lower_call` grew a speculative
  `gen.lower_expr(node.func)` at its tail (bound-method routing), and
  `emit_exprs.py` `lower_expr` now caches `node.ctype = _rt` on every
  lowered CallExpr. The same landing also introduced the
  `every_ast_mutation_site_invalidates_the_walk_memo` red (that half is
  FIXED — see the commit adding the allowlist entry; the `ctype` write is
  invisible to the walk memo because `ctype` is not a `CallExpr` dataclass
  field).
- a20n493 loci2-4 (`85bff83a3`, `38352a9bb`, `576045936`, `1cf9c3fa6`):
  closure `value_ctype` presence reads, `_mkrf_round` memo presence reads,
  `_lbt_boxed_none_compare` union arm.
- a20n503 `_mojo_dup` mangling fix (`f08fd5e7d`, `a7e7ae49a`) and the
  bytes-%c landing (`be05fe0e0`, `8743a036b`).

Bisect measurement (full `test_gimple.py` at `6dd0813f6` = `8a12586d3^`,
memslot gb8, 2026-12-15): **531 passed / 1 failed — this test PASSES there**;
the single failure is `callable_return_type_survives_its_carrier` (filed
separately). The culprit is therefore inside `6dd0813f6..081708628`; the
suspect list above is that window's `mojo/backend_gimple/*` set, and
`8a12586d3` is the prime suspect (it is the landing that touched the call
lowering tail and the CallExpr node itself the same day).

## Exact next step

1. Reproduce and split the assertion: build the fixture single-TU, dump the
   generated C, and record WHICH half fails (no `Value___int__` symbol, or
   `mojo_make_int` present). The two halves point at different mechanisms.
2. The bisect above pins the culprit to `6dd0813f6..081708628` (2026-12-15
   11:18..14:33): `git bisect` inside that window with the single test (or
   revert-test `8a12586d3` first — prime suspect).
3. Fix at the root so the dispatch call appears in the C; the test (value +
   C shape) is the pin — do not weaken it to a value-only check.
4. Gate note: the `gimple` job carries NO `expect=` marker, so `check` is
   red while this is red. Prefer the fix over a marker (CLAUDE.md,
   "Known-failing tests: recorded, not hidden").

## Verification the filer ran

- `git archive master | tar -x` into a disposable tree, full `test_gimple.py`
  under `python3 tools/memslot.py --gb 8`: 529 passed / 3 failed (the three
  named above); this test's failure line quoted verbatim.
- Same tree, `test_new_syntax_parsing.py` 209/0 and `test_procrun.py` 22/0
  (unrelated to this doc; recorded for the round's completeness).