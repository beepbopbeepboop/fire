SPLIT: FORMAL_x86_endtoend_list_literal_index_free_variables-part1, FORMAL_x86_endtoend_list_literal_index_free_variables-part2

# FORMAL x86 endtoend: list_literal_index's generated proof is refused by `decide` (free variables)

## Symptom, measured 2026-12-10

    python3 tools/measure_proof_peaks.py list_literal_index

    list_literal_index: lean exited 1 after 4683.7s (4915 MB peak); it said:
      .../list_literal_index.lean:2879:8: error: Expected type must not contain
      free variables
    list_literal_index: rc=1 peak=4915 MB wall=4683.7s

The 4915 MB figure is NOT a measurement of what the proof costs, and it must not
be entered in `formal/lean.py::PROOF_MEMORY_MB`. Lean exited 1 on an elaboration
error partway through the file, so the peak is how far it got before refusing,
not the peak of a file that elaborates. (The measurement harness now refuses to
record a wall-killed peak, and reports the Lean error that caused a non-zero
exit; see `tools/measure_proof_peaks.py`.) The memory question stays open until
the generated text elaborates. What the stem hits now is a real Lean error in
the generated text, not a memory ceiling.

The error is the last line of the `hval40` fact's proof
(`formal/x86_64_endtoend_test.py::emit_value_facts`):

    have hval40 : s40.rax = 0 ∧ … := by
      simp [hs40, hval39, x86_get_reg, x86_set_reg, x86_rex_b, x86_rex_r,
            x86_shift_post, x86_set_flag4, hmem40]
      <;> decide

`decide` refuses a goal whose type still carries a free variable, i.e. that
`simp` did not close the conjunction for `s40`. The first guess here — that "one
of the `mem_read_bytes` equalities is left symbolic" — was WRONG: the memory
conjuncts close, and the leftover is the register fields, which are projections
through a symbolic `x86_shift_post` count. See `## What was actually wrong`.
The class is the one `bugs/OPEN_WORK.md` §A3 describes ("
`decide` reports `Expected type must not contain free variables`"), but §A3's
cases are wrapped in `try (… all_goals sorry)` and counted; `emit_value_facts`
emits a bare `<;> decide`, so here the same class is FATAL and the whole file
fails.

Why it surfaced only now: before the cost reductions the file died of kernel
memory consumption at 6963 MB and never got far enough to reach step 40.

## Why this is not the 1500 s corpus bound

The corpus job would fail this stem either way: it takes 4683 s, far past
`formal/lean.py::PROOF_WALL_S = 1500`. But the wall kill is what the corpus
reports; this error is what happens when it is allowed to finish. Both have to
be fixed before the stem is `PROVED`, so do not treat "it no longer exceeds
memory" as done.

## Next step

**Steps 1-3 are DONE in the 2026-12-10 fix below (step 3's pins are
`test_formal_x86_endtoend_shift_count_literal.py` and, since the ind-2
round, `test_formal_x86_endtoend_shift_count_elaborates.py`, which pins
that the three blocks actually elaborate in Lean); step 4 is what
remains.** Keep the list as the reasoning the fix was checked against.

1. Reproduce without Lean, in seconds: emit the termination text for
   `formal/examples/list_literal_index.mojo` (`compile_formal(..., arch="x86_64")`
   then `emit_terminates`) and read the `hval40` fact around line 2879 (the
   generated file has 5529 lines; the `hval39` proof just above it applies
   `x86_mem_fact_shift_imm8_shl _ _ _ _ _ _`, and `s40` is the step after a
   `shl`).
2. Decide which of the two honest fixes applies:
   - the `simp` set for this form is missing the fact that closes the read
     (a `_SIMP_FORMS` row / the `hmem` fact for the shift), or
   - the fact is genuinely symbolic here and `emit_value_facts` must mark it
     the way the step lemmas do, so it elaborates with a COUNTED hole instead
     of an error. Do not paper over it with an unconditional `sorry`: a hole
     counts only where the emitter admits the fact is not proved.
3. Pin it with a text-level test next to
   `test_formal_x86_endtoend_peel_named_once.py` (the hval facts are generated
   text, so this is checkable without Lean), then measure once more; the peak
   will move but stays far under the 8192 MB ceiling.
4. When the file elaborates, re-check `wide_expr` (still over the ceiling) and
   update the `formal-x86-endtoend` `expect=` marker's count in the same commit
   as the run that shows the new verdict.

## What was actually wrong (diagnosed 2026-12-10)

Not a `mem_read_bytes` equality — the memory conjuncts close, because `hmem40`
rewrites `s40.mem` to `s39.mem` outright and `hval39` supplies every cell. The
residual goal is the REGISTER fields:

    (if (rc 4294969614).toNat &&& 63 = 0 then { … } else { … }).rax = 0 ∧ …

`x86_step_shl_imm8` concludes with the model's
`x86_shift_post s (…) 4 (…) ((code (m + 3)).toNat &&& 63)` — the count is a READ
OF THE IMAGE in the lemma — so `hs40`, derived from that lemma, states the
successor with a symbolic count, while `_SUCCS` (and `x86_mem_fact_*`) spell
the literal `raw[3] &&& 63`. `x86_shift_post` branches on `k = 0`, so each
projection out of the symbolic successor is an `ite` the simplifier distributes
into the record update without resolving, and `decide` refuses the remaining
goal before it evaluates the (closed) proposition, because a branch of the
`ite` still mentions `s39`: `Expected type must not contain free variables`.
The same shape hits steps 59 and 85 (`hval60`, `hval86`), which the run never
reached — Lean reported the first error only.

The fix is at the source, and it is neither of the two options above: the walk
now states the count about the image (`hcnt{k} : (rc (m + 3)).toNat &&& 63 =
<count>`, proved from `rc`'s own definition by the file's `_BYTES` spelling)
and rewrites the lemma's conclusion with it BEFORE deriving `hs{k+1}`, so the
step equation — and every fact that cites it — carries the literal `_SUCCS`
already assumes. See `formal/x86_64_endtoend_test.py`'s `_shift_count`,
`_shift_count_fact` and the walk's `hcnt` emission.

## Done when

`python3 test_formal_x86_endtoend_shift_count_literal.py` — text-only: every
shift step of `list_literal_index` states its count, the count agrees with the
byte the generated file's own `all_bytes` fact gives for `m + 3` (masked to six
bits), the step equation rewrites it in, and the count fact is proved rather
than admitted. It fails before the change (no `hcnt` facts and no rewrite).

