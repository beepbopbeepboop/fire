# CODEGEN: `frozendict.fromkeys` on an integer key segfaults (compiled path)

## Measured (2026-12-29)

Ran on the merged tree; the failing path does not call `dict.popitem()` or
`dict.items()`, so it is independent of the popitem landing:

    python3 tools/memslot.py --gb 8 --label frozendict -- python3 test_regress_gimple_frozendict.py

Saw three of the file's cases crash the compiled binary with exit 139
(SIGSEGV), while the same source passes CPython:

- `gimple_frozendict_fromkeys`: prints the first two results, then crashes
  before printing the int-keyed `frozendict.fromkeys([1, 2], 7)` result.
- `gimple_frozendict_fromkeys_iterables`: crashes with no output at all.
- `gimple_frozendict_fromkeys_callable_value`: crashes with no output at all.

Expected: all three match CPython (see the expected stdout in the test).

## Next step

Run `test_regress_gimple_frozendict.py` after a single-case reduction of
`frozendict.fromkeys([1, 2], 7)` to find which compiled lowering/runtime
spelling of int-keyed frozendict construction or printing dereferences the
bad word. The branch's `mojo_dict_popitem` change only calls the shared
`_dict_items_pair` helper, not this path, so this is pre-existing on master.

## Test

The three named cases in `test_regress_gimple_frozendict.py`.
