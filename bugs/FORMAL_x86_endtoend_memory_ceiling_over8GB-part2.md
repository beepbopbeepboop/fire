# FORMAL x86 endtoend memory ceiling over 8GB: name list_literal_index peel facts once

Part 2 of bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB.md (see its SPLIT line).
Depends on part 1 (the baseline pin this part updates).

## Goal

Reduce the per-step `hval` chain cost for `list_literal_index` by the parent
doc's step 1 applied to the one stem that peels: in
`formal/x86_64_endtoend_test.py`, `_abs_peel` (the `mem_read_bytes_write_same`
/ `_above` / `_below` rewrites) is called from `emit_value_facts` at every
store step, and each application re-spells its address pair and re-proves its
side condition inline as `(by decide)`. Measured on the generated text
(2026-12-08): 108 peel applications, only 81 distinct
(kind, store address, cell) triples — every duplicate re-elaborates the same
`addr + 8 ≤ cell` / `cell + 8 ≤ addr` decision and re-normalizes the address
term at every step on the long path.

Emit each distinct peel fact ONCE as a named, quantified fact (the shape
already used for the leaf `key` lemma in `emit_terminates`:
`have hpeel<j> : ∀ m v, mem_read_bytes (mem_write_bytes m <addr> v 8) <cell> 8
= mem_read_bytes m <cell> 8 := fun m v => mem_read_bytes_write_above …`), and
have every `rw […]` peel cite the name instead of the inline application.
The `_same` case keeps its value/mask reading; only the repetition is removed.
Touch only `_abs_peel` / `emit_value_facts` and the walk's name supply — not
`_tracked`, not the `hval` conjuncts, not `_MEM_LEMMAS`.

Target arithmetic (parent doc): `list_literal_index` peaked at 6963 MB; it
fits `PROOF_MEMORY_MB` only at a measured peak ≤ 6554 MB
(`proof_ceiling_mb(6554) == 8192`, `proof_ceiling_mb(6555) is None`). This
part's text test cannot measure the peak — part 4 re-measures — but it must
remove every duplicate peel elaboration so part 4 has a chance.

## Acceptance

Regenerated `list_literal_index` text: each distinct peel triple appears as
exactly one named quantified fact, no peel triple is spelled inline twice, and
the inline `(by decide)` peel side-condition count drops from 108 to the
81 distinct triples (each proved once, inside its named fact). The `hval`
facts are otherwise unchanged: still 94 `hval`, still 940 cell conjuncts, same
cell values — this part changes how peels are cited, not what is stated. The
part-1 baseline pin is updated in the same commit (peel counts move; nothing
else does).

## Done when

Test: `test_formal_x86_endtoend_peel_named_once.py` (new, text-only emission of
`list_literal_index.mojo`, beside `test_formal_x86_64_endtoend_memory_ceiling.py`)
Command: `python3 test_formal_x86_endtoend_peel_named_once.py`
(Fails today: 108 inline peel applications, 81 distinct, no named peel facts.)
