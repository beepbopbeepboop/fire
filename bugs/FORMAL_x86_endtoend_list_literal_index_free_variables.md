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
  `FORMAL_x86_endtoend_memory_ceiling_over8GB-part4`: peak 4915 MB at returncode
  1 and wall 4683.7 s, with the exact Lean error above. The 4915 MB peak is
  from a refused run and was not entered in `PROOF_MEMORY_MB`. Two measurement runs agree on the error; the first (3165.2 s,
  5018 MB) predates the harness change that prints why a stem exited non-zero,
  so it recorded only the returncode.
