# GIR self-host worklist part 2 part 1 part 2 part 1: stage1 gcc rejects `return self._parse_funcdef([])` in fire_compiler.py Parser._parse_stmt

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). That doc's runtime half (the `add3(*args)`
word reading) needs a self-hosted binary, and `tools/selfhost_probe.py build` fails at the stage1 gcc
step at HEAD before any binary exists. The first real gcc error, recorded in that doc's Status
(2026-12-13), is in the generated C for `fire_compiler.py`:

- `fire_compiler.py:10841`, `10843`, `10967`, `11104` — `expected expression before '(' token` inside
  `Parser._parse_stmt`, on the statements `self._advance(); return self._parse_funcdef([])` and
  `return self._parse_assert()`; `fire_compiler.py:11241` — `invalid argument to gimple call`.

Those line numbers are from the scratch build log and may have drifted; locate the shape by the
statements, not the numbers.

## Goal

Reproduce the `expected expression before '('` error on a minimal Mojo program that contains the same
statement shape as `Parser._parse_stmt`, find which lowering step emits the bad C for it, and fix that
lowering. The fix belongs in the shared lowering (`mojo/backend_gimple/*` or `gimple_codegen.py`), not
in `fire_compiler.py`.

## Acceptance

- Compiling the minimal repro through `gimple_codegen.compile_to_gimple(<repro.mojo>, do_imports=False)`
  and then running `gcc -fsyntax-only` on the emitted C reports no `expected expression` error for the
  `return self._parse_funcdef([])` statement.
- The same pass applies to `fire_compiler.py`'s `_parse_stmt` in the whole-file emit (checked by the
  test below through the repro, not by a full build).

## Done when

New test `test_gir_selfhost_stage1_parse_stmt_gcc.py` (added by this part). It writes a minimal class
method with `self._advance(); return self._parse_funcdef([])` and `return self._parse_assert()` to its
own scratch file under `.tmp/`, runs `compile_to_gimple` on it, runs `gcc -fsyntax-only` on the output,
and asserts gcc exits 0 with no `expected expression` diagnostic. It FAILS at HEAD.

    python3 tools/memslot.py --gb 8 --label stage1-parse-stmt -- python3 test_gir_selfhost_stage1_parse_stmt_gcc.py

## Status

Filed 2026-12-13 by the replan of `GIR_selfhost_worklist-part2-part1-part2`. Nothing landed yet. The
shape of the failing C has not been read, so the root cause is unknown.
