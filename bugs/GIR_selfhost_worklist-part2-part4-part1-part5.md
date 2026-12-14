# GIR selfhost worklist part 2 part 4 part 1 part 5: a spread that omits SEVERAL required parameters names them all

Split from `bugs/hard/GIR_selfhost_worklist-part2-part4-part1.md` (see its SPLIT line). The binder
raises its missing-argument TypeError at the parameter it is filling
(`emit_calls.py:993-1008`, one name, singular wording). CPython names every required parameter the
call left out, with a plural message:

    f() missing 2 required positional arguments: 'a' and 'b'
    f() missing 3 required positional arguments: 'a', 'b', and 'c'
    f() missing 2 required keyword-only arguments: 'a' and 'b'

and when both kinds are missing it reports the POSITIONAL group only. The interpreter already does
this for positional parameters (`myinterpreter.py:3106-3150`) but not for keyword-only ones
(`:3102` raises for the first name alone); the compiled binder does it for neither.

This part owns the counting/wording rule for a spread-bound call. It does not own the single-missing
shape or the defaulted/absent shapes (`test_dict_spread_missing_required.py`, 15/15 green), and it
does not own collisions (part 3) or key kinds (part 4).

## Goal

With `d = {}` (or any spread dict that lacks the names), these print CPython's exact line on BOTH
engines:

    def f(a, b): return a + b
    f(**{})                 # TypeError: f() missing 2 required positional arguments: 'a' and 'b'

    def f(a, b, c): return a + b + c
    f(**{})                 # TypeError: f() missing 3 required positional arguments: 'a', 'b', and 'c'

    def f(*, a, b): return a + b
    f(**{})                 # TypeError: f() missing 2 required keyword-only arguments: 'a' and 'b'

and the two controls keep CPython's answer exactly:

    def f(a, *, b): return a + b
    f(**{})                 # TypeError: f() missing 1 required positional argument: 'a'   (positional group wins)
    def f(a): return a
    f(**{})                 # TypeError: f() missing 1 required positional argument: 'a'   (singular wording)

A parameter supplied by the spread, by a positional, by an explicit keyword, or carrying a default
is not missing; only names the call actually failed to bind are listed, in declaration order.

## Measured (2026-12-13, this worktree, before the fix)

Each program catches the TypeError and prints `"TypeError:", e`.

| shape | CPython | `fire.py run` | `fire.py --jit` |
|---|---|---|---|
| `def f(a, b); f(**{})` | `missing 2 … arguments: 'a' and 'b'` | same | `missing 1 … argument: 'a'` |
| `def f(a, b, c); f(**{})` | `missing 3 … arguments: 'a', 'b', and 'c'` | same | `missing 1 … argument: 'a'` |
| `def f(*, a, b); f(**{})` | `missing 2 required keyword-only arguments: 'a' and 'b'` | `missing 1 … keyword-only argument: 'a'` | `missing 1 … keyword-only argument: 'a'` |
| `def f(a, *, b); f(**{})` (control) | `missing 1 … positional argument: 'a'` | same | same |
| `def f(a); f(**{})` (control) | `missing 1 … positional argument: 'a'` | same | same |

## Acceptance

- The first three shapes print CPython's exact line on `fire.py run` AND `fire.py --jit` (the
  interpreter's keyword-only arm is part of this fix; the positional arm is already right and must
  not change).
- The two controls print exactly what they print today.
- The wording is CPython's: two names joined with `' and '`, three or more with `', '` between the
  first n-1 and `', and '` before the last; the noun is `argument`/`arguments` to match the count,
  and `keyword-only` is used only for a keyword-only group. Note that the existing compiled formatter
  in `_bind_call_with_dict_splat` (`emit_calls.py:1398-1404`) joins with `', '` and is NOT CPython's
  wording — copy `myinterpreter.py:3141-3150` instead, and let the test's CPython comparison be the
  oracle.
- The exception is still CPython's `TypeError` at run time (not a compile error), caught by a
  `try/except TypeError` in the program.

## Done when

`test_dict_spread_multi_missing_required.py` (NEW; written by this part). It writes each program as
both `.py` and `.mojo`, runs CPython, `fire.py run` and `fire.py --jit`, and requires all three
stdout+rc to agree, one line per program: the five shapes above plus a shape with one name supplied
by the spread and two missing (proving the listing is of the still-missing names only).

    python3 test_dict_spread_multi_missing_required.py

Cheap enough for the fast tier: six programs, ~10 s per `--jit` program (measured:
`test_dict_spread_unexpected_key.py`, two programs x three engines, 30 s), no `fire.py build`, no
`SELFHOST_OUT`.

## Notes

- Compiled path: the binder can collect the missing names in a pre-pass over the parameter table
  before emitting anything (it already has `param_names`, `_spread_kwonly`, defaults and which slots
  the positional/keyword inputs bound), then emit ONE `_emit_binding_type_error`
  (`emit_calls.py:18652`) and let the fill loop stop raising per parameter. The per-parameter
  contains/branch remains the binding mechanism; only the error reporting moves.
- Keyword-only grouping is a fact the binder already has (`_spread_kwonly`, a set of names); the
  positional group is everything required and not in it. Report positional first: with the mixed
  control CPython never mentions the keyword-only names.
- Interpreter: extend `myinterpreter.py`'s keyword-only arm (`:3102`) the same way the positional arm
  already works (`:3106-3150`), and leave `class`/overload error paths alone.
- Declare the new test file in `test_suite.py`'s `UNREGISTERED` with its reason (a compiled-path
  `--jit` pin of the `**`-spread binder's missing-argument wording, no gate bucket):
  `suite-self-test`'s estate check fails on an undeclared `test_*.py`.
