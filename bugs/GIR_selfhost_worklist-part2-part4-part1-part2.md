# GIR selfhost worklist part 2 part 4 part 1 part 2: a `**dict` spread into a NESTED function binds by name

Split from `bugs/hard/GIR_selfhost_worklist-part2-part4-part1.md` (see its SPLIT line). That doc's
binder, `_try_lower_call_with_dict_spreads`, is only reached from `_lower_named_call`. A call to a
nested (`def`-inside-`def`) function never gets there: `_lower_named_call` hands it to
`gen._lower_closure_call` at `emit_calls.py:8957`, and `_lower_closure_call` (`emit_calls.py:13262`)
builds its arguments with `arg_pairs = [gen.lower_expr(a) for a in node.args]`. The `**` argument is
a `UnaryOp(op='**')` node in that list, so it lowers to the spread dict itself and lands in
parameter 0; the rest of the parameters get their declared defaults / the null word. CPython binds
it by name, as it does for a top-level callee.

The parent doc measured this same shape ("prints a heap address where CPython prints `1|3`") and
deferred it as a separate path. This part owns it. It does not own the sibling-closure path
(`_lower_outer_closure_call`, a call from inside one lifted closure to another) unless the same
helper covers both for free — record in the Status which of the two the fix covers.

## Goal

A `**dict` spread into a nested function binds by name and matches CPython, in all of:

    # spread only
    def outer():
        def inner(a, b): return a + b
        d = {"a": 1, "b": 2}
        return inner(**d)                    # CPython: 3
    print(outer())

    # positional beside the spread, with a default on the rest
    def outer():
        def inner(a, b, c=10): return a + b + c
        return inner(1, **{"b": 2})           # CPython: 13
    print(outer())

    # the closure captures an enclosing local: the env argument must still lead the call
    def outer():
        k = 100
        def inner(a, b): return a + b + k
        return inner(**{"a": 1, "b": 2})      # CPython: 103
    print(outer())

    # a `**kwargs` slot on the nested callee
    def outer():
        def inner(a, **kw): return a + len(kw)
        return inner(**{"a": 1, "z": 9})      # CPython: 2
    print(outer())

## Measured (2026-12-13, this worktree, before the fix)

`python3 fire.py run` equals CPython on all four; `python3 fire.py --jit` prints a heap address and
exits 0 (garbage, not a crash), e.g.:

| shape | CPython | `fire.py run` | `fire.py --jit` |
|---|---|---|---|
| spread only | `3` | `3` | `4326582768` |
| positional + spread | `13` | `13` | `4382484523` |
| capturing closure | `103` | `103` | `4379437652` |
| nested `**kw` slot | `2` | `2` | `4373998064` |

The lowered call is visible in `fire.py --dump-full` (spread-only shape): `_t8 = d; _t9 = (void *)_t8;
_t7 = (int64_t)_t9; _t10 = (int64_t)0; _t6 = da_p_outer_inner (_t7, _t10);` — the dict pointer as
parameter `a`, a zero for `b`, and NO binder marker (`mojo_dict_contains` / `mojo_dict_pop_*` absent
from the dump).

## Acceptance

- All four Goal shapes print exactly CPython's line through `fire.py --jit`, exit 0.
- `fire.py run` stays identical for them, and for a nested call with ordinary keyword arguments or a
  `*` spread (`inner(1, b=2)` / `inner(*xs, b=2)`): the existing `_bind_closure_kwargs` and
  `_pack_closure_star_slots` behaviour must not change.
- A capturing nested closure still receives its env argument first (the fourth Goal shape and a
  capturing control both pass), i.e. the env prepend stays AFTER the closure's own parameters are
  bound.
- The fix lives in the closure call path; `_try_lower_call_with_dict_spreads`'s own binding rules
  (and the `_kwp` fallback, `GIR_selfhost_worklist-part2-part4-part3.md`) are not edited.

## Done when

`test_dict_spread_nested_closure.py` (NEW; written by this part). It writes each program as both
`.py` and `.mojo`, runs CPython, `fire.py run` and `fire.py --jit`, and requires all three stdout+rc
to agree, one line per program: the four Goal shapes plus the two controls (`inner(1, b=2)` and
`inner(*xs, b=2)`).

    python3 test_dict_spread_nested_closure.py

Cheap enough for the fast tier: six programs, ~10 s per `--jit` program (measured: the family's
`test_dict_spread_unexpected_key.py`, two programs x three engines, 30 s), no `fire.py build`, no
`SELFHOST_OUT`.

## Notes

- `_lower_closure_call` already has the metadata the binder needs: `_ci_here` is the registered
  `ClosureInfo` (its `inner_def`), `_closure_param_names(ci)` gives the callee's parameter names in
  declaration order, and the lifted function's C slots are in `gen.func_param_types[lifted]` with
  defaults in `_func_param_defaults[lifted]`. Call
  `_try_lower_call_with_dict_spreads(gen, node, lifted, fname_raw, slots, defaults, names,
  kwslot=…, kwonly=…, star_slot=…)` (signature at `emit_calls.py:456`) and, when it returns a list,
  use it as `arg_pairs`; prepend the env AFTER that, exactly as the current code does. When it
  returns `None`, fall through to today's lowering — the binder already declines the shapes it
  cannot prove (no static `*` arity, unknown names), and a decline must keep compiling, not crash
  with a "missing argument" for the dict pointer.
- Do not "fix" this by teaching `lower_expr` to skip `UnaryOp('**')`: the closure path needs a full
  by-name bind (defaults, keyword-only, conflict checking), which is the binder, not a skipped
  argument.
- `_lower_outer_closure_call` builds a sibling closure's arguments the same way. If the shared
  helper makes covering it a one-line addition, do it in the same commit and say so; otherwise leave
  it and record it as the next step in this doc's Status (`bugs/` is a queue: do not silently leave
  a second, unfiled version of this defect).
- Declare the new test file in `test_suite.py`'s `UNREGISTERED` with its reason (a compiled-path
  `--jit` pin of the closure `**`-spread path, no gate bucket): `suite-self-test`'s estate check
  fails on an undeclared `test_*.py`.
