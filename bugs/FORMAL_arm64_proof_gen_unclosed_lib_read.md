# FORMAL: arm64_proof_gen reads lib/ProofLib.lean without closing it

Filed 2026-12-31 by the gate-formal-lean-proof-memory-ceiling lane while
verifying that lane's quick test; the warning is unrelated to that bug's
subject (peak-record freshness) and lives in the proof emitter, which is
adjacent to the FORMAL_elf_runtime / FORMAL_x86_endtoend lanes, so it is
filed, not fixed.

## What was run

    python3 tools/memslot.py --gb 8 --label x -- python3 -m pytest -q \
        test_formal_lean_proof_memory_ceiling.py

(a plain `python3 test_formal_lean_proof_memory_ceiling.py` run shows the
same thing on stderr).

## What was seen

Four `ResourceWarning: unclosed file
<_io.TextIOWrapper name='.../lib/ProofLib.lean' mode='r' encoding='utf-8'>`
lines on stderr, each pointing at `formal/arm64_proof_gen.py:25933`. Under
`-W error::ResourceWarning` they surface as three
`PytestUnraisableExceptionWarning`s instead (the GC finds the unclosed file
at an arbitrary point, and pytest converts an unraisable into a warning, so
the run still passes — the defect is noise plus a leaked descriptor window,
not a failure today).

## What was expected

No warnings: the read should be a context-managed read.

## The code

`formal/arm64_proof_gen.py:25933` (inside the model/library agreement check
that compares `_decoder_branch_conds` against `_STEP_CONDS`):

    src = open(lean_path).read()

It is the only unclosed `= open(` in `formal/` (the other two grep hits,
`arm64_codegen.py:6258` and `build.py:23604`, are comments about `open`, not
calls).

## Exact next step

Wrap the read in a context manager:

    with open(lean_path) as f:
        src = f.read()

(the `except OSError: return` below it must keep working — the `with` body
raises the same `OSError` at read time, so the existing guard still covers
it; keep the try/except around the `with`). Then re-run the command above
under `-W error::ResourceWarning` and confirm zero warnings. No behavior
change is expected: the file contents are identical; only the handle's
lifetime changes.