# `enumerate(s.bytes(), start)` fails to compile: the `_SIterEnumPair` wrapper is never registered

Found 2026-12-16 while testing `CODEGEN_for_enumerate_single_target_binds_index`
(that fix is landed; this is an unrelated pre-existing gap in the same
enumerate area, hit only by the optional `start` argument over an in-TU bytes
iterator; the one-argument forms work).

Repro through `compile_mojo_to_gimple_exe` (run under
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`):

```python
s = 'ab'
for x in enumerate(s.bytes(), 2):
    print(x)
```

Compilation fails at gcc:

```
error: unknown type name '_SIterEnumPair'
implicit declaration of function '_alloc__SIterEnumPair'
```

The two-target form `for i, v in enumerate(s.bytes(), 2):` fails the same way
(the wrapper registration is independent of the loop target shape).

## Root

`mojo/backend_gimple/elab_intu.py`'s seed for the hand-built bytes enumerate
wrapper is gated on `len(args) == 1`:

```python
if (base == 'enumerate' and len(args) == 1
        and isinstance(args[0], CallExpr)
        and isinstance(args[0].func, MemberExpr)
        and getattr(args[0].func, 'member', None) in _SITER_METHODS):
    ...
    _siter_register(gen, '_SIterBytes')
    _siter_register(gen, '_SIterEnumPair')
```

So `enumerate(s.bytes(), 2)` does not register `_SIterBytes` / `_SIterEnumPair`
in that pass. The emit-side arm in `_gen_for_enumerate` (emit_loops.py) already
handles `start_val` and allocates the pair with it, and
`_alloc__SIterEnumPair(inner, start)` already takes the start value — only the
2-arg call's registration is missing.

## Next step

1. Broaden the seed gate to accept the optional second argument
   (`len(args) == 2`, with the same `args[0]` shape checks; keep rejecting
   other arities/inners loudly).
2. Quick test: add the single-target and two-target `enumerate(s.bytes(), 2)`
   repros to `test_gimple_enumerate_single_target.py` next to the existing
   `s.bytes()` case, exact stdout compare.
