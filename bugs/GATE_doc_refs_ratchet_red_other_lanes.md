# GATE: doc-refs ratchet is red from other lanes' deleted docs (17 files over their ceilings)

## What I ran
`python3 tools/dangling_doc_refs.py --ratchet` while landing
bug:GPU_offload_validation_modular (work/bug-gpu-offload-validation-modular).
This is the registered `doc-refs` gate job (`tools/suite.py`, in `check`).

## What I saw
Exit 1: 17 files cite MORE deleted bug docs than
`tools/dangling_refs_baseline.py` allows. None of the 17 is a file in the
GPU_offload_validation_modular claim; they belong to the formal lane, the
plan memos, and the docs corpus:

- `formal/arm64_codegen.py`: 6 (baseline 1) — FORMAL_a_try_handler_arm_is_still_never_emitted.md, FORMAL_function_value_calls_are_not_proved_to_be_calls.md, FORMAL_integer_overflow_at_run_time_is_still_untrapped.md, ...
- `formal/model/layout.py`: 5 (baseline 3)
- `bugs/plan/step-15a/15b/15c/15d/15e-*.md`, `step-16a.md`, `step-16c.md`, `step-18a.md`, `step-18c.md`: 1-2 each over 0 — citing `formal/FORMAL_generic_monomorph_scope.md`, `formal/FORMAL_a_bare_call_to_a_template_whose_type_arguments_are_inferrable.md`, `formal/FORMAL_a_one_field_mutator_has_no_method_contract.md`
- `formal/model/values.py`: 2 (baseline 0) — formal/FORMAL_listdir_no_run_time_sequence.md
- `docs/summarize-stats-plan.md`: 1 (baseline 0) — hard/COMPILE_FAIL_Tools_scripts_summarize_stats.md
- `test_formal_int_semantics.py`: 1 + 1 BARE (baseline 0) — formal/FORMAL_integer_overflow_at_run_time_is_still_untrapped.md
- `doc/finish-formal.md`: 3 BARE (baseline 0)
- Plus the ledger note: `fire_compiler.py` entry is stale (observed 1, baseline 2).

The cited docs are genuinely gone (e.g. `bugs/formal/FORMAL_integer_overflow_
at_run_time_is_still_untrapped.md` does not exist), so these are dangling
citations in the "doc was deleted with its fix, the citing files were not
rewritten" class that CLAUDE.md's Bug-docs section describes as the skipped
second half.

## What I expected
Green on my branch's base: my change adds exactly one citation (in
`test_gpu_offload_validation_modular.py`) of `bugs/GPU_offload_validation_
modular.md`, which EXISTS, so it resolves and is not counted (verified: my
file is absent from the ratchet's failure list and from the `--by-file`
census). The red is pre-existing, from the formal lane's and the plan
memos' doc deletions landing without citation rewrites.

## Impact
The `doc-refs` job in `check` (and therefore `make gate`) fails on every
branch merged from this base until the 17 files are fixed — it will look
like a gate failure for unrelated work.

## Next step (exact)
Route to the owner of the formal lane / doc-refs campaign (the
`formal-plan-owner` claim covers the FORMAL_* docs; the `bugs/plan/step-*`
memos and `doc/finish-formal.md` follow their authors). Per the tool's own
message, for each of the 17 files: rewrite each citation to name the BUG
(the symptom, or the commit that fixed it), or delete the sentence if the
path was all it said — a line stating the doc was DELETED is not a citation
(`bare_find` skips the deletion words). If a citation is deliberate, raise
that file's ceiling on purpose with `--write-baseline` after reading the
diff. Then re-run `python3 tools/dangling_doc_refs.py --ratchet` to confirm
green. (The stale `fire_compiler.py` ledger entry can be dropped in the same
pass or by `--write-baseline`.)
