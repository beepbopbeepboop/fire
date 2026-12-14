# Gate: module-globals-compiled is red on master

**Job:** `module-globals-compiled`. Filed by the full gate at `48d0d3e7ed`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py module-globals-compiled`), then fix the cause.

## Gate ledger

- **Last known working:** `d16e74c077` integrate fix-proof-bug-land-ptrreg-boxed-str
- **First known not working:** `48d0d3e7ed` integrate fix-gate-gimple-cpp-core-arms
- **Seen red in the full gate at:** `48d0d3e7ed` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-48d0d3e7.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-module-globals-compiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status 2026-12-13 — memslot fix landed on branch; closure still needs the gate run (planning)

Branch `work/a20n53-gate-module-globals-compiled`, base `c702cbcfd`. This round
ran NO gate job (`tools/suite.py module-globals-compiled` not run; lane
directive). The job stays `disabled=` and this doc stays, deliberately: the
Done-when above is the job green on master, and that verdict cannot be
produced here (see the dylib blocker below).

Measurement. The gate at `48d0d3e7ed` shows `FAIL (3600s) exit 124` with the
job's own admission `33 ahead in line` at `90.0 of 96.0 in use` — a timeout
with no verdict, not a codegen failure (alone, the same commit's tree passed
the job in 949 s; commit `35a4d535c`). Cause: the test made five
`fire.py build` calls each wrapped in `memslot.py --gb 8`, while the
registration admits the job as `tiny` (4 GB). `tools/memslot.py:covering`
serves a request at or below the inherited admission (`MEMSLOT_HELD`) out of
that admission; a larger one takes a second machine-wide reservation and
queues. Reproduced in miniature on `c702cbcfd`: with `MEMSLOT_HELD=4`,
`memslot.py --gb 4 -- /bin/echo ok` finishes covered in 0.7 s with no warning,
while `--gb 8` prints the "only admitted for 4.0 GB … taking a separate
reservation" warning and queues (system at 117.9 of 120 GB) for 96.7 s before
the same echo runs. Five such waits inside one job are the hour.

Ancestry. The fix already exists as commit `35a4d535c` ("reserves its own
class per build, not 8 GB"), reachable only from
`refs/archive/work/fix-gate-module-globals-compiled` (tip `f15896673`); it is
NOT an ancestor of HEAD (checked with `git merge-base --is-ancestor`). That
branch was archived after gating it turned `gimple-lint` red (see
`f9cb470ff`) and its tip filed the separate dylib-abort record. At its base
`6ce335f52`, `35a4d535c` verified the single job green (296.1 s after
admission, 1.0 GB peak) and a direct `MEMSLOT_HELD=4` run all-PASS in 8.5 s.
On HEAD, `MEMCLASS_MINUTES['tiny']` is already 20, so the registration needs
no change beyond the eventual `disabled=` removal.

Landed this round (test harness only; no compiler source touched, so no
stdlib recompile is owed): `test_module_globals_compiled.py` now sets
`SLOT_GB = memslot.inherited_gb() or 4.0` and `SLOT_MINUTES = 20`, and
`_build` passes those to `memslot.py` instead of the hard-coded `--gb 8
--minutes 15`. This is the `35a4d535c` test-file hunk replayed onto
`c702cbcfd`. The measured build peak behind the 4 GB bound is 0.1 GB warm /
1.1 GB for the cold stdlib dylib rebuild (`35a4d535c`).

Spot checks (named test `test_module_globals_compiled.py`, `MEMSLOT_HELD=4`
unless stated): `SLOT_GB`/`SLOT_MINUTES` read `4.0 20` both admitted and
standalone. Baseline (pre-fix) and after-fix plain runs on `c702cbcfd` both
FAIL identically at the first case: the build returns rc 0 and the binary
aborts at load with `dyld: symbol not found in flat namespace
'_typing_Literal'`. That is a separate open bug
(`CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined`, landed by
`cbfa81977`; bisect at `ffedede62` still owed there): the dylib freshly built
in this tree carries `U _typing_Literal` and `d __funcptr_typing_Literal`
(`nm` measured here), and the abort happens before any module-globals code
runs, so it masks this job's verdict on HEAD but is not this bug. Isolation
by swapping in the 2026-12-12 pre-regression dylib after each build (the
method used for that other bug's repros) cannot isolate this test: that
dylib predates `_mojo_register_module_global` (added `511416538`), so the
`globals()` cases abort on that missing symbol instead — although the two
literal-refusal cases PASS (build-time refusals, dylib-independent) and the
imported-overflow case passes. Building a dylib from a tree between
`511416538` and `ffedede62` might isolate further; that is the dylib lane's
work, not done here.

Exact closing plan (owner/integrator round):

1. Once the `_typing_Literal` dylib bug has landed (or in a tree whose dylib
   is valid), run `python3 tools/suite.py module-globals-compiled` on master
   — the single job, `tiny`/4 GB. It must come back green after admission,
   not merely build rc 0.
2. If green: in the same commit remove `disabled=` from the
   `module-globals-compiled` registration in `tools/suite.py`, delete this
   doc, fix every citation of it (both the `bugs/…` path and the bare-stem
   spelling) to name the symptom or the fixing commits (`35a4d535c` replayed
   on this branch), and run `python3 tools/dangling_doc_refs.py --ratchet`
   until clean. Refresh the measured peak if the run reports drift.
3. If red: read that job's section of `build/suite.log` and classify before
   touching code — memslot queue lines mean a remaining above-admission
   request; a dyld abort means the dylib bug is still open; a build error or
   output mismatch naming a `globals()` case is this bug reopened.

Proving test for closure: `module-globals-compiled` green on master (its
`reg-` twin runs the same file). The covering spot checks above prove the
admission mechanism; they do not substitute for that run.
