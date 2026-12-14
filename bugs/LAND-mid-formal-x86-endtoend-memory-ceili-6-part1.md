# LAND mid-formal-x86-endtoend-memory-ceili-6: remove the dead per-path simp-macro (`_step_simp`) left by the stack merge

Part 1 of `bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md`
(see its SPLIT line). Siblings already on disk and NOT repeated here: the
fresh `wide_expr` peak measurement in
`bugs/mid/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md`
and its fit entry in
`bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1-part1.md`
(this part changes no emitted text, so it does not disturb either).

## Goal

Reconcile the two competing simp hoists that the stack merge left half-wired
in `formal/x86_64_endtoend_test.py`, by removing the dead one:

- Hoist A (landed, live): `e9c9f0b47` — `_emit_leaf_rw` rewrites each step to
  `(by simp [hsK, hsimp<p>])` from the decomposed `_Rule` fields
  (`simp_hs`/`simp_cases`/`simp_defs`), gated by `SIMP_HOIST = {wide_expr}`.
  This is what produces today's `wide_expr` text (408831 chars, pins restored
  by `4054a59d8`).
- Hoist B (subject of the LAND doc, `f49a10e6b` — dead on master):
  `_step_simp` (defined at `formal/x86_64_endtoend_test.py:4339`) was wired
  into the step rule on the subject branch, but the stack merge `09a274305`
  (which lists this file as conflicted) kept A's wiring and dropped B's call
  site. `_step_simp` is never called, `simp_macros` stays `{}`, the
  `macros_at` splice at line 4893 never fires, and `_path_simp_defs` is
  defined twice (lines 2583 and 2596; the second shadows the first).

Decision, made here so the worker does not re-litigate it: **remove B; do not
wire it.** A already covers the only stem either hoist gates on
(`wide_expr` is the sole `CHAIN_BLOCK` and sole `SIMP_HOIST` stem), and
`_emit_leaf_rw`'s hoist rewrite discards the step's simp text anyway, so B
has no live consumer. Wiring B instead would change the `wide_expr` text
and pins again and invalidate the filed measurement sibling above.

## Acceptance

- Before editing, capture the sha256 and length of `emit_terminates` output
  for `wide_expr` and `list_literal_index` (default form) and for `ifonly`
  with `chain_block=2, simp_hoist=True` (the split-chain test's form), into
  `.tmp/`. After the edit all three must be byte-identical, and
  `test_formal_x86_endtoend_hval_cost_baseline.py`'s `PINNED` must be
  untouched (wide 408831 chars / 194 `x86_eff_addr`, list 308162).
- Remove from `formal/x86_64_endtoend_test.py`: the `_step_simp` definition,
  the `simp_macros` dict, the `macros_at` assignment and the splice block
  that consumes it, and the comments that only describe the macros
  (lines 4275-4277, 4335-4336, 4891-4892). Keep exactly one
  `_path_simp_defs` definition (the line-2596 one, whose docstring describes
  the hoist consumer; the bodies are identical today).
- In `test_formal_x86_endtoend_split_chain.py`, replace
  `test_steps_cite_a_path_macro_not_a_literal_simp_list` with
  `test_steps_cite_the_hoist_bundle_not_a_literal_simp_list`: assert the
  split text defines/cites no `x86_simp` macro and that its steps cite the
  hoist bundle (`(by simp [hsK, hsimp<p>])`). Do not add a second copy of
  `test_hoist_emits_one_bundle_per_path_and_shortens_every_step`'s
  assertions — that test already pins the bundle contract; the replacement
  test's own job is the macro's absence. Leave the Lean elaboration test
  untouched.
- After: `grep -n "_step_simp\|simp_macros\|macros_at\|x86_simp" formal/x86_64_endtoend_test.py`
  prints nothing, and `grep -c "^def _path_simp_defs" formal/x86_64_endtoend_test.py`
  is 1. No change to `tools/suite.py`, `formal/lean.py` or
  `formal/proof_memory_peaks.json`. No Lean run is owed: the emitted text is
  byte-identical before/after (proven by the sha256 capture above).
- Stop condition: if the worker finds a live consumer of the macro form
  outside the emitter and the split-chain test (today there is none —
  `grep -rn x86_simp --include="*.py" .` hits only those two files), stop
  and finish `CONTROL-STATUS: PARTIAL` naming it, instead of removing.

## Done when

Test: `test_formal_x86_endtoend_split_chain.py::TestSplitChain::test_steps_cite_the_hoist_bundle_not_a_literal_simp_list`
(the replacement test this part creates; text-only — `setUpClass` emits the
`ifonly` texts and runs no Lean; well under a second. It is red today in its
predecessor form: the macro test fails on current master with the literal
`x86_exec_go_exit_step (by decide) (by simp [` present and no macro defined.)
Command: `python3 -m unittest test_formal_x86_endtoend_split_chain.TestSplitChain.test_steps_cite_the_hoist_bundle_not_a_literal_simp_list`

Use the method-specific command, not the whole file: the whole file also
runs Lean elaboration (`test_split_chain_elaborates_in_lean`, ~218 s), which
this part does not change and must not pay for. The byte-identical sha256
capture and the PINNED-untouched check in Acceptance are part of done, not
optional extras.

## Status

- Filed 2026-12-13 by the replan of
  `bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md`. Not started.
- Verified at filing (2026-12-13, this tree): `git merge-base --is-ancestor
  0106cfa79 HEAD` holds and `_step_simp` is present at
  `formal/x86_64_endtoend_test.py:4339`, but `grep -n "_step_simp("` shows
  only the definition — no call site. Emitted text counts: `wide_expr`
  408831 chars, 0 macros, 11 `hsimp` bundles; `ifonly`
  `chain_block=2, simp_hoist=True` 67089 chars, 0 macros, 50 literal
  `(by simp [hsK, hsimp<p>])` steps. The predecessor macro test fails
  text-only (1 failure, `test_default_is_unchanged` passes), and
  `test_formal_x86_endtoend_split_chain.py` has no registration in
  `tools/suite.py`, which is why the gate never saw it.
  `test_formal_x86_endtoend_hval_cost_baseline.py` passes (2 tests, 1.8 s,
  peak 0.2 GB under memslot 8) and must still pass with untouched pins.
- Exact next step: capture the three sha256s, remove the dead machinery and
  duplicate definition, replace the macro test, rerun the Done-when command.
