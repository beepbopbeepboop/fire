# CODEGEN/INTERP: an unexpected keyword argument is silently ignored (explicit `f(a=1, zz=2)` in the interpreter, and `f(**d)`'s extra key in both engines)

Found while measuring the spread-call shapes for `bugs/hard/GIR_selfhost_worklist-part2.md` (it is
NOT that bug and is not covered by its split): CPython raises `TypeError` for a keyword the callee
has no parameter (and no `**kwargs`) for. Here the call succeeds with the keyword ignored. Two
spellings are affected and the engines disagree, so the whole matrix is recorded:

| call | CPython | `fire.py run` (interpreter) | `fire.py --jit` (compiled) |
|---|---|---|---|
| `f(a=1, zz=2)` (explicit) | `TypeError` | `1` — silently ignored | `TypeError` — correct |
| `f(**{"a": 1, "zz": 2})` (`**` spread) | `TypeError` | `1` — silently ignored | `1` — silently ignored |

Measured 2026-12-10 in this worktree on the two programs below; `--jit` costs ~12 s / 0.4 GB, the
other two are instant.

    def f(a):
        return a
    try:
        print(f(a=1, zz=2))          # explicit twin
    except TypeError as e:
        print("TypeError:", e)

    def f(a):
        return a
    d = {"a": 1, "zz": 2}
    try:
        print(f(**d))                # spread
    except TypeError as e:
        print("TypeError:", e)

## Why (read, not measured)

- Compiled path, `**` spread: `_try_lower_call_with_dict_spreads`
  (`mojo/backend_gimple/emit_calls.py:331`) copies the spread dict, pops each parameter's key by
  name, and its no-`**kwargs` arm says so itself (lines 608-613): "remaining spread keys / extra
  kwargs would be TypeError in Python. We can't easily detect unconsumed keys at compile time
  except by runtime check ... We'll leave _dvar possibly non-empty; ignore extras for now?" The
  EXPLICIT keyword case is refused at compile time (line 527), which is why the compiled engine is
  right on the first row and wrong on the second.
- Interpreter: both rows print `1`, so `myinterpreter`'s call binding ignores extra keywords in
  both spellings — a wider hole than the compiled path's.

## Expected

Both rows raise `TypeError: f() got an unexpected keyword argument 'zz'` in every engine — the
wording the compiled path already uses (`emit_calls.py:527`, `:722`, `:794`).

## Exact next step

1. Compiled path, `**` spread: after the by-name pops, when the callee has no `**kwargs` slot,
   emit a runtime check `mojo_dict_len(_dvar) != 0` and raise that `TypeError` with the leftover
   key when non-zero (dict key enumeration already exists; use the first leftover key).
2. Interpreter: find the keyword binding in `myinterpreter.py` and apply the same rule for the
   explicit spelling as well as `**`; reuse the existing message wording, do not add a second one.
3. Both changes are covered by the one test below, which must pass under all three engines.

## Done when

New test `test_dict_spread_unexpected_key.py`. It writes the two programs above and runs each
through `python3`, `python3 fire.py run` and `python3 fire.py --jit`; asserts every engine prints
`TypeError: f() got an unexpected keyword argument 'zz'` (exit 0), i.e. six agreeing outputs.

    python3 test_dict_spread_unexpected_key.py

## Notes

- Do not fold this into `GIR_selfhost_worklist-part2`'s parts: that bug is the self-hosted
  `object is not subscriptable` in `lower_call_args`'s pair path, a different failure with a
  different acceptance.
- `**kwargs` COLLECTION (`def f(**kw)`) is not this bug: an extra key there is legal. Check that
  the fix keys the refusal on "no `**kwargs` slot" and does not break collection.
- The `**d` order semantics (insertion order of the spread dict) are not part of this doc; measure
  them separately before touching the collection path.
