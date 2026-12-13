# FORMAL: cleanup `bigbody_proof` registration bug docs and citations

Part 3 of 3 of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`.
Depends on parts 1 and 2 being complete (registration applied, boundary verified).

## Goal

Delete the original hard doc and its part docs now that the work is done, and
run the ratchet to fix any dangling citations to the deleted docs.

## Acceptance

- `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md` is deleted
- `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1.md` (already deleted) stays deleted
- `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md` is deleted
- `python3 tools/dangling_doc_refs.py --ratchet` passes (no new citations to deleted docs)

## Steps

1. Verify parts 1 and 2 are complete (registration committed, boundary test green).
2. `git rm bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`
3. `git rm bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`
   (part 1 was already deleted)
4. Run `python3 tools/dangling_doc_refs.py --ratchet` and fix any citation it
   names (rewrite to name the bug by symptom/commit, or delete the sentence).
5. Commit the deletions and ratchet fixes together.

## Done when

    python3 tools/dangling_doc_refs.py --ratchet

Fast tier (pure Python, ~1 s). Must exit 0 with "no file gained a citation"
message.

## Status

Filed 2026-12-12 by the replan of
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`.
Blocked on parts 1 and 2.