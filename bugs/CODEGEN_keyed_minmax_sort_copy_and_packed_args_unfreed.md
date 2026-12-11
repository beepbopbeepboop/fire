# Keyed `min`/`max` leaks the sort's result copy and the packed-argument list

Found while landing gate-native-dumpfull part 9 (keys list and fresh operand of keyed min/max are now freed).

## What is still unfreed

Measured with `gimple_codegen.compile_to_gimple(src, do_imports=False)` on
`def k(v: int) -> int: return -v` / `def f() -> int: return max([3, 1, 2], key=k)`:

    _t19 = mojo_sorted_by_keys (_t1, _t10, 1);   # _t19: the sorted COPY, never freed
    mojo_list_free (_t10);                       # keys list: freed (part 9)
    mojo_list_free (_t1);                        # display operand: freed (part 9)

1. **The sort result `srt`** in `emit_calls._lower_minmax_keyed` is a fresh `mojo_list_copy` that is read
   once (`mojo_list_get_int` / `_boxed` / `_double`) and dropped. It leaks on every evaluation.
2. **The packed-argument list** `_lst` in the multi-argument form `min(a, b, key=f)` is built by
   `mojo_list_new` + `_append_vararg_element` and is never freed.

## Next step

- For (1): free `srt` after the last read of its element. The reads are in three arms (default, packed, plain):
  free once at the join point (`bb_after`) rather than per arm. Guard it the way `_free_fresh_minmax_operand`
  does: a winner that is a pointer into an owned-strings list must not be dangled, so an int/double element
  list only, or an explicit owned-strings-aware read first.
- For (2): the packed list's slots can be boxed words holding str pointers the winner returns, so free the
  shell only after the winner word has been copied out, and only when no slot is a str box.
- Test: next to `test_keyed_max_runtime_answer_matches_cpython_over_a_loop` in
  `test_minmax_frees_fresh_operand.py`, assert the `mojo_sorted_by_keys` result temp is freed once after the
  final read.
