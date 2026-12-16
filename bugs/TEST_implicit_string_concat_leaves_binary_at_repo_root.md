# test_implicit_string_concat.py leaves the built binary at the repo root

**Area:** test hygiene. Found 2026-12-16 while re-enabling the suite job
`implicit-string-concat` (its gate red at 3f584118 turned out to be an
external CAS store swap mid-run — the fix commit is ec39e5bcd, which deleted
the job's gate doc and re-enabled it). The job now runs on every gate, so
this leak now happens on every gate run.

## What I ran

    python3 tools/memslot.py --gb 8 --label isc-alone -- python3 test_implicit_string_concat.py

from the worktree root. The test passed — and left an untracked executable
behind:

    tmpihibja87   Mach-O 64-bit executable arm64, 54 KB, mode 755

## What I saw

Mechanism: the test writes its source with `tempfile.mkstemp(suffix='.mojo')`
(lands in `$TMPDIR`, i.e. `.tmp/`, ignored), then runs
`python3 fire.py build <that file>` with `cwd=` the repo root, and its
`finally` unlinks only the SOURCE. `fire.py build` with no `-o` names the
output after the input's basename minus the extension and resolves it against
the CWD, not the input's directory (`driver.compile_program`:
`os.path.abspath(output or os.path.splitext(os.path.basename(input_file))[0])`),
so the binary lands at `<repo-root>/tmpihibja87`. It is untracked and covered
by no `.gitignore` line: `/tmp*.mojo` is root-anchored AND `.mojo`-suffixed,
and the binary has no suffix.

## Why it matters

Every run of this test dirties the checkout. The `.gitignore` comments record
the severity pattern for this class: two generated `_gen.cpp` files were
committed by e98ea1f8 before the ignore line existed, and leftover `tmp*.mojo`
probes were committed by 3d32c0e66 and turned the gate red at c0182fd365
(`suite.py::tracked_mojo_files()` feeds every tracked top-level `*.mojo` to the
bootstrap fanouts). A `git add -A` in any lane that runs this test would commit
a 54 KB binary the same way.

## Expected

The test cleans up after itself: either pass `-o` to a path inside the temp
dir (the convention the sibling build tests use — `test_comptime_parity.py:87`,
`test_regress_formal_known_limits_4326.py:19`), or unlink the built binary in
the `finally` alongside the source.

## Exact next step

Preferred: in `test_implicit_string_concat.py`, pass `-o` in the build argv —
e.g. `['python3', 'fire.py', 'build', '-o', test_file + '.bin', test_file]`
(the `.bin` sibling lives in `$TMPDIR` and is removed with it, or add it to the
`finally` unlink) — so the artifact never enters the repo. If instead the
binary is left at the default path, note it resolves against the CWD (the repo
root), NOT beside the source: `os.path.splitext(test_file)[0]` is the wrong
path to unlink. Verify with `git status --short` empty after a run.