This test proves the MECHANISM, not the elaboration. The evidence that the
generated text elaborates is a Lean probe on the emitted block itself: the
verbatim lines from the step's `obtain` through the `hval{k}` proof, with the
real `x86_step_shl_imm8` application supplying the symbolic successor, typecheck
for `k = 40, 60, 86` in ~3.3 s each (`formal.lean.check_proof`, under
`tools/memslot.py --gb 8`). The full 5529-line file is still unmeasured.

`python3 test_formal_x86_endtoend_shift_count_elaborates.py` — the probe
above, landed as a durable test: for every shift step it assembles a
standalone theorem from the generated file (its header, its
`x86_mem_fact_*` theorems, the `all_bytes` and predecessor `hval`
STATEMENTS as binders, the real step-lemma application with `sorry` side
conditions, then the verbatim block) and elaborates it via
`_run_lean`. It passes in ~5 s for all three steps, and its negative
control — the same probe with the `rw [hcnt{k}]` line removed —
reproduces the original `Expected type must not contain free variables`
error, so it is sensitive to the bug rather than vacuous.

## Status

- Filed 2026-12-10 from the part-2 re-measurement of
  `FORMAL_x86_endtoend_memory_ceiling_over8GB-part4`: peak 4915 MB at returncode
  1 and wall 4683.7 s, with the exact Lean error above. The 4915 MB peak is
  from a refused run and was not entered in `PROOF_MEMORY_MB`. Two measurement runs agree on the error; the first (3165.2 s,
  5018 MB) predates the harness change that prints why a stem exited non-zero,
  so it recorded only the returncode.
- 2026-12-10, FIX LANDED (not yet verified on the whole file). The diagnosis
  above replaces the doc's first guess; the fix is the walk's `hcnt{k}` count
  fact and the `rw` that makes `hs{k+1}` carry the literal count. Landed with:
  the new text test `test_formal_x86_endtoend_shift_count_literal.py` (passes;
  it fails on the pre-change emitter, which emits no `hcnt` at all); the cost
  pin in `test_formal_x86_endtoend_hval_cost_baseline.py` (`list_literal_index`
  chars 307717 -> 308161, new `hcnt: 3`; `wide_expr`/`wide_recv` generated text
  is byte-identical, and `wide_expr`'s `hcnt: 0` is the pin that says so); and
  the removal of `_SHIFT_SUCC`, the dead `$sh` predecessor of the three live
  `_SUCCS` shift rows.
  Evidence, not proof: the verbatim emitted blocks for `hval40`, `hval60` and
  `hval86` typecheck against `X86.olean` (see `## Done when`), and
  `test_formal_sweep_truth.py` (148), `test_formal_successor_coverage.py`,
  the peel/hmem/fork-hval/cost-baseline/memory-ceiling tests and
  `test_formal_x86_64_call_tree.py` all pass.
  STILL OPEN, and the reason this doc is not deleted: the full step is
  `python3 tools/measure_proof_peaks.py list_literal_index` alone under the
  memslot wrapper (~26-78 minutes, 8 GB), which is a heavy run and was NOT
  done here. It must show the file elaborating (or a later, different error);
  then update the `formal-x86-endtoend` `expect=` count, decide the
  `PROOF_MEMORY_MB` entry with `proof_ceiling_mb(peak)` as part4-part2's
  acceptance says, and delete this doc in the commit that records the run.
- 2026-12-10, ind-2 round: the probe evidence above is no longer prose —
  it is landed as `test_formal_x86_endtoend_shift_count_elaborates.py`
  (see `## Done when`), in the same commit as this entry. Re-measured
  here, under `tools/memslot.py --gb 8`: the named text test passes
  (4 tests), the touched cost-baseline pin passes (2 tests), and the new
  elaboration test passes (2 tests / 3 shift blocks, ~5 s, 1.4 GB peak);
  with the `rw [hcnt39]` line removed from its probe the original
  free-variables error returns, which is the negative control. No
  emitter change in this round, so no generated text moved.
  STILL OPEN, unchanged: the whole-file measurement is a heavy run a
  light worker does not do (it wraps `lean` in its own
  `memslot --gb 8` internally). The integrator's exact steps are
  (1) `python3 tools/measure_proof_peaks.py list_literal_index`, then
  (2) the `formal-x86-endtoend` suite job, which shows the corpus verdict
  under the 1500 s / 6144 MB defaults the measurement does not use;
  then the `expect=` count, the `PROOF_MEMORY_MB` decision via
  `proof_ceiling_mb(peak)`, the `wide_expr` re-check, and this doc's
  deletion — all in the commit that records those runs.
