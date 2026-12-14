# GIR self-host worklist part 2 part 4 part 3 part 1: checked bound-vs-declined classification of the 28 `**`-spread shapes

Split from `GIR_selfhost_worklist-part2-part4-part3` (hard, replanned 2026-12-13). The
decline-path fix for `**dict` spreads has landed on the reference compiler
(`_decline_spread_dict_pair` in `mojo/backend_gimple/emit_calls.py`, wrapper in
`gimple_codegen.py`). What is still missing is the acceptance item that records,
per shape, whether the call was BOUND BY NAME (binder) or DECLINED (the
`_expand_sole_spread_into_fixed_slots` `_kwp` read). Today that classification
lives only in the scratch script `record_binary_shapes.py` at the repo root,
which reads a built binary's `--dump-full` and is not a test.

## Goal

Turn the classification into a checked test on the reference compiler. The
binder and the decline path emit different runtime markers in the `.ci`, and the
reference compiler runs the same `emit_calls.py` the self-hosted build runs, so
its `.ci` classifies the 28 shapes the same way the binary's does. Then delete the
scratch script.

Markers (from `record_binary_shapes.py`):
- BINDER: `mojo_dict_pop_` present, `mojo_args_extend_word` absent.
- DECLINE: `mojo_args_extend_word` and `mojo_dict_get_` present, `mojo_dict_pop_` absent.
- Any other result is AMBIG and fails the test.

## Acceptance

- `python3 test_gir_selfhost_worklist_part2_part4_part3_part1.py` classifies each
  of the 28 programs (`PROGRAMS` plus `DECLINE_PROGRAMS` in
  `test_gir_selfhost_worklist_part2_part4_part3.py`) by dumping the `.ci` with the
  reference compiler (`python3 fire.py --dump-full <file>`; confirm the flag form
  on the reference CLI first, since the scratch script used a binary) and asserts
  the classification against an expected table written into the test.
- The expected table is the one the test asserts. Shapes that the parent doc
  names as declining (`_decline_spread_dict_pair` cases: dict variable operand,
  several `**` spreads beside a non-literal `*`, `double` parameter, `**[1, 2]`)
  must read DECLINE; the binder-bound guards (`binder_bound_*`) and the six
  `funcs/28` shapes must read BINDER.
- `record_binary_shapes.py` is deleted in the same commit. Its hard-coded
  `/private/var/folders/...` temp path goes with it.
- Table recorded in the parent doc's Status (replacing the "not recorded" note),
  with the date.

## Done when

    python3 test_gir_selfhost_worklist_part2_part4_part3_part1.py

passes (exit 0, every one of the 28 shapes classified as expected, none AMBIG).
Run it under `python3 tools/memslot.py --gb 8 --label gir-part2-4-3-p1 -- python3 test_gir_selfhost_worklist_part2_part4_part3_part1.py`;
each program is a tiny single-file dump, so the wall time is seconds per shape.

## Notes

- This part does not claim the binary agrees. It fixes the reference-side
  classification; part2 measures the binary.
- If a reference `.ci` for a shape classifies differently from what the parent
  doc's Status says, do not force the table to match. Record the measured result
  and report the mismatch as a surprise in the commit message.
- Do not edit `emit_calls.py` in this part. It is a measurement and test part.

## Status (2026-12-13, lane a20n209, branch `work/a20n209-gir-selfhost-worklist-part2-pa`, base `6f57a5122`)

Reference acceptance met; binary agreement is NOT claimed (see the
retention note below). Measured fresh this round, on the reference
compiler at base `6f57a5122`:

- New checked test `test_gir_selfhost_worklist_part2_part4_part3_part1.py`
  dumps each of the 28 shapes with `python3 fire.py --dump-full <file>`
  (flag form confirmed on the reference CLI) and asserts the expected
  table written into the test. Run under the doc's gb8 memslot form:
  exit 0, peak 0.1 GB -- PASS: BINDER=9, DECLINE=17, NEITHER=2, none
  AMBIG. The six `funcs/28` shapes and the three `binder_bound_*`
  guards read BINDER; every parent-named decline case (dict-variable
  operand, several `**` beside a non-literal `*`, `double` parameter,
  `**[1, 2]`) reads DECLINE.
- Pydiff funcs vs CPython, fresh: the part3 test's `reference_half`
  (the six `funcs/28` shapes, `fire.py run` vs `python3`) PASS 6/6.
- Surprise against the scratch script's marker rule, recorded not
  forced (per Notes): the scratch required `mojo_args_extend_word`
  for DECLINE, which is positional packing and is absent on the four
  pure-`**` declines (`double_pure_dstar`, `double_pos_pure_dstar`,
  `stmt_double_pure_dstar`, `word_nonmap_double_raises`) -- their
  `.ci` carries the `mojo_dict_contains` + `mojo_dict_get_*` fill
  with no extend, so the scratch rule reads them AMBIG. The test's
  discriminator is therefore pop-vs-get (binder pops, decline reads),
  with extend recorded as corroboration only. Two further shapes
  emit neither pop nor get and are pinned NEITHER, each verified in
  its `.ci`: `star_only_nonlit` (no `**` operand) and
  `surplus_pure_dstar_raises` (dict built, then a TypeError raise
  for 4 positionals into 3 slots, before any fill).
