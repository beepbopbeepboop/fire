# Three pins in test_codegen_erased_container_values.py are red on master

Found while verifying the SIMD part-3 rescue (2026-12-08). Not fixed here: the
part-3 pin (`test_simd_value_across_return_keeps_float_ctype`) passes on
master, so that rescue is a no-op.

## What was run

    python3 -m pytest -v test_codegen_erased_container_values.py   # on master 5d7bf71c1

    PASSED  test_p3_comptime_dtype_resolves_in_all_type_positions
    PASSED  test_simd_value_across_return_keeps_float_ctype
    FAILED  test_p1_alias_expands_in_annotations
    FAILED  test_p2_alias_ctor_expands_callee
    FAILED  test_ctor_dtype_spelling_simd_scalar_name_keeps_float_ctype

## What is seen

All three fail on an INTEGER-dtype assertion, not on the float ones they also
make:

- `test_p1_alias_expands_in_annotations` (line ~69): the integer alias
  `p1_alias_gi` is emitted as `int32_t p1_alias_gi_9dff03 (int32_t x)`; the
  pin requires a `int64_t` signature.
- `test_p2_alias_ctor_expands_callee` (line ~107): `p2_alias_ctor_mk_int` has
  `int32_t _t1; ... int64_t` returns, and its local is `int32_t v;`; the pin
  requires `int64_t v;`.
- `test_ctor_dtype_spelling_simd_scalar_name_keeps_float_ctype` (line 197):
  `ctor_dtype_spelling_i32`'s local is `int32_t i;`; the pin requires
  `int64_t i;`.

The float-side assertions in the same three tests pass on master.

## What is expected

Either the pins are stale and should assert the now-typed integer local
(`int32_t`, matching `SIMD[Int32, 4]`), or the integer-dtype locals regressed
and should be `int64_t` again. The commit that retired the parent doc
(b2ef851b2) claims "all tests passed" on its tree; master has since changed
the integer-dtype path, so that claim no longer holds.

## Next step

1. `git log -L` / `git log --oneline -- test_codegen_erased_container_values.py`
   to find the commit that changed integer-local emission for `SIMD[Int32, N]`
   and `Int32` aliases.
2. Decide which answer is correct for an Int32 SIMD local. The `int32_t` local
   is the faithful type; if so, update the three integer assertions to
   `int32_t` and keep the `int64_t` word only where the return signature
   really is int64.
3. Re-run the file; all five tests must pass.
