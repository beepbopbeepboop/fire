# SUITE: `test_gimple_module_passes.py` is red at HEAD — `gen_module_impl` is 8447 lines against its 8441 ratchet

Found 2026-12-11 in `work-9922` while running the module-pass test for an
unrelated change (`GIR_selfhost_worklist-part2-part2`). Not caused by that
work: the branch touches no `mojo/backend_gimple/module_gen.py` line that is
inside `gen_module_impl`, and the same count is measured with the branch's
changes reversed (i.e. at `HEAD`/master).

## What I ran / saw

    python3 tools/memslot.py --gb 8 --label x -- python3 test_gimple_module_passes.py

    FAIL: gen_module_impl is 8447 lines, over the 8441-line ratchet: extract the new pass with tools/extract_arm.py --phase instead of inlining it
    37 pass(es) pinned, gen_module_impl 8447/8441 lines, 1 failure(s)

The 37 pinned `_gmp_*` passes all pass their own checks; the only failure is
the parent's line count (`PARENT_LINES` in `test_gimple_module_passes.py`).

## Expected

The test is green, as it is documented to be: `PARENT_LINES` may only shrink,
and `tools/extract_arm.py --phase` is the named way to move a pass out of
`gen_module_impl`.

## Exact next step

    python3 tools/extract_arm.py --phase mojo/backend_gimple/module_gen.py

and move the pass it names (or the 6-line overage: enough statements to get
the span back to <= 8441) into a top-level `_gmp_*` function called exactly
once, per the test's own rules. Then re-run
`test_gimple_module_passes.py` and lower `PARENT_LINES` to the new span if it
shrank. Do NOT raise the ratchet: the file's own history comment records the
overage as debt, not a budget.

Line-number context: `def gen_module_impl(self, stmts: list):` starts at
`module_gen.py:20218`; the span measured by the test is 8447 lines. Nothing in
this doc requires a second fix; it is a registry-visible red that the
integrator's gate will also hit.
