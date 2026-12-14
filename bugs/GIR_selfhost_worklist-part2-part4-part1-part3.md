# GIR selfhost worklist part 2 part 4 part 1 part 3: a spread key that collides with a positional or an explicit keyword

Split from `bugs/hard/GIR_selfhost_worklist-part2-part4-part1.md` (see its SPLIT line). That doc's
binder fills the contract "positional args and explicit kwargs first, then each unbound parameter
from the spread dict". It never asks what happens when the spread dict ALSO carries a name that is
already bound: the fill loop skips bound slots (`if bound[_i] is None`), so
- on a callee with no `**kwargs` slot the key survives in the copied dict and the leftover pass
  raises CPython's UNEXPECTED-keyword TypeError — the wrong error (the name IS a parameter);
- on a callee WITH a `**kwargs` slot the key is merged into `**kw` and the call runs silently with a
  duplicate binding (worst of the three); and
- the interpreter's explicit-keyword join (`myinterpreter.py:11480`) overwrites the spread's key, so
  `f(a=1, **{"a": 2})` prints `1` where CPython raises.

CPython raises in every one of these: `f() got multiple values for argument 'a'` when the first
binding was POSITIONAL, `f() got multiple values for keyword argument 'a'` when it was an explicit
keyword.

This part owns the collision rule. The parent hard doc already carries it as a known gap — "Explicit
`name=` against a `**` key is still not checked (both engines; not in this shape)",
`bugs/hard/GIR_selfhost_worklist-part2-part4.md` item 3 — so nothing here duplicates a filed fix. It
does not own a key repeated across two `**` spreads (already CPython-correct in both engines:
`test_interp_double_star_spread_binding.py`'s `duplicate_key_across_spreads`, and
`test_gir_selfhost_worklist_part2_part4.py`'s `duplicate_key_across_spreads`), and it does not own the
unexpected-key arm (it is a parameter name here, so it must NOT be reported as unexpected).

## Goal

Every shape below raises a `TypeError` whose message carries CPython's phrase, on BOTH engines
(`fire.py run` and `fire.py --jit`), with exit code 0 in the harness's try/except form:

    def f(a): return a
    f(a=1, **{"a": 2})                   # explicit keyword + spread: "multiple values for keyword argument 'a'"
    f(**{"a": 2}, a=1)                   # same, reversed source order: same phrase
    f(1, **{"a": 2})                     # positional + spread:        "multiple values for argument 'a'"
    def m(a, **kw): return a + len(kw)
    m(1, **{"a": 2})                     # positional + spread into a **kw callee: "multiple values for argument 'a'"

`str(e)` is compared by SUBSTRING (`"multiple values for keyword argument 'a'" in str(e)` /
`"multiple values for argument 'a'" in str(e)`), because CPython qualifies the first phrase with the
module and function name (`__main__.f()`) and this project does not reproduce that prefix; the
project's existing test for the two-spread case compares it the same way.

## Measured (2026-12-13, this worktree, before the fix)

Each program catches the TypeError and prints `<phrase> in str(e)`; CPython prints `True` for all
four.

| shape | CPython | `fire.py run` | `fire.py --jit` |
|---|---|---|---|
| `f(a=1, **{"a": 2})` | `True` | `1` (no error at all) | `False` ("unexpected keyword argument") |
| `f(**{"a": 2}, a=1)` | `True` | `1` (no error at all) | `False` ("unexpected keyword argument") |
| `f(1, **{"a": 2})` | `True` | `True` | `False` ("unexpected keyword argument") |
| `m(1, **{"a": 2})`, `def m(a, **kw)` | `True` | `True` | `2` (no error; key merged into `kw`) |

## Acceptance

- The four shapes print `TypeError: True` on CPython, `fire.py run` and `fire.py --jit`.
- The message is the right one for the binding kind: "keyword argument" for an explicit-keyword
  collision, "argument" for a positional one (both engines). The unexpected-keyword message must not
  be produced for a name that IS a parameter.
- The controls stay as they are: a key repeated across two spreads still raises (both engines), a
  spread key that names NO parameter still raises CPython's unexpected-keyword TypeError, and a
  call with no collision still binds and prints its value.
- Interpreter and compiled path change in the same commit: this is one rule for the two engines, not
  a compiled-only patch (the harness compares both against CPython on every shape).

## Done when

`test_dict_spread_duplicate_binding.py` (NEW; written by this part). It writes each program as both
`.py` and `.mojo`, runs CPython, `fire.py run` and `fire.py --jit` and requires all three stdout+rc
to agree, one line per program: the four Goal shapes plus three controls (two-spread duplicate,
unknown key, clean call).

    python3 test_dict_spread_duplicate_binding.py

Cheap enough for the fast tier: seven programs, ~10 s per `--jit` program (measured:
`test_dict_spread_unexpected_key.py`, two programs x three engines, 30 s), no `fire.py build`, no
`SELFHOST_OUT`.

## Notes

- Compiled path, fixed-parameter callee: the fill loop already visits every named parameter, so the
  check needs no key iteration — when `bound[_i] is not None`, test
  `mojo_dict_contains(_dvar, "<name>")` and raise; the emitter pair is `_emit_binding_type_error`
  (`emit_calls.py:18652`) with the phrase chosen by how the slot was bound. The key stays in the
  copied dict, so the leftover pass must not then also fire on it; the raise ends the block.
- Compiled path, `**kwargs` callee: the same check runs BEFORE the kwslot merge
  (`emit_calls.py:1016-1033`), so a colliding key raises instead of being merged. A key that names
  no parameter still merges (or raises, with no kwslot, at the leftover pass).
- Interpreter: the explicit-keyword loop merges with `kwargs.update({...})` right after the spread
  loop, so a collision silently replaces; check `k in kwargs` first and raise. The spread loop's
  own duplicate check (`myinterpreter.py:~11466`) already exists for key-vs-key.
- Track WHICH binding kind a slot got (positional vs explicit keyword) if the phrase is chosen from
  it; the binder builds `bound` from the positional list and `kw_pairs` before the fill, so the
  information is available at the fill site without a second scan.
- Declare the new test file in `test_suite.py`'s `UNREGISTERED` with its reason (a compiled-path
  `--jit` pin of the `**`-spread binder's collision rule, no gate bucket): `suite-self-test`'s
  estate check fails on an undeclared `test_*.py`.
