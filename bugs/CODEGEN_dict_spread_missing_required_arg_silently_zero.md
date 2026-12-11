# CODEGEN: a `**dict` spread that omits a required parameter binds 0 instead of raising

Found 2026-12-10 while fixing the unexpected-keyword-under-`**d` defect (fixed by
`test_dict_spread_unexpected_key.py`; this is the other silent answer in the same binder).

Repro (`d` is empty, so `a` is required and absent):

    def f(a):
        return a
    d = {}
    try:
        print(f(**d))
    except TypeError as e:
        print("TypeError:", e)

Measured:

| engine | output |
|---|---|
| CPython | `TypeError: f() missing 1 required positional argument: 'a'` |
| `fire.py run` (interpreter) | `TypeError: f() missing required argument: 'a'` (correct) |
| `fire.py --jit` (compiled) | `0`, exit 0 — silently wrong |

## Why (read, not measured)

`_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py`), in the loop that fills
unbound slots by name from the spread copy `_dvar`: when a parameter has no static default
(`_dflt_expr is None`) it binds `_null_default_pair(_pct)`, a typed zero, with the comment "No static
default known: for spread binding this is unsafe to guess 0". The guess is made anyway. The
unbound-slot fill at the end of the same function does the same thing, so a required parameter the
dict does not carry is never reported.

The explicit-argument binder right above it (`_bind_call_with_star_splat`'s keyword loop and the
`C(**kw)` binder around line 680) already emits CPython's "missing required argument" error when a
required slot is unbound, so this is a parity gap inside one file, not a missing design.

## Expected

Every engine raises `TypeError: f() missing ... required ...: 'a'` for an absent required parameter
under a `**` spread, with the same wording the explicit-argument path uses.

## Exact next step

1. In `_try_lower_call_with_dict_spreads`, for a parameter with no static default, do not bind the
   typed zero. Emit the runtime `mojo_dict_contains(_dvar, "<name>")` test (the pop already did this
   for the present case) and, when absent, raise the missing-argument TypeError through
   `_emit_call('void', '', 'mojo_raise_...', ...)`. Reuse the existing message helper; do not add a
   second wording. Only a parameter WITH a default may fall back to the default value.
2. Add a regression test next to `test_dict_spread_unexpected_key.py` that runs
   `def f(a)` with `f(**{})` through `python3`, `fire.py run` and `fire.py --jit`, requiring the same
   output in all three.

## Notes

- Keyword-only parameters take CPython's other phrasing ("missing required keyword-only argument").
  Cover both in the test.
- Do not change the default-value path: a parameter with a default that is absent from the dict must
  still take the default.
