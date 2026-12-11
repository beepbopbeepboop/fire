# GIR self-host worklist part 9 part 3: `first_negative(items)` in params/21 keeps its untyped `items` as a list in the self-hosted binary

Split from `bugs/hard/GIR_selfhost_worklist-part9.md` (hard). The parent's acceptance names two corpus
programs. Part 2 covers `funcs/32_recursion_accumulator.py` (`digits`). This part covers
`params/21_early_returns.py` (`first_negative(items)`, an untyped list parameter), which the parent
measured only as "also a list" on the reference path. Its self-host chain was never read.

## Goal

Make `first_negative`'s untyped `items` parameter keep its list type under the self-hosted binary. Run
part 1's `chain` subcommand on it first, because the step that differs may be the same one part 2 finds
for `digits:acc` (then this part only needs its own test to pass once part 2 lands), or a different one.

## Acceptance

- `python3 tools/selfhost_probe.py chain <dir> first_negative:items --file
  tools/pydiff_corpus/params/21_early_returns.py` shows all four steps identical on both sides, after
  this part's change.
- Under the built self-hosted binary, `tools/selfhost_probe.py probe <dir>
  tools/pydiff_corpus/params/21_early_returns.py` reports `identical`.
- The reference output for params/21 is unchanged.

## Done when

New test `test_gir_selfhost_worklist_part9_first_negative.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/params/21_early_returns.py` and
asserts the verdict is `identical`. It fails when `SELFHOST_OUT` is unset and names the variable.
Run it with `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_first_negative`.

## Notes

- Ordering: start after part 2 is landed, or with part 2's `chain` reading in hand. If the reading is
  the same step as part 2's, do not fix it twice: part 2's commit should already make this program
  `identical`, and this part then lands only its test and deletes this doc.
- If it differs at a step part 2 did not touch, fix it at that step, in the same way part 2 is
  required to: one place, no second route to the container type.
- The parent's `test_gir_selfhost_worklist_part9.py` runs both programs and stays until this part and
  part 2 have both landed; then delete the parent doc in the same commit as the last of them.

## Status (2026-12-11, worker part9-part3): reference chain measured, test landed, self-host step still unread

Landed in this round (coverage, no compiler change):
- `test_gir_selfhost_worklist_part9_first_negative.py`: the Done-when test. With `SELFHOST_OUT`
  unset it fails and names the variable (verified). With it set it runs
  `tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/params/21_early_returns.py`
  and requires exit 0 and an ` identical ` verdict. It has NOT been run against a binary here.
- `test_gir_selfhost_worklist_part9_part3.py`: a second reference-path pin for
  `first_negative:items` (the trace landed in `12cae84a2`; this pins its output on params/21).
  Passes on the reference path (`python3 -m unittest test_gir_selfhost_worklist_part9_part3`, OK).

### Reference reading for params/21 (measured here, `fire.py --dump-full`, `GMH_PARAM_CHAIN=first_negative:items`)

    PARAM-CHAIN first_negative.items container_obs=['MojoList *'] noncontainer_obs=[] container_types='MojoList *' inferred='MojoList *'

How this differs from digits (the part-2 reading):

- All three call sites of `first_negative` are list literals in `main()` (`[]`, `[3, 0, -2, -9]`,
  `[1, 2]`). There is no forwarding call, so the parent doc's forwarding hypothesis
  (`digits(n // 10, acc)`) does not apply here at all.
- `noncontainer_obs` is empty, not `['n']`, so step 2 contributes nothing on the reference path.
- The whole answer comes from step 1: the `ListExpr` arm of `_static_arg_container`
  (`mojo/backend_gimple/module_gen.py` ~23231), which returns `'MojoList *'` before it touches
  any caller state or the `_fn_by_name` capture.

Consequence for the fix: digits and first_negative both reach the container answer through the
same literal arm. If the binary's step 1 is wrong, it is wrong for both programs, and the fix
belongs in that one place, shared with part 2. If step 1 matches on the binary, the difference
is at step 3 or 4, and the two parts may need different steps. That is the reading the integrator
must make, not this part.

### Decision and plan for the integrator (needs the self-host binary; not built here)

The binary is the only place the self-host values exist. This round did not build it (about 15 min,
10 GB, the integrator's run). `chain` (part 1) is not on master yet, so read the trace directly:

1. Build: `python3 tools/selfhost_probe.py build <dir>`.
2. On the binary, run the program with the same trace on:
   `GMH_PARAM_CHAIN=first_negative:items <dir>/mojo_selfhost run --dump-full 21_early_returns.py`
   (copied to a scratch dir), and take the `PARAM-CHAIN first_negative.items ...` line from stderr.
   Compare field by field with the reference line above. Also run the same for `digits:acc` to
   compare with part 2's reading.
3. Take the first differing field and act on it (chain order):
   - `container_obs` differs: the literal arm did not fire on the binary, or the call-site loop in
     `main()` was not walked. Read `_static_arg_container` and its call loop (~22380-22430).
   - `container_obs` equal, `noncontainer_obs` non-empty: something was recorded as a non-container
     argument for `first_negative`. Read `_gmh_is_noncontainer_arg` and `_confident_scalar_locals`.
   - `container_types` differs (None while obs is set): `_gmh_resolve_param_containers`, the
     `len(_types) == 1` check on the unanimous set (~13084).
   - `inferred` differs (None while types is set): the `for _fn in _pct` loop in
     `_gmh_reconcile_param_container_kinds` (~12444-12502), which reads `_pct` through
     `getattr(self, '_param_container_types', None) or {}`.
4. If all four fields match on the binary but `probe` still reports DIFFERENT, the defect is not in
   the chain. It is at step 5, `funcs_shared._param_ctype` (~738), or in the emitted signature. Then
   this doc's goal cannot be met by a chain fix. Report that and file the new step.
5. Whatever step is fixed, fix it in one place, with no second route to `MojoList *`. Do not loosen
   the `cur is None` veto in `_gmi_apply_call_site_param_evidence` (part 2's note).

Done when: the `probe` verdict is `identical` on the binary, both
`test_gir_selfhost_worklist_part9_first_negative.py` (with `SELFHOST_OUT`) and
`test_gir_selfhost_worklist_part9_part3.py` pass, and then `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet` in that same commit. The parent
`test_gir_selfhost_worklist_part9.py` stays until part 2 also lands.

Not established by this round: any self-host value. Nothing about the binary is claimed here.
