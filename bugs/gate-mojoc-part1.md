# mojoc: self-host build is red after merge 319081ae0e (e12940023)

## Goal

Make the `mojoc` gate green. `mojoc` builds the native compiler with
`python3 fire.py build fire.py -O2 -g0 -o mojoc` (a whole-closure self-compile;
see `tools/suite.py` test `mojoc`, mem=`module`, excl). The gate log at
`/Users/mrs/net/chatgpt/claude/work-verify/verify-28731ef7.log` shows the job
ran 2160s and exited 2 at gate `28731ef79e`.

Known bracket (from this doc's gate ledger):
- Last known working: `4d27a991d5` integrate bug-land-mid-codegen-dict-pop-no-default-5
- First known not working: `319081ae0e` Merge branch 'work/f-list' into work/merge

The merge brought in `e12940023559e79320ce24197c9bb9c4180ce9da` ("codegen:
invalidate the walk memo after adding Writable defaults; ask TypeLattice for
uint64"), which changed `mojo/backend_gimple/emit_exprs.py`,
`mojo/backend_gimple/emit_resolve.py`, and `mojo/middle/writable_defaults.py`.
The merge itself only added four check-bucket test registrations in
`tools/suite.py`. The cheap surface tests for that commit
(`python3 test_writable_reflective.py` and
`python3 test_uint64_wide_literals.py`) pass on this tree under the Python
driver, so the regression is not in those driver-level behaviors; it is in the
mojoc self-host build path.

Work required: reproduce the mojoc failure, isolate the root cause (compile
error, generated-C/gcc failure, timeout, or other), reduce it to a cheap
reproducer, fix it, and confirm the reproducer passes. Do not "fix" by relaxing
the gate, raising limits without evidence, or skipping the build.

## Acceptance

- The root cause of the mojoc build failure is identified and fixed.
- `python3 tools/suite.py mojoc` completes successfully (exit 0).
- A cheap reproducer test exists for the root cause so the regression is caught
  without running the full whole-closure mojoc build.

## Done when

- `python3 test_gate_mojoc_repro.py` (file: `test_gate_mojoc_repro.py`) passes.

Note: the worker fixing this part must create `test_gate_mojoc_repro.py` as the
minimal cheap reproducer for the root cause, then make it pass. The full
`python3 tools/suite.py mojoc` confirmation is required by Acceptance but is a
heavy whole-closure compile; per project rules that confirmation is for the
integrator/owner gate, not a routine agent step.

## Status

Open. Replanned from `bugs/hard/gate-mojoc.md` (2027-01-01). Evidence gathered
during replan (no heavy compile run): the two cheap tests covering e12940023's
surfaces pass (`test_writable_reflective.py`, `test_uint64_wide_literals.py`);
the gate log records `mojoc` exit 2 after 2160s. Root cause not yet isolated.
