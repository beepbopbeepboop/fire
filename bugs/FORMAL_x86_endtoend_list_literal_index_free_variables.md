# FORMAL x86 endtoend: list_literal_index's generated proof is refused by `decide` (free variables)

## Symptom, measured 2026-12-10

    python3 tools/measure_proof_peaks.py list_literal_index

    list_literal_index: lean exited 1 after 4683.7s (4915 MB peak); it said:
      .../list_literal_index.lean:2879:8: error: Expected type must not contain
      free variables
    list_literal_index: rc=1 peak=4915 MB wall=4683.7s

The memory part of this file is fixed: the 2026-11-24 record was peak 6963 MB
and it did not fit; after the part-2/part-3 cost reductions the fresh record is
peak 4915 MB, `proof_ceiling_mb(4915) = 6144` (the corpus default), and the stem
is now in `formal/lean.py::PROOF_MEMORY_MB`. What it hits now is not memory. It
is a real Lean error in the generated text.

The error is the last line of the `hval40` fact's proof
(`formal/x86_64_endtoend_test.py::emit_value_facts`):

    have hval40 : s40.rax = 0 ∧ … := by
      simp [hs40, hval39, x86_get_reg, x86_set_reg, x86_rex_b, x86_rex_r,
            x86_shift_post, x86_set_flag4, hmem40]
      <;> decide

`decide` refuses a goal whose type still carries a free variable, i.e. that
`simp` did not close the conjunction for `s40` — one of the `mem_read_bytes`
equalities is left symbolic. This is the class `bugs/OPEN_WORK.md` §A3
describes ("for a function that spills its argument … `decide` reports
`Expected type must not contain free variables`"), but §A3's cases are wrapped
in `try (… all_goals sorry)` and counted; `emit_value_facts` emits a bare
`<;> decide`, so here the same class is FATAL and the whole file fails.

Why it surfaced only now: before the cost reductions the file died of kernel
memory consumption at 6963 MB and never got far enough to reach step 40.

## Why this is not the 1500 s corpus bound

The corpus job would fail this stem either way: it takes 4683 s, far past
`formal/lean.py::PROOF_WALL_S = 1500`. But the wall kill is what the corpus
reports; this error is what happens when it is allowed to finish. Both have to
be fixed before the stem is `PROVED`, so do not treat "it no longer exceeds
memory" as done.

## Next step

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

## Status

- Filed 2026-12-10 from the part-2 re-measurement of
  `FORMAL_x86_endtoend_memory_ceiling_over8GB-part4`: peak 4915 MB (fits,
  entered at 6144 MB), returncode 1, wall 4683.7 s, and the exact Lean error
  above. Two measurement runs agree on the error; the first (3165.2 s,
  5018 MB) predates the harness change that prints why a stem exited non-zero,
  so it recorded only the returncode.
- 2026-12-10 (round bug-land-formal-x86-endtoend-memory-ceil-7, planning round,
  no Lean run): text-level reproduction of the failing step, no Lean.
  `formal.x86_64_endtoend_test.emit_terminates('formal/examples/list_literal_index.mojo')`
  returns 5529 lines in about a second (under `memslot --gb 8`, peak 0.0 GB). The
  failing block is at lines 2862-2878 of that text:
  - `hval40` states 16 conjuncts: `s40.rax`, `s40.rsp`, `s40.rbp`, `s40.r10`,
    `s40.r11`, `s40.r12`, and 10 `mem_read_bytes s40.mem <addr> 8` cells. The
    addresses and values are the same as `hval39`'s 16 conjuncts (lines 2817-2830),
    with `39` replaced by `40`.
  - Its proof is `simp [hs40, hval39, x86_get_reg, x86_set_reg, x86_rex_b,
    x86_rex_r, x86_shift_post, x86_set_flag4, hmem40] <;> decide`. The `hmem40`
    rewrite maps `s40.mem` to `s39.mem`, and `hval39` then supplies the cells.
  - The step is `x86_step_shl_imm8 s39 rc 4294969611 72 224 0` (line 2855).
    The `hval39` proof at the step before uses the simp set without
    `x86_shift_post` and `x86_set_flag4`. So the only simp-set difference is the
    shift lemmas, and the flags they produce are not among the conjuncts.
  What this round did NOT establish: which conjunct is left symbolic. The
  free-variable error needs the residual goal after `simp`, and that needs an
  elaboration of the file up to line 2879, which is the 4683 s run. So the
  root cause is not yet identified, and no fix is landed.
  Next step, unchanged from above, with the Lean run it needs:
  1. Run `formal/build.py` lean elaboration of ONLY the `hval40` block against
     the built ProofLib (no full file), with `trace.Meta.Tactic.simp` or by
     replacing `<;> decide` with `trace_state` (in a scratch copy under `.tmp/`),
     to print the residual goal after `simp`. That names the symbolic conjunct.
  2. Decide the fix from that residual: a missing `_SIMP_FORMS` row or the
     `hmem40` rewrite (fix in `emit_value_facts`), or a genuinely symbolic cell
     that needs a counted hole, not an unconditional `sorry`.
  3. Pin the fix with a text-level test next to
     `test_formal_x86_endtoend_peel_named_once.py`, failing before the fix.
