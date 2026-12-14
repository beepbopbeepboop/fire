# GIR selfhost worklist part 2 part 4 part 1 part 1: an explicit keyword beside a `**` spread into a `**kwargs` slot

Split from `bugs/hard/GIR_selfhost_worklist-part2-part4-part1.md` (see its SPLIT line). That doc owns
the binder `_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py`) and its step 4,
"merge remaining spread keys + explicit extra kwargs into the `**kwargs` slot". The remaining spread
keys ride in `_dvar` and already work. The EXPLICIT extra keywords do not: the merge loop
(`emit_calls.py:1016-1033`) calls `gen._rt_void('mojo_dict_set_str'/…'_double'/…'_int', […])` with
typed `(ctype, value)` PAIRS, but `_rt_void` takes VALUES (`emit_resolve.py:3037-3039`, and its
`_rt_args` docstring at `emit_resolve.py:2996-3009`: "`args` are VALUES ... not `(ctype, value)` pairs"). The IR builder
then string-joins a tuple and the whole build dies.

This is one arm of the binder, not its design: do not restructure the binder here, and do not touch
the `_kwp` fallback (`GIR_selfhost_worklist-part2-part4-part3.md`) or the `*` expansion.

## Goal

A call that carries an explicit keyword BESIDE a `**` spread into a `**kwargs` slot compiles and
prints CPython's output:

    def f(a, **kw): return a + len(kw) * 10
    print(f(1, b=2, **{"c": 3}))            # CPython: 21

plus the string and float arms of the same loop (they fail identically; all three `mojo_dict_set_*`
spellings are in the one merged-kwargs loop):

    def g(a, **kw): return len(kw)
    print(g(0, s="x", **{"d": 1.5}))        # CPython: 2   (double arm)
    print(g(0, s="x", **{"t": "y"}))        # CPython: 2   (str arm)

## Measured (2026-12-13, this worktree, before the fix)

Each program through CPython, `python3 fire.py run` and `python3 fire.py --jit`:

| shape | CPython | `fire.py run` | `fire.py --jit` |
|---|---|---|---|
| `f(1, b=2, **{"c": 3})`, `def f(a, **kw)` | `21` | `21` | build fails, rc 1 |
| `g(0, s="x", **{"d": 1.5})` | `2` | `2` | build fails, rc 1 |
| `g(0, s="x", **{"t": "y"})` | `2` | `2` | build fails, rc 1 |

The build's own message, from `python3 fire.py build p.mojo`:

    File "/…/mojo/backend_gimple/emit_calls.py", line 1032, in _try_lower_call_with_dict_spreads
        gen._rt_void('mojo_dict_set_int', [('MojoDict *', _kwdict), ('char *', f'"{_k}"'), ('int64_t', _wv)])
    …
    TypeError: sequence item 0: expected str instance, tuple found

Controls (must stay green): the same callee with the extra keyword in the SPREAD only
(`f(**{"a": 1, "c": 30})`), with no extra key (`f(**{"a": 1})`), and with a fixed-parameter callee
(`def h(a, b, **kw)`) already print CPython's output on `--jit` today.

## Acceptance

- All three Goal shapes build and print exactly CPython's line through `fire.py --jit`, exit 0.
- `fire.py run` is unchanged on them (it is already correct; this is a compiled-path fix).
- The spread-only shapes of the same callee stay correct: `f(**{"a": 1, "c": 30})` still prints
  CPython's value on `--jit`; the fix may not change how remaining spread keys are merged.
- No behaviour change outside the explicit-extras loop: the arm is the only code this part edits
  (a `_rt_void`/`_rt_call` argument-form fix, not a binder redesign).

## Done when

`test_dict_spread_explicit_kw_beside_spread.py` (NEW; written by this part). It writes each program
as both `.py` and `.mojo`, runs CPython, `fire.py run` and `fire.py --jit`, and requires all three
stdout+rc to agree, one line per program: the three Goal shapes plus the three controls above.

    python3 test_dict_spread_explicit_kw_beside_spread.py

Cheap enough for the fast tier: six programs, ~10 s per `--jit` program (measured on this tree:
`test_dict_spread_unexpected_key.py`, two programs x three engines, 30 s), no `fire.py build`, no
`SELFHOST_OUT`.

## Notes

- `_rt_void`/`_rt_call`/`_rt_into` are the only runtime-call entry points in this file that take
  VALUES; `_emit_call`/`_call_expr` take `(ctype, value)` pairs. The two shapes already in this
  function are the model: `gen._rt_call('MojoDict *', 'mojo_dict_copy', [f"{_dvar}"])` a few lines
  above the loop, and `gen._call_expr('int', 'mojo_dict_contains', [('MojoDict *', _dvar), ('char *', _key)])`
  in the fill loop above it. Passing `_kwdict`, the `char *` literal and `_vv`/`_wv` as values lets
  `_repr_fix_args` convert from the temps' declared types, which is the same last step `_emit_call`
  takes.
- `_wv` is already `int64_t` by construction (`_vv if is_word(_vt) else gen._cast('int64_t', _vv)`);
  keep that cast, and keep the `is_cstr`/`is_double` dispatch — the bug is the argument FORM, not the
  type selection.
- Declare the new test file in `test_suite.py`'s `UNREGISTERED` with its reason (a compiled-path
  `--jit` pin of the `**`-spread binder, no gate bucket): `suite-self-test`'s estate check fails on
  an undeclared `test_*.py`, and this family's existing pins are declared there rather than in a
  bucket.
