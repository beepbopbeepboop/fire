# FORMAL: the x86_64 ISA census is red since 2026-12-12 — `encode_syscall`'s missing LEAN column is explained by nothing, and no gate runs the file

Filed 2027-01-01 by the bug-formal-arm64-proof-gen-step-conds-dr lane while
running `test_formal_isa_census.py` as a consumer check of that lane's
`check_step_conds` fix (arm64-only; this failure is on the file's x86_64
half and reproduces identically with the HEAD version of every file that
lane touched — pre-existing, not caused by that fix).

## What was run

    python3 -m unittest test_formal_isa_census -v

on a clean tree at the master base `4f150a793`.  Note:
`test_formal_isa_census.py` is **not registered in any bucket of
`tools/suite.py`** — this red is invisible to `make check` and `make gate`,
which is why it has sat unnoticed for three weeks.

## What was seen

    FAIL: test_every_emitted_form_has_a_model_a_fuzz_case_and_an_as_check
    AssertionError: Lists differ: [] != [('encode_syscall', ['lean'])]

`TestEmittedFormCoverage` requires every emitted form to carry LEAN/FUZZ/AS
coverage, or an entry in `formal_isa_census.HARNESS_LIMITS`/`.BACKLOG` that
explains the gap (a BACKLOG entry must name a doc that exists in the tree).
`encode_syscall` (`formal/x86_64.py`, `0F 05`, added by 549142359 "FORMAL
ELF: startup stub exits via exit_group fed from the return register",
2026-12-12, which also deleted that family's part4-part2 docs) is missing
the LEAN column: its decoded form `syscall` is not among the 223 samples of
`formal/x86_64_model_coverage_test.py` that `_x86_coverage_forms()` reads
(measured: `'syscall' in forms` -> False), and the encoder is in neither
exclusion table.  FUZZ and AS are covered; only LEAN is the gap.  The other
15 tests in the file pass, and the arm64 half of the same test passes.

## What was expected

`[]` — either the model covers `syscall`, or a registry entry says why it
cannot or has not yet.

## Exact next step

Two honest answers; picking between them is the decision this doc exists to
force:

1. **The model covers it.**  Add `syscall` to
   `formal/x86_64_model_coverage_test.py`'s samples — which needs the x86
   model to have a step for it, so check how the model treats `syscall`
   first (the ELF stub's exit is exit_group-fed; 549142359's doc family
   `FORMAL_elf_runtime_not_built-part4` was about exactly that stub, and the
   control registry carried a live claim on a part3 doc of that family on
   2027-01-01 — though that doc is not in this tree, so check
   `python3 tools/control.py claims` and that lane before duplicating the
   work).
2. **The harness cannot run it.**  `encode_syscall` is emitted ONLY by the
   ELF startup stub — the container whose process entry the kernel jumps to,
   code no harness executes (the encoder's own docstring says so).  That is
   `HARNESS_LIMITS`' definition: "a property of the HARNESS rather than of
   work nobody has done".  If that is the answer, the entry goes there with
   the reason; if it is real work, it goes in BACKLOG naming a doc that
   exists.

Either way the acceptance is `python3 -m unittest test_formal_isa_census`
green.  And consider registering the file in a suite bucket: an unrun red is
the failure mode CLAUDE.md's "Known failures" section exists to stop — this
one has been red for three weeks precisely because no gate runs it.
