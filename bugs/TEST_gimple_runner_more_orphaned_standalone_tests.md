# TEST: eleven more zero-argument standalone `test_*` functions in `test_gimple_runner.py` are never invoked

Found 2026-12-25 while fixing `TEST_dict_subclass_standalone_tests_never_invoked.md`
(which wired the three dict-subclass standalone tests and added the AST pin
`test_dict_subclass_standalone_tests_are_invoked_by_the_driver`).

An AST scan of `test_gimple_runner.py` (all top-level `def test_*` with no
parameters, minus the helper `test_gimple_diagnostic(name, ...)`) finds these
eleven functions that are neither called from `main()`'s `_late` tuple nor
from the `if __name__ == '__main__':` driver block, and have no other reference
anywhere in the tree:

- `test_module_class_attr_call_value_regression` (added 13d52e192)
- `test_none_held_beside_an_unproven_binding_is_a_needle_by_value` (35fa29817)
- `test_struct_init_zeroes_storage_before_setting_type_id` (3f0b2dc3a)
- `test_dict_equality_by_value_for_integer_keys` (cd7e6edd0)
- `test_gimple_range_bignum_for_loop_is_lazy` (3907b1e07)
- `test_struct_repr_fresh_string_is_not_leaked_per_element` (5db17a6c7)
- `test_struct_repr_fresh_single_value_not_leaked` (1b050cd7b)
- `test_struct_field_dump_fresh_repr_field_not_leaked` (df6c9d292)
- `test_struct_str_and_repr_of_fresh_repr_not_leaked` (df6c9d292)
- `test_struct_repr_mixed_return_shapes_matches_cpython` (5db17a6c7)
- `test_gimple_bytes_set_element_repr_matches_cpython` (accad3ff6)

Most were added by commits that also deleted their bug doc; the regression
pins they added never ran, so they provide no coverage to the gimplerunner job.

## What I ran / saw / expected

Scope note: the dict-subclass fix only wired the three dict-subclass tests
named in its doc. These eleven are separate commits/functions and were left
alone to keep that change focused.

Determined by parsing `test_gimple_runner.py` with `ast` and collecting every
`ast.Name` load in the module: none of the eleven names occurs outside its own
`def` line (a source grep for each name across the tree likewise finds only
the definition). Expected: every zero-argument top-level `test_*` function is
referenced by the driver, as the file's own convention requires.

## Next step

1. Run each function directly first (via `import test_gimple_runner as t; t.<name>()`)
   to see whether any of the dormant pins is red; if one is red, file the codegen
   bug it exposes rather than wiring a red case blindly.
2. For each passing function, add the matching try/except invocation to the
   `if __name__ == '__main__':` block immediately before `main()` (or append it
   to `main()`'s `_late` tuple), following the dict-subclass calls there.
3. Generalize the AST pin to all zero-argument standalone tests (excluding
   helpers like `test_gimple_diagnostic`) so a new orphan fails the test rather
   than silently adding dead coverage.
