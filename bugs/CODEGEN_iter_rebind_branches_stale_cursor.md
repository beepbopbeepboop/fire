# An iterator name rebound by a different `iter(...)` in a sibling branch keeps the stale cursor

Found 2026-12-16 while probing the return-type fix for
`CODEGEN_next_bool_function_return_loses_kind` (landed: the estimator now
answers a single `it = iter(<list>)` cursor's element type for `next()`).
That fix deliberately answers NOTHING when the function has two bindings
that disagree (`it = iter([False, True])` then `it = iter([1, 2])`), because
the failure underneath it is not the estimate — it is the lowering. The
disagreeing shape, written as sibling branches:

```python
def g(c):
    if c:
        it = iter([False, True])
    else:
        it = iter([1, 2])
    return next(it)
print(g(True))
print(g(False))
```

Expected (CPython AND `python3 fire.py run`, both measured): `False` then
`1`, exit 0. Compiled via `compile_mojo_to_gimple_exe`: prints `0` and the
binary exits 1 — the second call reads the else branch's value through the
THEN branch's cursor and crashes.

Why (from the generated C of the doc's program): the then branch claims the
cursor binding (`emit_stmts._try_bind_iter_cursor`): `it = <bool list>`,
cursor temp `_t7 = 0`, `full = mojo_list_len(<bool list>)`. The else branch's
`it = iter([1, 2])` hits the same function's rebind gate —
`_rebind and itc.has_cursor(...)` returns False (emit_stmts.py, the
`_rebind = name in gen.var_types` / `if _rebind and itc.has_cursor(...):
return False` pair at the top of `_try_bind_iter_cursor`) — so it falls to
the struct-protocol path instead and assigns `it = (MojoList *)<_ListIter
struct *>` (a `_ListIter_..._Int_...` object, not a `MojoList *`). The
merged `next(it)` after the branches still uses the THEN branch's cursor
temps and the THEN branch's element kind: `mojo_list_get_int (it, _t7)`
reads the else branch's struct pointer as if it were a list (garbage word,
then the crash), and `(_Bool)` on that word widens into the `int64_t`
return slot — so `g(True)` prints `0` for `False` even before the else
branch is involved.

The rebind gate is not wrong for the shape it was written for (`items =
iter(items)` re-cursored over the SAME container must not rewind — see the
comment above the gate), but it silently accepts a rebind to a DIFFERENT
container and leaves the registry describing the old one.

## Next step

1. Decide between the two honest outcomes for a cursor name that a sibling
   branch rebinds to a different container, and land one:
   a. REFUSE (the tree's established pattern — see the
      `cannot compile module: list iterator ... is passed to a function`
      RuntimeError a few lines below the gate in `_try_bind_iter_cursor`):
      detect the conflicting rebind statically (a second `name = iter(...)`
      binding whose source is a plain container while the name already has
      a cursor record) and raise the module-level refusal, so the module
      falls back to source — the interpreter runs the program correctly,
      so the fallback is correct behavior, while today's output is a wrong
      value plus a crash.
   b. REBIND properly: replace the cursor record (same container local,
      cursor temp reset per branch, `full` re-read per branch). Harder than
      it looks: the element READ is decided by the binding branch's kind
      (`(_Bool)` vs plain int, `read_at`'s suffix), and one merged read
      cannot carry two kinds — the record would need a kind-unifying read
      (the boxed/word path) or a per-branch read merged into one result
      temp. Measure what `test/iter/test_ref_iteration.mojo`'s struct-
      protocol path already does for a moved iterator before choosing.
2. Quick test: the program above through `compile_mojo_to_gimple_exe`,
   exact stdout `False\n1\n` and exit 0 (outcome a turns this into a
   source-fallback diagnostic instead — pin the refusal text the same way
   `test_next_over_a_plain_list_still_refuses_without_iter` pins its own).