- `record_binary_shapes.py` deleted in the same commit as the test.
  The full per-shape table is recorded in the parent doc
  (`bugs/hard/GIR_selfhost_worklist-part2-part4-part3.md`) Status.
- No `emit_calls.py` change (measurement part, as instructed). No
  compiled-path files touched, so no stdlib-syntax/test_gimple
  re-verification was owed beyond the runs above.
- One gb30 self-host build attempt (this lane's single attempt;
  admitted immediately, 0 ahead in queue): FAILED, child exit 1,
  peak 18.6 GB, no `mojo_selfhost` produced. First errors, verbatim
  with temp paths redacted: `failed to compile link-mode
  inline-module cpp unit: g++-mp-15 failed on
  <tmp>/link_inline_module.cpp (exit 1)`, then
  `:374:18: error: '__mgco_contextlib__run_word_Awaiter' was not
  declared in this scope` (in
  `_mojoasync_AsyncExitStack___aexit___impl`), and at link:
  `Undefined symbols for architecture arm64:
  "__mojoasync_AsyncContextDecorator___call___inner_make_closure"`,
  `"__mojoasync_AsyncExitStack_push_async_callback__run_make_closure"`.
  This is a compiler/linker rejection of the generated closure, but
  its shapes are not the semicolon/`_clscell_*` family listed in the
  blocker doc; recorded as measured and not re-bisected (lane
  scope). Probe `identical` therefore not observed.

Retained, not deleted: no probe `identical` verdict was observed
this round, and the lane's close-out gate for these GIR docs is a
probe `identical` from a binary built from this tree. That binary
is blocked fleet-wide by `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`,
whose doc on master at base `6f57a5122` carries no landed fix or
Status (the a20n196 fix lane owns it). Next step unchanged: when
that fix lands, build gb30 from the merged tree, run the part3
test's self-hosted half, and classify the binary `.ci` files with
this test's `classify_ci` / EXPECTED table (part2 owns that
measurement); delete this doc only at that close-out.

## Status (2026-12-14, lane a20n243 round 2, branch `work/a20n243-gir-selfhost-worklist-part2-pa`, base `d7adf44b7`)

Round-2 refresh at a new base; the reference classification pin landed
in `f47259d61` (a20n209) is unchanged and re-verified fresh, and the
binary half is still blocked by the fleet-wide self-host gcc-red
blocker, whose latest landed Status on this base is a20n221 in
`CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` (the `emit_nvidia`
`_f8_*` family and the `myinterpreter.py` `(void *)` double-conversion
family, no landed fix). No `identical` probe verdict is claimed.

Measured fresh this round, on the reference compiler at base
`d7adf44b7`:

- Classification test, run under the doc's gb8 memslot form
  (`tools/memslot.py --gb 8 --label gir-part2-4-3-p1 -- python3
  test_gir_selfhost_worklist_part2_part4_part3_part1.py`): exit 0,
  peak 0.1 GB -- PASS: BINDER=9, DECLINE=17, NEITHER=2, none AMBIG.
  Identical counts to a20n209's landing measurement; the six
  `funcs/28` shapes and the three `binder_bound_*` guards read
  BINDER, every parent-named decline reads DECLINE, and the two
  no-fill controls (`star_only_nonlit`,
  `surplus_pure_dstar_raises`) read NEITHER.
- Pydiff funcs vs CPython, fresh: the part3 test's `reference_half`
  (the six `funcs/28` shapes, `fire.py run` vs `python3`) PASS 6/6.
- `record_binary_shapes.py` remains deleted (landed with the test in
  `f47259d61`); no re-deletion owed.
- One gb30 self-host build attempt (this lane's single attempt;
  admitted after a memslot queue wait with 2 ahead): FAILED, child
  exit 1, peak 17.9 GB, no `mojo_selfhost` produced. First errors,
  verbatim with temp paths redacted, in log order: the link-mode
  inline-module cpp unit fails first --
  `failed to compile link-mode inline-module cpp unit: g++-mp-15
  failed on <tmp>/link_inline_module.cpp (exit 1)`, then
  `:376:18: error: '__mgco_contextlib__run_word_Awaiter' was not
  declared in this scope` (in `_mojoasync_AsyncExitStack___aexit___impl`;
  line moved 374 -> 376 since a20n209) -- then the whole-closure gcc
  compile fails with the two families the blocker doc's a20n221
  Status measured: `mojo/backend_gimple/emit_nvidia.py:110:3: error:
  implicit declaration of function
  'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_init'`
  (likewise `_f8_finish` at :452, `_f8_note_param` at :1389 with
  `:1389:97: error: unexpected RHS for assignment before ';' token`,
  `_f8_target_ctype`/`_f8_check_store` at :1456,
  `_f8_check_operation` at :1478), and `myinterpreter.py:9237:1:
  error: invalid types in conversion to integer` (x3, plus :9288 x1
  and :11983 x2). Compilation failed before any link step, so no
  undefined-symbol section this round. Recorded as measured, not
  re-bisected (lane scope). Probe `identical` therefore not observed.

