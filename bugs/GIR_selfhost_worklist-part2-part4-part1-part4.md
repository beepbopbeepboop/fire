# GIR selfhost worklist part 2 part 4 part 1 part 4: a `**` spread whose keys are not strings

Split from `bugs/hard/GIR_selfhost_worklist-part2-part4-part1.md` (see its SPLIT line). CPython
validates a `**` operand's keys before it binds anything: every key must be a `str`, else
`TypeError: keywords must be strings`. The interpreter gets this for free (the mapping reaches the
real Python callable), and `fire.py run` already prints that line. The compiled binder does not: it
looks keys up by name with `mojo_dict_contains(dvar, "<param>")`, and an integer key is simply a
miss, so
- on a callee with required parameters the call raises CPython's MISSING-argument TypeError for the
  first parameter (the int key is invisible), and
- on a callee with a `**kwargs` slot the int key is merged into the dict and the call runs with a
  keyword CPython would have refused.

This part owns the key-kind validation for the shapes the binder binds (a `**` spread with no `*`,
or a literal `*` already expanded). A non-string key on a DECLINING shape (`*` beside `**`) belongs
to `GIR_selfhost_worklist-part2-part4-part3.md`'s operand preparation
(`_decline_spread_dict_pair`): do not edit that path here.

## Goal

Both shapes below print `TypeError: keywords must be strings` on the compiled path, exactly as CPython
and `fire.py run` already do:

    def f(a, b): return a + b
    f(**{1: 2})                      # CPython: TypeError: keywords must be strings

    def g(**kw): return len(kw)
    g(**{1: 2})                      # CPython: TypeError: keywords must be strings

and a mixed mapping is refused the same way even though one of its keys is a valid parameter name:

    def f(a): return a
    f(**{"a": 1, 1: 2})              # CPython: TypeError: keywords must be strings

## Measured (2026-12-13, this worktree, before the fix)

| shape | CPython | `fire.py run` | `fire.py --jit` |
|---|---|---|---|
| `f(**{1: 2})`, `def f(a, b)` | `TypeError: keywords must be strings` | same | `TypeError: f() missing 1 required positional argument: 'a'` |
| `g(**{1: 2})`, `def g(**kw)` | `TypeError: keywords must be strings` | same | `1` (no error; `len(kw) == 1`) |
| `f(**{"a": 1, "b": 2})` (control) | `3` | `3` | `3` |

No compiled source in the tree contains the string `keywords must be strings` today (it reaches
`fire.py run` only through CPython), so this part adds both the check and the message.

## Acceptance

- The three shapes above print `TypeError: keywords must be strings` through `fire.py --jit`, with
  the same line through `fire.py run` and CPython; the string-key control still prints `3`.
- The check runs BEFORE any binding, so no "missing argument" or "unexpected keyword" message can
  win over it (a mixed mapping must not bind `a` first and then complain about the int key).
- A bool key (`{True: 1}`) and a bytes key (`{b"x": 1}`) are refused with the same message: the
  runtime already distinguishes those key kinds (`mojo_dict_keys`'s per-slot kind row,
  `runtime/fire_runtime.c:20306`), so the check is on the kind, not on the text.
- The runtime addition is one small predicate/iterator; do not duplicate the dict walk in Python
  codegen, and do not change `mojo_dict_contains`/`mojo_dict_pop_*` semantics (ordinary dict lookups
  with a non-string key are legal Python and must keep working).

## Done when

`test_dict_spread_nonstring_keys.py` (NEW; written by this part). It writes each program as both
`.py` and `.mojo`, runs CPython, `fire.py run` and `fire.py --jit`, and requires all three stdout+rc
to agree, one line per program: the three Goal shapes plus the two key-kind variants and the
string-key control.

    python3 test_dict_spread_nonstring_keys.py

Cheap enough for the fast tier: six programs, ~10 s per `--jit` program (measured:
`test_dict_spread_unexpected_key.py`, two programs x three engines, 30 s), no `fire.py build`, no
`SELFHOST_OUT`.

## Notes

- The binder's entry already copies the operand (`mojo_dict_copy`) and then binds; put the validation
  on the ORIGINAL operand (or the copy, before the fill) so a non-mapping operand's existing
  `Value after ** must be a mapping, not X` message still fires first for a non-dict
  (`test_interp_double_star_spread_binding.py` pins the operand check).
- `mojo_dict_keys(d)` returns key OBJECTS with a kind row; a str key's object is its text, so a
  predicate can stop at the first non-str kind. `mojo_raise_type_error(char *)` is the raise helper
  the binder already uses for its binding messages — the message here has NO callee name.
- CPython checks keys in insertion order and raises before evaluating the callee; keep the check
  before the keyword-only/required checks so the message matches even when a required parameter is
  also missing.
- Declare the new test file in `test_suite.py`'s `UNREGISTERED` with its reason (a compiled-path
  `--jit` pin of the `**`-spread key-kind rule, no gate bucket): `suite-self-test`'s estate check
  fails on an undeclared `test_*.py`.
