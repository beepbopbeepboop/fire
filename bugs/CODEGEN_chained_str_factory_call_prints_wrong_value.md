# CODEGEN: a factory call bound to a local, then called, prints the WRONG value (`True` for a str result) — single-TU

**Status: OPEN, unclaimed, PRE-EXISTING.** Filed 2026-12-15 by the fix-rescue-
perf-nested-module-compile-walk worker, which hit it while verifying the
master tree and did NOT fix it (outside that task's claim). It is recorded by
NAME as a baseline failure in two focus docs (see Timeline) but no doc treats
it as a bug, and no lane owns it.

## What fails

`test_gimple.py`'s `callable_return_type_survives_its_carrier` [single-TU]
(test added 2026-10-01, `720a0b31b`; the failing shape added 2026-10-30,
`5b041eae4` "carry a capturing closure's str return through factory, local,
and chained calls"). The test compares the compiled program's stdout against
CPython's, on BOTH modes (single-TU, link-mode), and reports the first failing
mode — so link-mode is unmeasured until single-TU is fixed.

The failing shape inside the fixture's `use_str_factory()`:

    def mk_str(p: str):
        def inner(x: str) -> str:
            return p + x
        return inner
    def use_str_factory():
        g = mk_str("<")          # factory result BOUND TO A LOCAL
        print(g(">"))            # -> prints "True" instead of "<>"
        print(mk_str("[")("]")   # inline shape -> prints "[]" CORRECTLY

Measured at master tip `487c56c6c` (full `test_gimple.py` under memslot gb8,
2026-12-15). Both stdouts have 15 lines; line 12 is the divergence:

    FAIL  callable_return_type_survives_its_carrier [single-TU]: compiled
    stdout '...2.5\nFalse\nTrue\n[]\n2.5\nhi\n' != CPython
    '...2.5\nFalse\n<>\n[]\n2.5\nhi\n'

Expected: PASS — the compiled stdout equals CPython's on both modes, so
`print(g(">"))` prints `<>` ("<" + ">" concatenated). Instead it prints
`True` — a str-returning closure reached THROUGH A LOCAL prints a manufactured
bool where CPython prints the concatenated string. The very next
shape, the INLINE factory call `mk_str("[")("]")`, prints `[]` correctly, so
the defect is in the local-bound carrier, not in chained-factory lowering as
such. The preceding line (`mk_bool()()` printing `False`) is correct, so the
bool-ness is not leaking from an adjacent shape either — `True` is manufactured
by the failing shape's own path.

## Why it matters

A wrong artifact (a plausible bool where a string belongs) pinned against
CPython's stdout. The test's docstring states the contract the failing shape
exercises: for a FACTORY the answer "has to ride on the CallExpr node rather
than on any value" — and the local-bound hop is exactly where the value stops
riding on the node. Note for the fixer: `8a12586d3` (2026-12-15) now writes
`node.ctype` on every lowered CallExpr; whether that interacts with this
failure's mode is for the bisect below to say — the failure is PRE-EXISTING
(per Timeline), so `8a12586d3` did not cause it, but it may have changed its
signature.

## Timeline / regression window

- 2026-10-01: test added (`720a0b31b`).
- 2026-10-30: the `mk_str` local-bound factory shape added (`5b041eae4`);
  presumably green at its landing.
- 2026-12-13: FAILING — recorded as a baseline failure in
  `bugs/focus/GATE_recover_land_remainder.md` (486/10 at `bdc029cd8`) and
  `bugs/focus/GIR_selfhost_compiled_output_diverges.md` (486/10 at
  `b02161c90`), both as Δ0 comparisons with no cause and no owner.
- 2026-12-15: still failing at master tip, same test name.

So the regression landed between 2026-10-30 and 2026-12-13. 580 commits
touched `mojo/backend_gimple/emit_calls.py` in that window — narrow the bisect
with the failing machinery first (`_callable_ret_types`,
`_container_callable_ret`, `_lc_non_ident_callee`, `_bound_method_ret_types`,
the local-store propagation the test docstring describes).

Bisect measurement (full `test_gimple.py` at `6dd0813f6` = `8a12586d3^`,
memslot gb8, 2026-12-15): **531 passed / 1 failed — this test FAILS there
with a byte-identical signature** (line 12 `True` vs `<>`, same stdout). So
`8a12586d3` did not cause it and did not change its failure mode; the
pre-existing window 2026-10-30..2026-12-13 stands.

## Exact next step

1. Reduce to the minimal shape (factory -> local -> call -> print), build
   single-TU, and dump the generated C for the `g(">")` call: find where the
   str result becomes a bool (`True` is a manufactured value — identify the
   arm that emits it).
2. The bisect above confirms the pre-existing window 2026-10-30..2026-12-13
   (`8a12586d3` left the signature byte-identical): `git bisect` inside that
   window with the single test, narrowing first with the failing machinery
   (`_callable_ret_types`, `_container_callable_ret`, `_lc_non_ident_callee`,
   `_bound_method_ret_types`, the local-store propagation).
3. Fix at the root (the local-bound carrier must carry the str return type);
   then re-measure link-mode — the test stops at the first failing mode, so
   the second mode is unmeasured until the first is green.
4. The test (CPython-stdout comparison on both modes) is the pin.
5. Gate note: the `gimple` job carries NO `expect=` marker, so `check` is
   red while this is red. Prefer the fix over a marker (CLAUDE.md).

## Verification the filer ran

- `git archive master | tar -x` into a disposable tree, full `test_gimple.py`
  under `python3 tools/memslot.py --gb 8`: 529 passed / 3 failed (the three
  named across the two docs filed this round); this test's failure line
  quoted verbatim above.
- `test_new_syntax_parsing.py` 209/0 and `test_procrun.py` 22/0 on the same
  tree (unrelated to this doc; recorded for the round's completeness).