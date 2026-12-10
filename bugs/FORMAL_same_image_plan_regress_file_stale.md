# FORMAL: `test_regress_9570_same_image_plan.py` is stale — 2 of its 3 rows are red on master, before any 2026-12-09 change

Status (2026-12-09, filed from `bug:FORMAL_call_proof_gen_reds_behind_the_same_image_fix`
triage — the file surfaced while landing the unlinked-BL fix in
`_same_image_call_plan`): measured PRE-EXISTING, not caused by that fix. The
file is NOT registered in `tools/suite.py`, so no gate runs it and the reds are
invisible. Not fixed here: the two rows each need a design decision, and the
file's subject (the plan's followability contract) is formal-lane work.
Re-measured at the LAND onto master (2026-12-09): still 2 failed / 1 passed,
the same two rows — pre-existing under the merged classification too.

## What was run

```
python3 -m pytest -q test_regress_9570_same_image_plan.py
```

and the same file with `_bl_is_same_image_call` monkeypatched back to the
PRE-FIX classification (`tgt is not None and func_entry <= tgt < end`, no
`tgt != pc` case) — both rows fail under BOTH predicates, so the reds predate
the 2026-12-09 unlinked-BL consolidation.

## What was seen

1. `test_one_leaf_call_is_followable` — fixture
   `def helper(n): return n * 2` + `def main(x): return helper(x)`:

       AssertionError: unexpectedly None : the callee at 0x10000078c is not a
       straight-line leaf, because it calls OUT of the image at 0x100000834 …
       (pre-fix message: "calls back into this image at 0x100000834, which is
       RECURSION …")

   `helper` is `n * 2`, and since `20d8bdba1` every multiply carries the
   integer-overflow guard: the callee's body contains the guard's trap arm,
   whose diagnostic ends in the write-helper `BL` (unlinked in the slice).
   `_same_image_call_plan`'s `inner` scan counts EVERY `BL` word in
   `[callee, end)` — including the one in the bounded-stop block that
   `_unfollowable_calls` deliberately excludes ("A `BL` in a block that cannot
   return is not here at all"). So the "leaf" callee is no longer a leaf to
   the plan, and the row's premise has not held since the guard landed.

2. `test_recursion_refused` — fixture
   `def helper(n): if n>0: return helper(n-1); return n` + main calling it:

       AssertionError: 'RECURSION' not found in 'there are 2 calls into the
       same image (0x100000778 -> 0x10000078c, 0x100000860 -> 0x10000078c)
       and two of them target the same callee: …'

   The recursion gives TWO intralocal calls to the SAME helper (main's `BL`
   and helper's self-`BL`), and the plan's duplicate-target check fires
   BEFORE the per-callee inner scan — so the refusal names "same callee",
   not RECURSION. The row's expected sentence is unreachable for this
   fixture shape.

`test_shared_callee_refused` passes (the "same callee" message is what it
wants).

## What was expected

The leaf callee is followed (the row's premise), and the recursion is refused
with the RECURSION sentence — or the file is updated to the contract the plan
actually has, and registered.

## Exact next step

Two decisions, then the file follows:

1. **Should a callee whose only interior `BL`s are in bounded-stop (trap)
   blocks be followable?** The walk already closes a trap arm with the
   `hnone`/trap-stop machinery (the div0 fixture's universal theorem proves
   exactly that shape), and on the normal path the callee's `RET` still
   returns to `call_pc + 4` — so arguably YES, and the fix is for the `inner`
   scan to apply the bounded-stop exclusion `_unfollowable_calls` states (the
   same ONE-rule discipline as `_bl_is_same_image_call`: a second copy of the
   conditions is a second answer). Measure first: with the exclusion, does
   `main -> helper (n*2)` generate a universal theorem that Lean accepts?
   That is a proof-generation behavior change (programs refused today would
   get proofs), so it owes the stdlib/corpus verification, not a light run.
2. **The recursion row**: either the duplicate-target check should run AFTER
   the recursion shape is recognised (a self-call is recursion, not "two
   call sites of one callee" — the messages name different defects), or the
   fixture changes to a recursion the check cannot pre-empt.
3. Whatever lands: register the file in `tools/suite.py` (it is today in no
   bucket, which is how it stayed red), or delete it with the reason.

## Status (2026-12-09, worker bug-formal-same-image-plan-regress-file: PARTIAL)

Landed (row 2, the recursion decision): `_same_image_call_plan` now checks
for recursion BEFORE the duplicate-target check, and the inner scan and that
check read one split, `_callee_calls` (`formal/arm64_proof_gen.py`). A
self-recursive callee is refused with the RECURSION sentence instead of
"two call sites of one callee". No program that was accepted before is
accepted now or refused differently except that message. Measured:
`python3 -m pytest -q test_regress_9570_same_image_plan.py` under
`tools/memslot.py --gb 8` -> 2 passed, 1 failed (`test_recursion_refused` and
`test_shared_callee_refused` pass; `test_recursion_refused` was red before).

Still open (row 1, the leaf decision): `test_one_leaf_call_is_followable`
remains red. `helper(n*2)`'s trap-arm `BL` is counted by the inner scan as an
out-of-image call. Excluding bounded-stop `BL`s there changes which programs
get a universal theorem, so it needs Lean and corpus verification (suite jobs
`formal-*` and `stdlib-dylib`), which a light round does not run. Next step:
apply the exclusion in `_callee_calls` (bounded-stop blocks as
`_unfollowable_calls` defines them), generate the `main -> helper` theorem
with `prove=True`, and check Lean accepts it. Until then the file stays
unregistered.

## Status (2026-12-09, worker bug-formal-same-image-plan-regress-file-2: FIXED, row 1)

Landed (row 1, the leaf decision): a `BL` whose fall-through is a bounded stop
(the `SYS_exit` tail) is no longer counted by the callee scan. The rule is
`_bl_is_bounded_stop_call` in `formal/arm64_proof_gen.py`, read by both
`_unfollowable_calls` and `_callee_calls`, so the two cannot disagree. The
decision was taken from the doc's own next step: the trap-arm `BL` is not a
call out of the image, because the run ends there.

Verification:
- `python3 -m pytest -q test_regress_9570_same_image_plan.py` (memslot 8 GB):
  3 passed. Against a pre-fix HEAD archive, `test_one_leaf_call_is_followable`
  fails with the "calls OUT of the image" refusal.
- `main -> helper(n*2)` with `prove=True`: Lean accepts the generated proof
  (`proof_checked: True`, `proof_sorries: 0`, peak 3.7 GB).
- `python3 -m pytest -q test_formal_call_proof_gen.py` (memslot 8 GB): 311
  passed, 693 subtests passed.

Not done here: the stdlib/corpus verification this change owes (a proof-gen
behaviour change for a callee with a trap-arm `BL`). The integrator runs it.
The file also stays unregistered in `tools/suite.py`, per the worker rules;
registering it is the remaining item (3 above).

## Done when

`python3 -m pytest -q test_regress_9570_same_image_plan.py` passes, in particular
`TestSameImagePlanRegression::test_one_leaf_call_is_followable`.
