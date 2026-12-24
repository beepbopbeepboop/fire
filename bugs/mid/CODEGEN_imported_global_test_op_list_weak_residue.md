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

## Status (2026-12-23): `List` residue fixed; `op` residue remains

**Landed.** `_drop_unreferenced_unimpl_stubs` (`mojo/backend_gimple/module_gen.py`)
scanned a `/* ... */` comment's prose as if it were code, so the codegen's own
comment `broke every cold-CAS-cache stdlib build via List[T].extend` kept the
`List` weak stub. The reference scan now reads the parts with comment bodies
blanked (`_strip_c_comments_by_part`). Parts are fragments of the emitted text, and
a comment's `/*` and `*/` can fall in different parts, so the stripping runs over
the joined text and keeps each comment's separators. A `/*` inside a string
literal is not an opener. Regression tests: `test_weak_stub_drop.py`
(`test_a_name_only_in_a_comment_does_not_keep_a_stub`,
`test_a_comment_split_across_parts_does_not_keep_a_stub`,
`test_a_name_in_a_string_literal_after_comment_marker_still_keeps`); the first
two fail before the change.

**Still red: `op`.** `test_imported_global_stub.py` now reports only the two `op`
stubs. The consumer fixture's `def pick(op)` emits `char * types_pick_d719e0 (char * op)`
and a body use `mojo_dict_get_str (_t1, op)`. Those are the function's own
parameter, which shadows the global `op` stub for its whole body, but the
identifier scan cannot tell a parameter from a reference, so the stub is kept.
That keep is by design (the scan errs toward keeping), so it is an over-keep, not a
correctness bug, and it costs the bytes of two stubs in one TU.

**Next step.** A text-level rule is not sound here: parts are not always a single
function (a part can hold a whole module), so "the signature declares `op`" does
not prove every bare `op` in the part is shadowed. The sound fix needs the codegen
to record which util-table names it actually emits a reference to (a call, or a
`(void *)NAME` function value), and `_drop_unreferenced_unimpl_stubs` to consult
that record instead of scanning identifiers. Starting points: `_util_pairs` and
`_util_stubs` in `module_gen.py` (near `_skip_util`), and the `_funcptr_builtins_needed`
mechanism. Once that lands, the fixture's `op` stub drops and this doc's test
passes with no change to the test; then `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet`.
