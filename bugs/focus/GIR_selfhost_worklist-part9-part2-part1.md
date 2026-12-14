# GIR self-host worklist part 9 part 2 part 1: divmod and unknown-declaration ladder on the self-hosted binary

Split from `bugs/focus/GIR_selfhost_worklist-part9-part2.md` (hard). The walker-scalar guard that
the parent's crash locus needed is already on master (`133ac4b3b`, pinned by
`test_fw_walker_scalar_entries.py`). What has not been shown is that the compiled binary built from
master no longer crashes on the shapes that crashed it.

## Goal

Show, on a self-hosted binary built from current master, that the `mojo_is_tuple` segfault and the
"use of unknown declaration" failure are gone for the divmod shapes, and that a genuinely missing
name is still rejected. This is a verification part: if the ladder fails, the failing shape is the
next bug, and it is filed as its own doc at that point.

## Acceptance

- Each program below exits 0 from the binary, twice in a row (deterministic):
  - `n = 12` / `print(n % 10)`
  - `n = 12` / `print(n // 10)`
  - `acc = []` / `acc.append(n % 10)` / `print(acc)`
  - `x = 1` / `print(x)`
  - `print(1)`
- A program that uses a truly undefined name (`print(zzz)`) exits 1 with
  `use of unknown declaration 'zzz'`.
- `python3 tools/selfhost_probe.py chain <dir> digits:acc flatten:acc flatten:items sum_to:acc`
  shows every pair identical (this is the same check part 2 needs; it is listed here because it is
  the first thing that fails if the ladder fails).
- `MEMLIMIT_GB=8 python3 tools/suite.py stdlib` exits 0. This is the compiled-path check owed for
  `133ac4b3b`, which the parent's Status records as not yet run.

## Done when

New test `test_gir_selfhost_worklist_part9_part2_ladder.py` (to be added by this part, next to
`test_gir_selfhost_worklist_part9_funcs32.py`). It takes the binary from `SELFHOST_OUT`, fails naming
the variable when it is unset (same pattern as `test_gir_selfhost_worklist_part9_funcs32.py`), runs
the ladder above through the binary, and asserts the exit codes.
Run: `SELFHOST_OUT=<absolute dir> python3 -m unittest test_gir_selfhost_worklist_part9_part2_ladder`.

The binary is built by the integrator with
`python3 tools/memslot.py --gb 30 --minutes 120 --label <label> -- python3 tools/selfhost_probe.py build <absolute dir>`.
A worker does not run that build (it exceeds the light-worker memory rule).

## Notes

- If a shape segfaults in `mojo_is_tuple`, bisect the failing program by deleting constructs before
  changing code. Read the generated C first. The fix goes at the locus that produced the bad
  dereference, using the same guard style as `_fwg_is_scalar` in `mojo/backend_gimple/emit_exprs.py`.
- Do not reopen parameter-chain steps 1-4; the chain is already measured identical.
- The parent doc and its test stay in place until part 2 lands.

## Status

