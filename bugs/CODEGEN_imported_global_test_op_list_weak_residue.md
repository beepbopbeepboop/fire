# TEST: `test_imported_global_has_no_function_stub` is red on HEAD: the `op` and `List` util-table weak stubs are "residue"

**Area:** `test_imported_global_stub.py::test_imported_global_has_no_function_stub`
versus the `_util_pairs` preamble in `mojo/backend_gimple/module_gen.py`.

## What was run

    python3 test_imported_global_stub.py

on a clean checkout of HEAD (`git worktree add --detach`, the same test
function) fails identically:

    AssertionError: __attribute__((weak)) int64_t op() { mojo_print ((char *)"op: unavailable in compiled mode"); return (int64_t)0; }

The compiled C for the consumer fixture also carries
`__attribute__((weak)) int64_t op(...)` and
`__attribute__((weak)) int64_t List()` / `List(...)` (5 "unavailable" lines in
total). The test's `_residue_lines` helper excludes only the `sort` stub, so
it counts these as imported-symbol residue.

## What was expected

The test's premise: the util table's weak stubs are the documented
`sort`-only exception, and nothing else in the consumer carries the marker.
`op` and `List` are `_util_pairs` rows (`('op', 'int64_t op(...);')`,
`('List', 'int64_t List(...);')`), emitted into every TU and not dropped by
`_drop_unreferenced_unimpl_stubs` for this fixture.

## Why it is not the libc fix

`op`/`List` are not in `gimple_codegen._LIBC_DECLARED`, so the libc
declaration-only change (`_gmh_libc_declaration`) does not touch them. The
failure is the same on HEAD before that change.

## Exact next step

Decide which is wrong, the test or the table:

1. If the `sort`-only exception was meant to cover the whole predeclared
   table, extend `_residue_lines` to the `_util_pairs` names that the fixture
   does not call (and say so in the docstring); or
2. If `op`/`List` should not be emitted into a TU that never calls them,
   prune them the way `_drop_unreferenced_unimpl_stubs` prunes the weak
   definitions it already knows, keyed on the same
   `_weak_unavailable_stub_name` test.

Check which one with `git log -S"('op', 'int64_t op(...);')" -- mojo/backend_gimple/module_gen.py`
to see when the row was added and whether the test predates it.
