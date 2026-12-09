# CODEGEN: `list.remove(<float>)` on a list raises ValueError when CPython removes the element

Status: open. Found 2026-12-08 while writing the subscript-after-mutation
regression test (`test_container_subscript_static_kinds.py`, case
`remove_mixed` was first written with a float needle and failed; it was
changed to an int needle, so this doc is the record of the float case).

## What was run

    def f():
        c = [1, 2.5, 3]
        c.remove(2.5)
        print(c[1])

- CPython: removes `2.5`, prints `3`.
- Compiled (`compile_to_gimple` -> `gcc -fgimple` -> run): exits 1 with
  `Unhandled exception: ValueError: list.remove(x): x not in list`, raised
  from `mojo_list_remove_int`.

Pre-existing: this path is untouched by the subscript fix.

## Where it goes wrong (hypothesis, not yet measured)

`mojo/backend_gimple/emit_methods.py` (the `method == 'remove'` arm, ~8480)
routes a needle whose static type is `double` to
`mojo_list_remove_int`, passing it as `(at, av)`. `mojo_list_remove_int`
takes an `int64_t`, so the double needle is most likely converted to an
integer by the argument coercion (`2.5` -> `2`) before the scan. The scan
then finds no slot equal to `2`, which matches the ValueError.

The same arm sends a float needle that matches a slot holding the double's
bits nowhere else: a double needle needs a `mojo_list_remove_double`-style
(or kind-aware) helper that compares in the double domain, the way
`mojo_list_index_value`'s callers already distinguish slot kinds.

## Next step

1. Confirm the mechanism: emit the C for the `c.remove(2.5)` shape
   (`compile_to_gimple`) and check the argument passed to
   `mojo_list_remove_int` (is it `(int64_t) 2.5` or the double's bits?).
2. Fix at the emit site: route a `double` needle to a remove that compares
   each slot in its own kind (`_list_slot_equals_*`, as `index`/`count`
   already do for `mojo_list_index_value`), and add a runtime helper only if
   no existing one compares in the double domain.
3. Quick test: a `test_container_*.py` case (CPython-diffed, like
   `test_container_subscript_static_kinds.py`) with `c.remove(2.5)` and a
   read after it.
