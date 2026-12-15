# SUITE: runtime/fire_repr_printable.inc is in no registered job's `extra` list

Found 2026-12-14 while landing the part5 printable-repr rescue (the commit that adds
`runtime/fire_repr_printable.inc`, textually `#include`d by `runtime/fire_runtime.c`).

## What was run

Read the `tools/suite.py` registry. The sibling textually-included runtime files
`fire_gc.inc` and `fire_re_engine.inc` are named in the `extra` lists of the jobs that
compile the runtime and whose result depends on them (`runtimere`, `globcompiled`,
`runtime-fp16-param-x86_64` -- the last names `fire_alloc_census.h`, `fire_gc.inc` and
`fire_re_engine.inc`). The new `fire_repr_printable.inc` (`mojo_cp_is_printable`, consumed
by `mojo_repr_str`) is named in no job's `extra` list.

## Why it matters

`checked_run` replays a recorded PASS when none of the test's `extra` files changed. A
future regeneration of the printable table (a Unicode-version bump of the host's
`unicodedata`, the workflow `tools/gen_repr_printable.py` is designed for) changes only
`runtime/fire_repr_printable.inc`: a job that compiles the runtime but does not name the
`.inc` would replay a stale PASS -- the silent-replay class `cas.py`'s own comment warns
about ("a cache that cannot see an input will confidently serve the wrong binary"). For a compile-coverage job like `runtime-fp16-param-x86_64` the replay
would also miss a `.inc` that no longer compiles.

The landing itself is not exposed: it changes `fire_runtime.c`, so every job naming
`RUNTIME_SRC` is invalidated once, and the two content-addressing layers see the `.inc`
(`cas._RUNTIME_SOURCES` gained it in the landing commit; `build_stdlib_dylib._runtime_tree_digest`
walks all of `runtime/`). The gap is narrow -- only a future `.inc`-only edit -- but that
is exactly the edit the generator invites.

## Done when

`test_suite.py::test_runtime_jobs_hash_textual_includes` passes (run by the
`suite-self-test` job, `python3 test_suite.py`): every registered spec that
keys `runtime/fire_runtime.c` in `extra` or artifact `inputs` names the full
local `#include "..."` closure, `runtime/fire_repr_printable.inc` included.
Delete this doc in the same commit as the fix.

## Next step

Registry owner, per the `fire_re_engine.inc` precedent: either add
`'runtime/fire_repr_printable.inc'` to the `extra` list of the jobs that compile the
runtime (at minimum `runtime-fp16-param-x86_64`, which already names the sibling `.inc`
files, plus any others the owner considers repr-dependent), or record why cas-level
coverage is deemed sufficient. Filed, not fixed: the landing task was barred from editing
`tools/suite.py` (task rule 7).
