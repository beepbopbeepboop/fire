# FORMAL: three `bigbody` image pins in `test_formal_eval_eq_mojo_bridge.py` are stale on master

Found while landing rounds 7-9 of `bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2.md`
(step-2 `_cond` citation) onto master `cbdb0aebb`. All three failures reproduce
identically on a pure-master archive (`git archive cbdb0aebb`, 3 failed / 32 passed
for `-k "not BridgeTypechecks"`), so none is a regression from that landing.

## What ran

`python3 tools/memslot.py --gb 8 --label bridge-file -- python3 -m pytest test_formal_eval_eq_mojo_bridge.py -k "not BridgeTypechecks" -q`

## What failed (all in `TestBridgeSimpset`, all pinning constants of the generated `bigbody` image)

- `test_step_lemma_facts_are_decided_and_decoded_not_recomputed` pins
  `arm64_read_insn bigbody_code 4294968256 = (2847898621 : UInt32) := bigbody_insn_0`.
  Today's emission reads at `4294968960` (word value unchanged); the test's other
  two assertions (`have hw … := by decide`, no per-path `native_decide`) still hold.
- `test_the_code_image_is_read_per_block_not_walked_flat` pins the two-level block
  reader with base `4294968256`. Today's header uses `4294968960`; the reader shape
  itself is unchanged.
- `test_the_decode_lemmas_stop_at_the_executable_region` pins
  `len(listed) == 2377` (2 373 code bytes + RET sentinel). Today's image is 2 376
  listed bytes (2 372 code + sentinel); `_exec_code_limit` on today's code is 1156.

## Expected vs actual

Expected: pins describe today's emission. Actual: base `4294968256` -> `4294968960`
(+704), image 2377 -> 2376 bytes. The emission change behind the drift is not part
of the part2 step-2 landing (verified pre-existing on the master archive above).

## Next step

Re-derive the three pins against today's emission (base 4294968960, listed length
2376, code length 2372), first confirming the base/size derivation is the intended
one and not a symptom of an emitter change worth its own doc. Then:
`python3 tools/memslot.py --gb 8 --label bridge-pins -- python3 -m pytest test_formal_eval_eq_mojo_bridge.py -k "not BridgeTypechecks" -q`
should go fully green (modulo the `expectedFailure` walk pin).