- 2026-12-13 (quick-close lane, branch
  `work/a20n202-gir-selfhost-worklist-part9-pa`, base `964904cf3`):
  partial forward progress -- the Done-when ladder test now exists, and the
  reference half is re-verified fresh; the binary half is still blocked by the
  fleet-wide gcc-red self-host build. Ancestor state: `133ac4b3b` (the
  `_fwg_is_scalar` walker guard) is an ancestor of base, and the split commit
  `2aac4c635` filed both this part (part1) and its sibling part2
  (`GIR_selfhost_worklist-part9-part2-part2.md`, which depends on this part).
  Reference runs at base: `test_gir_selfhost_worklist_part9_part2` (3 tests:
  `digits.acc` and `first_negative.items` are `MojoList *`, negative control
  rejects `int64_t`) plus `test_gir_selfhost_worklist_part9_part1` (7 tests)
  PASS (10 ran, OK); `test_fw_walker_scalar_entries.py` PASS (exit 0);
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/32_recursion_accumulator.py`
  -> `1 programs: OK 1`, exit 0 (matches CPython); the existing
  `test_gir_selfhost_worklist_part9_funcs32` without `SELFHOST_OUT` FAILs only
  naming the unset variable, by design. New this round:
  `test_gir_selfhost_worklist_part9_part2_ladder.py` (the ladder from
  Acceptance, run through `--dump-full`; reference half always runnable,
  binary half fails naming `SELFHOST_OUT` when unset, same pattern as
  funcs32) plus its `_GIR_WORKLIST_PART_REASON` entry in `test_suite.py`'s
  `UNREGISTERED` table (verified the reason table loads). Its reference half
  PASSes (all five shapes exit 0 twice, `print(zzz)` exits 1 with
  `use of unknown declaration 'zzz'`); with `SELFHOST_OUT` unset the binary
  half FAILs only for the unset variable. One fresh gb30 self-host build
  attempt (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): exit 1, memcap peak 18.6 GB under the 30 GB ceiling, no
  `mojo_selfhost` produced, so neither the ladder binary half nor the
  `chain` acceptance check was run (no sibling/CAS binary used). First gcc
  errors verbatim (paths made relative), the known fleet family tracked by
  `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` (claim a20n196): `fire_compiler.py:10841`,
  `:10843`, `:10967`, `:11104` `expected expression before '(' token`,
  `fire_compiler.py:11241` `invalid argument to gimple call`,
  `gimple_codegen.py:5696` `expected expression before '-' token`,
  `gimple_codegen.py:5697` `non-trivial conversion in 'integer_cst'`,
  `myinterpreter.py:1504-1507` `_clscell_*` members missing, `:2608`, `:2634`
  likewise, plus `myinterpreter.py:9041`, `:9050`, `:9429`, `:9439`, `:9440`,
  `:9442`, `:12047` `expected expression before '(' token` sites and an
  additional generated-inline site, `link_inline_module.cpp:374`
  `'__mgco_contextlib__run_word_Awaiter' was not declared in this scope`.
  Remaining unchanged: a gcc-green self-hosted build from this tree is still
  owed fleet-wide; then
  `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_part2_ladder`
  expecting both halves green, the `chain digits:acc flatten:acc flatten:items sum_to:acc`
  check identical, and the Acceptance `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`
  run (still owed; no compiled-path code changed this round). On green,
  delete this doc and the ladder test's `UNREGISTERED` entry in the same
  commit and run the dangling-refs ratchet. Doc retained.
- 2026-12-13 (quick-close round 2, branch
  `work/a20n232-gir-selfhost-worklist-part9-pa`, base `5b84861ce`):
  reference halves re-verified fresh at base; the binary half is still
  blocked by the fleet-wide gcc-red self-host build. Blocker doc checked:
  the latest in-tree Status of `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` is the
  a20n196 partial fix (landed `c3dae5a5d`, code `e4a496d8e`: the padded
  bool-default expected-expression family fixed; its named remaining loci
  were the `gimple_codegen.py:5696` wrapper-default site, the
  `myinterpreter.py:5266` `*args/**kwargs` forwarding site, and the
  `_clscell_*` members). Reference runs at base:
  `test_gir_selfhost_worklist_part9_part2_ladder.Part9Part2Ladder.test_reference_ladder`
  PASS (1 ran, OK; all five shapes exit 0 twice, `print(zzz)` exits 1 with
  `use of unknown declaration 'zzz'`);
  `test_gir_selfhost_worklist_part9_part2` plus
  `test_gir_selfhost_worklist_part9_part1` PASS (10 ran, OK);
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/32_recursion_accumulator.py`
  -> `1 programs: OK 1`, exit 0 (matches CPython). The full ladder test with
  `SELFHOST_OUT` unset still FAILs only on its binary half naming the unset
  variable, by design. One fresh gb30 self-host build attempt
  (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): exit 1, memcap peak 18.1 GB under the 30 GB ceiling, no
  `mojo_selfhost` produced (out dir empty), so neither the ladder binary half
  nor the `chain` acceptance check was run (no sibling/CAS binary used).
  First gcc errors verbatim (paths made relative): `link_inline_module.cpp:376:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope`
  (the same link-inline locus round 1 measured at `:374`, drifted by 2), then
  `mojo/backend_gimple/emit_nvidia.py:110:3` implicit declaration of
  `...NvidiaEmitter__f8_init`, `:452:3` `...__f8_finish`, `:1389:10`
  `...__f8_note_param`, `:1389:97` `error: unexpected RHS for assignment before ';' token`,
  `:1456:10` `...__f8_target_ctype`, `:1456:3` `...__f8_check_store`,
  `:1478:3` `...__f8_check_operation`, and `myinterpreter.py:9237:1`,
  `:9288:1`, `:11983:1` `error: invalid types in conversion to integer`.
  No compiled-path code changed this round. Remaining unchanged: a gcc-green
  self-hosted build from this tree is still owed fleet-wide (tracked by
  `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`); then
  `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_part2_ladder`
  expecting both halves green, the `chain digits:acc flatten:acc flatten:items sum_to:acc`
  check identical, and the Acceptance `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`
  run (still owed). On green, delete this doc and the ladder test's
  `UNREGISTERED` entry in the same commit and run the dangling-refs ratchet.
  Doc retained.
- 2026-12-14 (quick-close round 3, branch
  `work/a20n264-gir-selfhost-worklist-part9-pa`, base `84e1c2656`):
  reference halves re-verified fresh at base; the binary half is still
  blocked by the gcc-red self-host build. Blocker doc checked: the latest
  in-tree Status of `CODEGEN_selfhost_build_gcc_failures` is the a20n237
  round-3 entry (emit_nvidia `_f8_*` locus fixed, landed `443d52136`;
  remaining loci named there were the funcs_shared `ClosureLoader` typing
  (1b), the `myinterpreter.py` `(void *)` conversion, and the link-inline
  cpp Awaiter declaration). Reference runs at base:
  `test_gir_selfhost_worklist_part9_part2_ladder.Part9Part2Ladder.test_reference_ladder`
  PASS (1 ran, OK; all five shapes exit 0 twice, `print(zzz)` exits 1 with
  `use of unknown declaration 'zzz'`);
  `test_gir_selfhost_worklist_part9_part2` plus
  `test_gir_selfhost_worklist_part9_part1` PASS (10 ran, OK);
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/32_recursion_accumulator.py`
  -> `1 programs: OK 1`, exit 0 (matches CPython). The full ladder test with
  `SELFHOST_OUT` unset still FAILs only on its binary half naming the unset
  variable, by design. One fresh gb30 self-host build attempt
  (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): exit 1, memcap peak 18.6 GB under the 30 GB ceiling, no
  `mojo_selfhost` produced (out dir empty), so neither the ladder binary half
  nor the `chain` acceptance check was run (no sibling/CAS binary used).
  First gcc errors verbatim (paths made relative): generation began with
  `# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' ...
  'full_arg_pairs' (in _lower_outer_closure_call, line 13447): a name bound
  to a container or pointer value ... cannot also hold a value of another
  C type; ... refused` (twice), then gcc diagnostics headed by
  `mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of
  function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0'`,
  `mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration
  of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'`,
  `mojo/backend_gimple/emit_resolve.py:4893:10: error: implicit declaration
  of function 'mojo_middle_resolve_shared__is_none_literal_9f63a2'`, and
  `mojo/backend_gimple/emit_stmts.py:937:12: error: implicit declaration of
  function 'mojo_backend_gimple_emit_exprs__const_int_fold_text_ba2192'`
  (each paired with an assignment-from-`int` diagnostic, and the family
  continuing through `emit_stmts.py`/`module_gen.py`). The funcs_shared
  ClosureLoader loci from the blocker doc were still reported:
  `mojo/middle/funcs_shared.py:4050:1: error: non-trivial conversion in
  'var_decl'` and `:4066:1` in `'component_ref'`. Not reported anywhere in
  this build's log: the round-2 loci `link_inline_module.cpp:376`
  (`__mgco_contextlib__run_word_Awaiter`), the emit_nvidia `_f8_*` family,
  and the `myinterpreter.py` `invalid types in conversion to integer` sites
  (`:9237`/`:9288`/`:11983`) -- absence in this log is recorded as measured,
  not claimed as fixed (the `.ci` compile failed before any cpp unit could
  be evidenced). No compiled-path code changed this round. Remaining
  unchanged: a gcc-green self-hosted build from this tree is still owed
  fleet-wide (tracked by `CODEGEN_selfhost_build_gcc_failures`); then
  `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_part2_ladder`
  expecting both halves green, the `chain digits:acc flatten:acc flatten:items sum_to:acc`
  check identical, and the Acceptance `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`
  run (still owed). On green, delete this doc and the ladder test's
  `UNREGISTERED` entry in the same commit and run the dangling-refs ratchet.
  Doc retained.
- 2026-12-14 (quick-close round 4, branch
  `work/a20n328-gir-selfhost-worklist-part9-pa`, base `59cafc5d2`):
  reference halves re-verified fresh at base; the binary half is still
  pending the fleet gb30 confirmation, which this round did not run.
  Regression doc checked first: its latest in-tree Status on master is
  the a20n304 round-1 entry (scan fix `b4c7e0669`, landed `237042a19`;
  fleet build confirmation pending) -- it does not report fleet green,
  so the gb30 precondition for this round is not met. The fleet
  confirmation lane (branch `work/a20n320-codegen-selfhost-build-regressed`)
  is still at base `237042a19` with no committed answer, so a gb30 build
  here would duplicate that in-flight same-base build; neither the
  ladder binary half nor the `chain` acceptance check was run, and no
  sibling/CAS binary was used. (The older deleted blocker doc's fix is
  `0df15425b`; it is not cited by path here.) Reference runs at base:
  `test_gir_selfhost_worklist_part9_part2_ladder.Part9Part2Ladder.test_reference_ladder`
  PASS (1 ran, OK; all five shapes exit 0 twice, `print(zzz)` exits 1 with
  `use of unknown declaration 'zzz'`);
  `test_gir_selfhost_worklist_part9_part2` plus
  `test_gir_selfhost_worklist_part9_part1` PASS (10 ran, OK);
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/32_recursion_accumulator.py`
  -> `1 programs: OK 1`, exit 0 (matches CPython). The full ladder test
  with `SELFHOST_OUT` unset still FAILs only on its binary half naming
  the unset variable, by design. No compiled-path code changed this
  round. Remaining unchanged: a gcc-green fleet-form gb30 self-host
  build from this tree is still owed (a20n320 confirmation lane); then
  `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_part2_ladder`
  expecting both halves green, the `chain digits:acc flatten:acc flatten:items sum_to:acc`
  check identical, and the Acceptance `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`
  run (still owed). On green, delete this doc and the ladder test's
  `UNREGISTERED` entry in the same commit and run the dangling-refs ratchet.
  Doc retained.
- 2026-12-14 (quick-close round 5, branch
  `work/a20n346-gir-selfhost-worklist-part9-pa`, base `184ec2302`):
  reference halves re-verified fresh at base; the binary half is still
  pending the fleet gb30 confirmation, which this round did not run.
  Regression check first: the regressed-build doc's latest in-tree
  Status is still the a20n304 round-1 entry (scan fix `b4c7e0669`,
  landed `237042a19`, verified an ancestor of this base; per-module
  refusal gone, pin/neighbours/`stdlib-syntax` green, fleet build
  confirmation pending) -- it does not report fleet green on master,
  so the gb30 precondition for this round is not met. The fleet
  confirmation lane (branch `work/a20n320-codegen-selfhost-build-regressed`,
  checked by branch log: still at `237042a19` with no confirming
  commit, its worktree clean) still owns that confirmation, so a gb30
  build here would duplicate that in-flight same-lineage build;
  neither the ladder binary half nor the `chain` acceptance check was
  run, and no sibling/CAS binary was used. (The older deleted blocker
  doc's fix is `0df15425b`; it is not cited by path here.)
  For the record, the still-unconfirmed regression's first diagnostic
  verbatim (lane a20n296 measurement at base `828400795`, as filed in
  that doc; not re-measured here because no build was run):

  ```
  # ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused
  mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
  mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
  ```

  A sibling gb30 build recorded red at base `e9a59a015` (lane a20n302,
  branch `work/a20n302-gir-selfhost-worklist-part7-pa`, peak 19.4 GB)
  also printed that same `full_arg_pairs` refusal first; that base does
  not contain `237042a19`, so it is not evidence about this base.
  Reference runs at base:
  `test_gir_selfhost_worklist_part9_part2_ladder.Part9Part2Ladder.test_reference_ladder`
  PASS (1 ran, OK; all five shapes exit 0 twice, `print(zzz)` exits 1 with
  `use of unknown declaration 'zzz'`);
  `test_gir_selfhost_worklist_part9_part2` plus
  `test_gir_selfhost_worklist_part9_part1` PASS (10 ran, OK);
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/32_recursion_accumulator.py`
  -> `1 programs: OK 1`, exit 0 (matches CPython). The full ladder test
  with `SELFHOST_OUT` unset still FAILs only on its binary half naming
  the unset variable, by design. No compiled-path code changed this
  round, so no stdlib-syntax/test_gimple comparison is owed.
  Remaining unchanged: a gcc-green fleet-form gb30 self-host build
  from this tree is still owed (a20n320 confirmation lane); then
  `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_part2_ladder`
  expecting both halves green, the `chain digits:acc flatten:acc flatten:items sum_to:acc`
  check identical, and the Acceptance `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`
  run (still owed). On green, delete this doc and the ladder test's
  `UNREGISTERED` entry in the same commit and run the dangling-refs ratchet.
  Doc retained.
