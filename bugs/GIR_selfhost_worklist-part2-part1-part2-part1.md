# GIR self-host worklist part 2 part 1 part 2 part 1: the `full_arg_pairs` mixed-kind refusal blocking the static pair measurement

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). The parent doc's
static half compiles all of `mojo/backend_gimple/emit_calls.py` with
`gimple_codegen.compile_to_gimple(..., do_imports=False)` and reads the
unknown-arity pair's producer/consumer shape from the emitted C. At HEAD
(measured 2026-12-14, this branch) that compile never reaches the assertions:
it refuses on an unrelated name in `_lower_outer_closure_call`.

## Goal

Reduce the `full_arg_pairs` refusal to a minimal case in
`test_codegen_mixed_kind_local.py`, fix it at the correct locus, and thereby
unblock the parent doc's whole-file static measurement (its sibling part 2 in
this split re-pins the assertions once the file compiles again).

Measured at HEAD:

    RuntimeError: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455):
    a name bound to a container or pointer value (container value of C type
    'MojoList *') elsewhere in this function and also to a tagged generator
    word here cannot also hold a value of another C type; no representation
    holds both; refused

from `python3 tools/memslot.py --gb 8 -- python3
test_gir_selfhost_worklist_part2_part1_part2.py` (0 tests run, error in
`setUpClass`, ~27 s, 0.7 GB peak). The same refusal, at the same line, is
already recorded as the fleet self-host build's first blocker in
`bugs/hard/GIR_selfhost_worklist-part4-part3-part3.md` (the build's first
diagnostics) and `bugs/GIR_selfhost_worklist-part7-part3.md`. This part owns
the minimal-repro/classifier fix for the shape; those docs own the build
verdicts that depend on it. If the fleet lane lands a fix for this refusal
first, this part closes by adding the regression case below and verifying —
do not re-fix a landed fix.

## The locus

`_lower_outer_closure_call` (`mojo/backend_gimple/emit_calls.py:13412-13458`
at HEAD):

- the `if ci.env_struct:` arm binds `full_arg_pairs` to the list concat
  `[(f'{ci.env_struct} *', _build_outer_closure_env(gen, ci))] + arg_pairs`
  (line 13453, a container binding);
- the `else:` arm binds the same name to bare `arg_pairs` (line 13455, the
  refused store — the classifier treats that copy as a tagged generator
  word).

`arg_pairs` at that point may come from `_try_lower_closure_spread`
(13166, unannotated return, `None` or a list), `_try_expand_closure_star_args`
(13272, likewise), the `[gen.lower_expr(a) for a in node.args]` comprehension
(13444), and is then rebound by `_bind_closure_kwargs` (13449) and
`_pack_closure_star_slots` (13450), both of which return `arg_pairs`. The
classifier lives in `mojo/backend_gimple/emit_infra.py`
(`mixed_value_locals` at 6193, `tagged_mixed_name` and its shared pre-scan at
5881/6236). Precedent fixes of this exact refusal family, with regression
cases in `test_codegen_mixed_kind_local.py`:
`none_then_tuple_destructure_copied_to_container` (line 132) and
`none_only_copy_into_container_name` (line 154). The parent doc's Status
records both.

## Acceptance

- A new minimal case in `test_codegen_mixed_kind_local.py` reproduces the
  shape (a name bound to a list-concat/container in one arm and to a bare
  copy of a possibly-`None`-or-tagged-call-result name in the other, read
  afterwards) and its compiled stdout equals CPython's. Reduce first:
  try the copy-of-`None`-or-call-result spelling before the full
  closure-call shape, mirroring the precedent cases.
- The fix is at the measured locus only: the classifier
  (`mixed_value_locals` / `tagged_mixed_name` in `emit_infra.py`) if the
  minimal case shows a name the classifier mis-declares, or the local's
  shape in `_lower_outer_closure_call` if the name genuinely holds both
  representations. No parallel representation, no importer special case.
- `gimple_codegen.compile_to_gimple(<emit_calls.py>, do_imports=False)` no
  longer refuses at `full_arg_pairs`: running the parent doc's test gets
  past `setUpClass` (its producer/consumer assertions are sibling part 2's
  job and may legitimately fail until that re-pin lands; record which).

## Done when

`test_codegen_mixed_kind_local.py` with the new case added — every case's
compiled stdout equals CPython's (the file's own verdict):

    python3 tools/memslot.py --gb 8 --label part2-part1-part2-part1 -- python3 test_codegen_mixed_kind_local.py

If `mojo/backend_gimple/*` is touched, the stdlib compile verdicts are owed
per `CLAUDE.md`'s verification policy (integrator-gated; do not run the
gate from the worker).
