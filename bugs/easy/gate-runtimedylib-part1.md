# Gate: re-enable `runtimedylib` and delete its stale gate doc

**Area:** gate registration / dead bug doc for the `runtimedylib` job.
Split from `bugs/hard/gate-runtimedylib.md` (hard — no slot: opus).

## Goal

The `runtimedylib` failure recorded at gate `288caa85c6` no longer exists on
current master. `46f5d4e359` ("Fix generic instantiation in stdlib dylib
build") had folded the optional runtime units (`fire_cuda.c`,
`fire_ncurses.c`, `fire_zlib.c`, `fire_python.c`) and `mojo_weak_stubs.c`
into `_RUNTIME_UNITS`, so every dylib build failed on a CUDA-less macOS host
at `cuda.h: No such file or directory`. `6a7703f4a` ("fix: stdlib dylib
builds again on a CUDA-less machine; linked-list-dunder-reversed green")
removed them from the unconditional unit list and added the pin
`test_optional_runtime_units_stay_out_of_the_dylib_unit_list` to
`test_runtime_dylib.py`.

On master at 2026-12-24 the job's own test is green: run under
`tools/memslot.py --gb 8`, `python3 test_runtime_dylib.py` reports
`155 passed, 0 failed, 155 checks`, exit 0 (peak 2.6 GB, under the 4 GB
`tiny` class). What keeps the job red-to-the-gate is purely the stale
registration and doc:

- `tools/suite.py:3479-3482` still passes
  `disabled='bugs/hard/gate-runtimedylib.md'` to the `runtimedylib` test.
- `bugs/hard/gate-runtimedylib.md` still exists (the `disabled=` switch).
- `bugs/hard/README.md:33` still indexes the dead doc.

Remove the `disabled=` argument, delete the original doc, and drop its
`bugs/hard/README.md` row in the same commit. Then clean any citations of
the deleted path (`python3 tools/dangling_doc_refs.py --ratchet`), as the
doc-deletion policy requires.

Do not change `test_runtime_dylib.py` or the runtime units; the underlying
defect is already fixed. If the test unexpectedly turns red on the day of
the work, stop and describe the failing check in the commit/status instead
of re-silencing the job.

## Acceptance

- `tools/suite.py`'s `runtimedylib` registration has no `disabled=` marker.
- `python3 tools/suite.py --dry-run runtimedylib` schedules the job (no
  `DISABLED: not run` line).
- `bugs/hard/gate-runtimedylib.md` is deleted in the same commit.
- `bugs/hard/README.md` no longer lists `gate-runtimedylib.md`.
- `python3 tools/dangling_doc_refs.py --ratchet` passes with any remaining
  citations of the deleted doc rewritten or removed.

## Done when

Run the job's own quick test (under `tools/memslot.py --gb 8`):

    python3 tools/memslot.py --gb 8 --label runtime-dylib -- python3 test_runtime_dylib.py

and confirm it exits 0 with `155 passed, 0 failed, 155 checks`; the
registration check `python3 tools/suite.py --dry-run runtimedylib` shows the
job scheduled rather than DISABLED.
