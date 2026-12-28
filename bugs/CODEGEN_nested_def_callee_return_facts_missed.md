# CODEGEN: a nested-def callee's return facts never reach its call site

Found 2026-12-28 while fixing the None-or-int-return gap of the self-host
dump-match work's compiled-path gaps (a returned integer 0 read as None).
The named-callee shapes are fixed; the NESTED-def shape is broken identically
before and after that fix, so it is this doc's, not a remainder of the fix.

## What was run

```python
def main():
    def pick_none_or_int(n):
        if n:
            return None
        return 0

    w = pick_none_or_int(1)
    print(9 if w is None else 8)   # CPython: 9
    z = pick_none_or_int(0)
    print(9 if z is None else 8)   # CPython: 8

main()
```

Compiled through the GIMPLE backend (and identical on a clean HEAD snapshot —
pre-existing, not a regression of the item-5 fix):

    compiled: 8 / 9      CPython: 9 / 8

BOTH directions wrong: the None box reads as "not None" (the generic
`v == mojo_box_word(mojo_box_none())` arm, i.e. `== 0`, box != 0) and the
integer 0 reads as None (`== 0`). The maybe-none marking and the plain-int
proof both miss the call entirely.

## Why

Three name-keyed channels disagree about what a nested def is called:

* the return-site recorder (`emit_stmts.py`'s `_ret_boxed_word_funcs` /
  `_ret_maybe_none_flagged_word_funcs` adds) keys `gen.current_func_name` —
  inside a lifted nested def that is the LIFTED symbol name, not the source
  name the caller writes;
* the call site consults those sets by `fname_raw` — the LOCAL name
  (`pick_none_or_int`);
* `_root_function_def` (the plain-int proof's callee lookup,
  `emit_calls.py`) scans `_current_module_stmts` — TOP-LEVEL statements only —
  so a nested def is invisible to it even by the local name.

The call itself resolves (the program gets values), so the call path maps
local -> lifted somewhere; the FACTS channels do not share that mapping.

## Expected

CPython's answers (9 / 8), by whichever channel carries the facts: the
call site of a nested def must consult the same per-callee records the
top-level call site does.

## Exact next step

1. Find where the nested-def CALL resolves its symbol (the closure-call path
   in `emit_calls.py` around `gen._closure_envs[fname_raw]` /
   `_all_closures[...].lifted_name` — the same mapping
   `_lower_re_sub_callback`'s old closure branch used).
2. At every per-callee FACTS consultation in `_lower_named_call` (and the
   closure-call path if it bypasses it — `_ret_boxed_word_funcs`,
   `_ret_maybe_none_flagged_word_funcs`, `_ret_refs_names`,
   `_return_slot_types`, `_callee_returns_plain_int`), resolve the local name
   to the lifted name when the callee is a nested def of the enclosing
   function, and consult BOTH keys (the recorder may have keyed either,
   depending on which pass lowered the body).
3. Extend `_root_function_def`'s scan (or give `_callee_returns_plain_int` a
   nested-def lookup) so the body proof can see nested defs: the lifted
   ClosureInfo (`_all_closures[outer][name].inner_def`) carries the FunctionDef.
4. Test: the program above plus the int-only nested shape
   (`def pick(n): if n > 0: return 0; return 1` nested, `v = pick(1)`,
   `v is None` -> False), each compared with CPython; pin as a
   `tools/ratchet_cases/` program.

One doc per bug: this is the nested-def channel gap, separate from item 5's
named-callee fix (landed) and from the indirect-call (function VALUE) shape,
which has no callee name at all and is the same family's harder end — a
function value's facts would have to travel with the value, not the name.