# CODEGEN: two bounded-memory cases exceed their RSS limit (pre-existing)

Found 2026-12-09 while running the full `test_gimple_runner.py` against the
fieldless-struct user-`__repr__` fix (`struct_has_user_repr`).

## Repro

    python3 tools/memslot.py --gb 8 --minutes 60 --label x -- python3 test_gimple_runner.py

Both cases are `test_gimple_bounded_memory(...)` calls inside the top-level
`main()` of `test_gimple_runner.py` (lines ~6439 and ~7643). Full-file output
(the two lines below are the only FAIL lines in a 753-pass run):

    FAIL  gimple_loop_scoped_containers_freed_on_exception_unwind: stdout '15300000\n' (want '15300000\n'), peak RSS 48-51 MB (limit 40)
    FAIL  gimple_char_concat_never_frees_shared_character: stdout '100000\n(x[x{}x]) tokens\nacac\n' (want '100000\n(x[x{}x]) tokens\nacac\n'), peak RSS 155.4 MB (limit 60)

Stdout is correct in both. The failure is RSS only.

These fail identically on a clean checkout of `HEAD` (before the
fieldless-struct repr change), so they are not caused by that change.

## Expected

Each program's peak RSS stays under its `limit_mb` (40 and 60 MB). A leak in a
loop shows up as RSS proportional to the iteration count.

## Where to look

- `test_gimple_bounded_memory` at `test_gimple_runner.py:464`.
- Whether the first case leaks a container on exception unwind (its name says
  so) or the RSS limit is simply too tight for the measured baseline. Check
  the per-iteration growth before deciding which; a slope with the iteration
  count is a leak, a flat ~50 MB offset is a limit that is too small.
- The second case (`char` concat, "never frees shared character") is 155 MB
  against a 60 MB limit, a larger gap that looks like a real leak in string
  concatenation.

## Next step

1. Run each program with the iteration count halved and doubled and record
   peak RSS. If RSS scales with iterations, it is a leak: find the allocation
   that is not released in the loop body (the case's name names the
   suspected path) and fix it in codegen or the runtime.
2. If RSS is flat, the limit is wrong; raise it with a measured baseline and
   a comment, and do not special-case the input.
