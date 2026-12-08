# FORMAL x86 endtoend memory ceiling over 8GB: name wide_expr per-form memory facts once

Part 3 of bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB.md (see its SPLIT line).
Depends on part 1 (the baseline pin this part updates).

## Goal

Reduce the per-step chain cost for `wide_expr` by the parent doc's step 1
("reduced once and named") applied to the shape this stem actually has. It has
essentially no `hval` chain (5 facts, 0 peels) — its cost is 178 hs/hstep
steps, of which 155 register-only steps each prove
`have hmem{k} : s{k}.mem = s{k-1}.mem` with the identical text
`rw [hs{k}]; all_goals first | rfl | simp only [<the 8 _MEM_LEMMAS>]`
(155 identical lines, 1 distinct, measured 2026-12-08), and successor simp
sets that mention `x86_eff_addr` 1071 times. Every step re-derives the same
projection through the same successor wrapper.

Emit, once per distinct register-only FORM in `wide_expr`, a named quantified
memory-invariance fact in the generated proof (stated over the form's own
successor template from `_SUCCS`, proved once with the existing
`_MEM_LEMMAS` simp only), and make each `hmem{k}` a one-line application of
its form's named fact instead of a fresh `simp only` over the whole lemma
list. Touch only the `hmem` emission in `emit_terminates`' walk (and, if the
form templates need it, a small helper beside `_MEM_LEMMAS`); do not touch
`_abs_peel`, `_tracked`, the `hval` conjuncts, or the step lemmas.

Target arithmetic (parent doc): `wide_expr` peaked at 7987 MB; it fits
`PROOF_MEMORY_MB` only at a measured peak ≤ 6554 MB
(`proof_ceiling_mb(6554) == 8192`, `proof_ceiling_mb(6555) is None`), an
~18% reduction. This part's text test cannot measure the peak — part 4
re-measures — but it must remove the per-step repetition so part 4 has a
chance. If a register-only form's successor cannot be stated as a quantified
fact, that form is a blocker to report in this part, not a silent fallback
to the old per-step proof.

## Acceptance

Regenerated `wide_expr` text: one named memory-invariance fact per distinct
register-only form present in the stem; every one of the 155 `hmem{k}` facts
cites its form's named fact; no `hmem` proof re-lists `_MEM_LEMMAS` (the
repeated identical simp-only line count drops from 155 to the number of
distinct forms, each spelled once in its named fact's proof). Step/fact
structure is otherwise unchanged: still 178 hs/hstep, 155 hmem, 5 hval, same
successor terms. The part-1 baseline pin is updated in the same commit
(hmem-line and `x86_eff_addr` counts move as the named facts dictate; the
structural counts do not).

## Done when

Test: `test_formal_x86_endtoend_hmem_named_once.py` (new, text-only emission of
`wide_expr.mojo`, beside `test_formal_x86_64_endtoend_memory_ceiling.py`)
Command: `python3 test_formal_x86_endtoend_hmem_named_once.py`
(Fails today: 155 identical per-step `simp only [_MEM_LEMMAS]` hmem proofs,
no named per-form facts.)