Retained, not deleted: no probe `identical` verdict was observed
this round, and this doc's close-out gate is a probe `identical`
from a binary built from this tree. Next step unchanged: when the
`CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` fix lands on the merged tree,
build gb30 from that tree, run the part3 test's self-hosted half,
and classify the binary `.ci` files with this test's `classify_ci` /
EXPECTED table (part2 owns that measurement); delete this doc only
at that close-out. No production code changed this round
(measurement refresh only), so no compiled-path stdlib-syntax /
test_gimple re-verification was owed beyond the runs above.

## Status (2026-12-14, lane a20n312 round 3, branch `work/a20n312-gir-selfhost-worklist-part2-pa`, base `fd2aa7d34`)

Round-3 refresh at a new base; the reference classification pin
landed in `f47259d61` (a20n209) is unchanged and re-verified fresh,
and the binary half is still blocked by the post-green self-host
regression. No `identical` probe verdict is claimed, and no gb30
build was spent this round (see the gate below).

Regression check first (the a20n304 bisect lane, branch
`work/a20n304-codegen-selfhost-build-regressed`): its latest dated
Status (round 1, 2026-12-14; doc filed `799c942d9`, scan fix
`b4c7e0669` in `mojo/backend_gimple/emit_infra.py`, Status
`3e199e994`) reports the per-module `emit_calls.py` refusal gone
after the fix, pin `test_codegen_mixed_kind_local.py` 13/13,
`reg-tagged-container-corpus` and `reg-tagged-mixed-readsites`
PASS, and `stdlib-syntax` exit 0 -- but the fleet-form gb30
confirmation from that tree was still pending at its writing.
Verified on this tree: `b4c7e0669` is NOT an ancestor of base
`fd2aa7d34` (`git merge-base --is-ancestor` false), so the fix is
not on master and the regression doc does not report a green
build on master. Per this round's scope gate, no gb30 build was
run.

Measured fresh this round, on the reference compiler at base
`fd2aa7d34`:

- Classification test, run under the doc's gb8 memslot form
  (`tools/memslot.py --gb 8 --label gir-part2-4-3-p1 -- python3
  test_gir_selfhost_worklist_part2_part4_part3_part1.py`): exit 0,
  peak 0.1 GB -- PASS: BINDER=9, DECLINE=17, NEITHER=2, none AMBIG.
  Identical counts to a20n209/a20n243; the six `funcs/28` shapes
  and the three `binder_bound_*` guards read BINDER, every
  parent-named decline reads DECLINE, and the two no-fill controls
  (`star_only_nonlit`, `surplus_pure_dstar_raises`) read NEITHER.
- Pydiff funcs vs CPython, fresh: the part3 test's `reference_half`
  (the six `funcs/28` shapes, `fire.py run` vs `python3`) PASS 6/6
  (gb8 memslot, exit 0).
- `record_binary_shapes.py` remains deleted (landed with the test
  in `f47259d61`); no re-deletion owed.

Still-regressed evidence for this base, from sibling lanes' landed
logs already ancestors of `fd2aa7d34` (no second build spent):
a20n298 (base `ca8f5f81c`, landed `8828b270e`, peak 19.5 GB) and
a20n299 (base `756dfcf8e`, landed `66623db7a`, peak 20.0 GB) each
ran the fleet-form gb30 build with no `mojo_selfhost` produced.
First errors, verbatim (path prefixes stripped), identical in both
logs: `# ERROR: compiling imported module
'mojo.backend_gimple.emit_calls' from
mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in
_lower_outer_closure_call, line 13455): a name bound to a container
or pointer value (container value of C type 'MojoList *') elsewhere
in this function and also to a tagged generator word here cannot
also hold a value of another C type; no representation holds both;
refused`, then the gcc cascade beginning
`mojo/backend_gimple/cpp_core.py:7835:12: error: implicit
declaration of function
'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0'
[-Wimplicit-function-declaration]`. The refused store is still at
`emit_calls.py:13455` on this base, the a20n304 scan fix is not in
this base, and no `emit_calls.py`/`emit_infra.py`/`emit_stmts.py`
change landed between `756dfcf8e` and `fd2aa7d34` (verified: empty
`git log` over those paths), so those sibling logs answer for this
locus on this tree. No sibling/CAS binary was substituted.

Retained, not deleted: no probe `identical` verdict was observed
this round, and this doc's close-out gate is a probe `identical`
from a binary built from this tree. Next step unchanged: when the
a20n304 scan fix (`b4c7e0669`) lands on master and its fleet gb30
confirmation reports green there, build gb30 from that merged
tree, run the part3 test's self-hosted half, and classify the
binary `.ci` files with this test's `classify_ci` / EXPECTED table
(part2 owns that measurement); delete this doc only at that
close-out, with the dangling-refs ratchet kept at zero NEW. No
production code changed this round (measurement refresh only), so
no compiled-path stdlib-syntax / test_gimple re-verification was
owed beyond the runs above.
