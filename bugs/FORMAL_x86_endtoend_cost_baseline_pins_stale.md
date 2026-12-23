# FORMAL x86 endtoend: cost-baseline char pins are stale, gated `formal-x86-cost-baseline` is red

Found while landing the DROP decision for rescue branch
`work/fix-rescue-formal-x86-endtoend-memory-ceiling-over8gb-part-3` (running
the wide_expr family's named tests on master; the LAND decision doc for that
branch is deleted by the same commit). The cost-baseline job is a SEPARATE
artifact from the peak records in
`bugs/mid/FORMAL_x86_endtoend_stale_peak_records_other_stems.md`, but the two share
one root cause: the emitter text moved after the pins/records were last set.

## Symptom

`python3 test_formal_x86_endtoend_hval_cost_baseline.py` on master
(2026-12-23, arm64 macOS / Mach-O, under `tools/memslot.py --gb 8`):
**2 failures**, both a `chars` mismatch against `PINNED`:

- `test_wide_expr`: pinned 385659, measured **385818** (+159)
- `test_list_literal_index`: pinned 311396, measured **311393** (-3)

Every OTHER pinned field (`hval`, `hmem`, `hs`, `hstep`, `hdec`, `hcnt`,
`cells_hval`, `peel_*`, `by_decide`, `x86_eff_addr`, image fields) is
unchanged -- only the char count moved. The measured texts are exactly the
current emitter output:

- `wide_expr`: 385818 chars, sha256 `3015a50130be8a58...` (the same text the
  fresh peak record from `d6a2b1852` carries)
- `list_literal_index`: 311393 chars, sha256 `722eefc028574f8a...` (the
  stale-records doc lists this as the current `list_literal_index` text)

The job is gated: `formal-x86-cost-baseline` is in the `proofs` and `x86`
buckets (`tools/suite.py`), `mem='tiny'`, and carries **no `expect=` marker**
-- its registration comment still asserts "both pins are current ... the
driver is green under them", which was true when written (2026-12-12/14) and
is no longer. So the gate is red on master with no marker absorbing it.

## Expected

Each stem's measured text metrics equal its `PINNED` entry, OR the pins are
updated in the same commit as the emitter change that moved the text (the
test's own message: "if the change is deliberate, update PINNED in
test_formal_x86_endtoend_hval_cost_baseline.py in the same commit").

## Root cause is shared, not new -- do NOT re-investigate it here

Why the emitter text moved is already an open question in
`bugs/mid/FORMAL_x86_endtoend_stale_peak_records_other_stems.md` ("Open
question"): the commits between the old pins/records and now include codegen
changes (e.g. `81d48f874`, `501b48c30`, `e95a9397a`), and "if the move is a
regression rather than an intended change, that needs its own look." The
cost-baseline drift is a downstream symptom of that same move. Resolve the
text-move question ONCE (in the stale-records doc's locus); do not fork the
investigation into two docs.

## Next step (exact)

1. Settle the text-move question first (stale-records doc's Open question):
   is the current `wide_expr` / `list_literal_index` text intended?
2. If INTENDED: update `PINNED` in
   `test_formal_x86_endtoend_hval_cost_baseline.py` to the measured values
   (wide_expr chars 385818, list_literal_index chars 311393, Mach-O shape;
   re-measure the ELF shape on Linux for `_ELF_PINS` if that table is kept
   current), update the stale "pins are current" registration comment in
   `tools/suite.py`, and re-run the test green. Note the structural counts
   are unchanged, so this is a char-count-only pin refresh.
3. If a REGRESSION: fix the emitter; do NOT touch the pins (they are
   correctly catching the regression).
4. Verify: `python3 tools/memslot.py --gb 8 --label cost -- python3
   test_formal_x86_endtoend_hval_cost_baseline.py` -> 2 passed.

Do not blindly update the pins before step 1: that would bless a possible
regression, which is exactly what the char pin exists to prevent.