# GIR self-host worklist part 9 part 2: `digits(n, acc)` in funcs/32 keeps its `MojoList *` type in the self-hosted binary

Split from `bugs/hard/GIR_selfhost_worklist-part9.md` (hard). The reference path already types
`digits`'s `acc` as `MojoList * digits_2f7ad9 (int64_t n, MojoList * acc)`. The self-hosted binary
does not. Parts 1 and 2 of the parent landed earlier; this part is the self-host divergence that
remains, for `funcs/32_recursion_accumulator.py` only. `params/21_early_returns.py` is part 3.

## Goal

Fix the one chain step that differs for `digits:acc` on the self-hosted binary. The step is not yet
known, and this part is not started until it is named. The integrator runs
`python3 tools/selfhost_probe.py chain <dir> digits:acc` (part 1's subcommand) against the built
binary and writes the first differing step into this Goal, with the four values from each side.

Candidates, from the parent's measured chain, in chain order:

1. `container_obs` (`_param_container_obs['digits']['acc']`): the `ListExpr` arm of
   `_static_arg_container` (`mojo/backend_gimple/module_gen.py`, nested near line 21879).
2. `noncontainer_obs` (`_param_noncontainer_obs['digits']`): it must NOT contain `acc`. On the
   reference path it holds only `n`.
3. `container_types` (`_param_container_types['digits']['acc']`): `_gmh_resolve_param_containers`
   (`module_gen.py` ~13084), the `len(_types) == 1` check on the unanimous set.
4. `inferred` (`_inferred_param_types['digits']['acc']`): the `for _fn in _pct` loop in
   `_gmh_reconcile_param_container_kinds` (`module_gen.py` ~12444, the loop near 12502). `_pct` is
   read through `getattr(self, '_param_container_types', None) or {}`.

Fix at the step that differs, and only there. Do not add a second route to `MojoList *`.

## What is already in place (do not redo)

- Default site A, the `int64_t` default that the parent asked to be replaced by call-site
  evidence: `funcs_shared._param_ctype` (`mojo/backend_gimple/funcs_shared.py` ~738). Landed as part 1
  (`42900519d`): it now consults the unanimous call-site container evidence itself before falling to
  `gen._resolve_type(None)`. If the chain shows step 4 empty, look at why reconcile did not write
  the entry; do not add a second consult inside `_param_ctype`.
- Default site B, the veto that declines a container ctype: `_gmi_apply_call_site_param_evidence`
  (`module_gen.py` ~259-460), its `cur is None` arm (`if not (is_bytes or is_cstr or is_double):
  continue`). That veto is deliberate (`f(2.5)` alongside `f([1, 2])`). Do not loosen it without a
  corpus case that needs it.
- The reference oracle (`8d81be0ff`, `test_gir_selfhost_worklist_part9_part2.py`) pins the reference
  answer. It is the comparison target, not the fix.

## Acceptance

- Under the built self-hosted binary, `tools/selfhost_probe.py probe <dir>
  tools/pydiff_corpus/funcs/32_recursion_accumulator.py` reports `identical`.
- `chain` on `digits:acc` shows all four steps equal on both sides.
- The reference output for funcs/32 is unchanged (the fix is in the path both sides share, or is
  gated so the reference never takes the changed arm).
- The `int64_t` default for an untyped parameter with a list call-site is no longer the answer on the
  self-hosted path for `digits`.

## Done when

New test `test_gir_selfhost_worklist_part9_funcs32.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/funcs/32_recursion_accumulator.py`
and asserts the verdict is `identical`. It fails when `SELFHOST_OUT` is unset, and names the variable
in its failure message, the same way `test_gir_selfhost_worklist_part9.py` does.
Run it with `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32`. The
self-host build is the integrator's; the test itself is seconds once the binary exists.

## Notes

- The parent's notes and the readings it records (fourth and fifth rounds) are the list of what was
  ruled out by reading. Do not repeat them. The `.get(k, ())` membership rewrite was ruled out on
  paper, not measured; drop it unless the chain shows `_confident_scalar_locals` non-empty on the
  binary.
- When this part lands, the parent's `test_gir_selfhost_worklist_part9.py` still covers both
  programs. It stays until part 3 lands too; then delete the parent doc in the same commit.
