# CODEGEN: `list.count(<float>)` and `list.index(<float>)` truncate the needle to int64_t

Status: open. Found 2026-12-08 while fixing the same defect in `list.remove`
(`CODEGEN_list_remove_float_needle`, fixed: `mojo_list_remove_double`).

## What was run

    def f():
        d = [1, 2.5, 3]
        print(d.count(2.5))
        print(d.index(2.5))

- CPython: `1`, `1`.
- Compiled (`compile_to_gimple` -> `gcc -fgimple` -> run): `0`, `-1`.

## Mechanism (measured)

The emitted C passes the double needle straight into an `int64_t` parameter:

    _t13 = mojo_list_count_int (d, 2.5);
    _t20 = mojo_list_index_int (d, 2.5);

`count` and `index` in `mojo/backend_gimple/emit_methods.py` (the
`method == 'count'` and `method == 'index'` arms, near the
`mojo_list_count_int` / `mojo_list_index_int` calls) have no float arm.
`2.5` converts to `2`, which matches no slot, so the answers are wrong
silently (no exception to notice).

## Next step

1. Add `mojo_list_count_double(MojoList *l, double v)` and
   `mojo_list_index_double(MojoList *l, double v)` to
   `runtime/fire_runtime.c`, next to `mojo_list_count_int` and
   `mojo_list_index_int`. Both are the same loop as their `_int` twins over
   `_list_slot_equals_double` (already defined there; `mojo_list_remove_double`
   and `mojo_list_contains_mixed_double` use it). Declare them in
   `runtime/fire_runtime.h`, and add them to the `rt_sigs.py` and
   `gimple_codegen.py` signature tables beside `mojo_list_remove_double`.
2. In the `count` and `index` arms, route `is_double(at) or is_c_float(at)`
   needles to them, the same predicate the `remove` arm uses.
3. Quick test: add `count(2.5)` and `index(2.5)` cases (plus an integral
   `count(2.0)` over an int slot) to `test_container_membership.py`, CPython
   diffed, next to the `remove-float-needle` cases.
