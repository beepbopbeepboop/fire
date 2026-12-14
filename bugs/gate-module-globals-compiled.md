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

## Status 2026-12-13 (round 2, lane a20n139) — re-measured: mask moved, job still masked by the successor dylib defect (planning)

Branch `work/a20n139-gate-module-globals-compiled`, base `d690bfbb0`. No gate
job run (lane directive); no compiler or test source touched this round, so
no stdlib recompile is owed. Both prerequisite fixes are ancestors of HEAD
(`git merge-base --is-ancestor` checked): the slot-sizing fix `3ab48f658`
above, and the `_typing_Literal` partial fix `9d908eda8` (a20n58). The job
stays `disabled=` and this doc stays in `bugs/` (the path the registration
names): the Done-when is still unmet, for the reason measured below.

Measurement — the `_typing_Literal` dyld abort is GONE. Fresh-dylib rigour:
this worktree's `build/libmojostdlib.arm64.dylib` did not exist before the
run; the test built it during the run, and a probe binary's `LC_RPATH`
(`otool -l`) names this worktree's `build/`, so the main tree's dylib played
no part. `nm` on that fresh dylib: no `_typing_Literal` and no
`__funcptr_typing_Literal` (grep exit 1 for both); the only typing symbol
left undefined is `_typing_init` — exactly the post-fix reading recorded for
`9d908eda8`.

Measurement — the named test still FAILs, now past dyld binding, at
runtime, in dylib init, before any `globals()` case code runs. Both forms,
identical verdict (exit 1, first case, "the run-time refusal lacks the
rebinding message: `Unhandled exception: AttributeError:
__dataclass_fields__` … `_mojo_dispatch_getattr`"):

- `python3 tools/memslot.py --gb 8 --minutes 60 --label
  a20n139-module-globals -- python3 test_module_globals_compiled.py`
  (real 8 GB admission; memcap peak 1.0 GB, child exit 1);
- `MEMSLOT_HELD=4 python3 test_module_globals_compiled.py` (the prescribed
  gate-admission form, `SLOT_GB=4`).

A minimal probe (`print(13)`, built rc 0 under memslot `--gb 8`) reproduces
the full trace on run, exit 1: `mojo_raise_attribute_error` →
`mojo_fnptr_call_4` → `_mojo_dispatch_getattr` →
`_colorize_Argparse_no_colors` → `_colorize_Theme_no_colors` →
`__colorize_toplevel` → `__colorize_toplevel_ctor` → dyld initializer. That
is the successor defect `9d908eda8` itself recorded as its remainder in
`bugs/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md` (still open
there; its Done-when names compiled-dataclass `__dataclass_fields__`
registration — investigate where compiled dataclasses register that
attribute and why dispatch getattr on it raises — in the
`module_gen.py` register/reader emitters and `runtime/fire_runtime.c`
`_class_lookup`/`_mojo_dispatch_getattr` that commit touched). So the mask
has moved from dyld load to `_colorize` init; this bug's verdict is still
masked, now by that defect, not cleared. Fixing it is that doc's work, not
this round's.

Exact closing plan (supersedes step 1 above; steps 2–3 of the closing plan
in the previous Status stand, updated):

1. Land the `_colorize` successor defect per the Done-when in
   `bugs/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md`
   (top level completes; the elaboration repro prints `13`).
2. Re-run the named test in both forms above; all cases must PASS. That is
   pre-gate evidence, not the gate verdict.
3. Integrator step (not this lane): `python3 tools/suite.py
   module-globals-compiled` on master, single job `tiny`/4 GB. If green in
   the same commit: remove `disabled=` from the registration, delete this
   doc, fix every citation (both spellings) to name the symptom or the
   fixing commits (`3ab48f658`, `9d908eda8` and the successor fix), run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean, refresh the
   measured peak if drift is reported. If red, classify first: memslot
   queue lines, a dyld abort, an `__dataclass_fields__` AttributeError
   (mask still open), or a `globals()` case mismatch (this bug reopened).

Proving test for closure unchanged: `module-globals-compiled` green on
master. Neither form above substitutes for that run.
