# GATE: `dangling_doc_refs.py --ratchet` fails on three test files citing deleted docs

Found 2026-12-10 while running the `doc-refs` ratchet after the PEP 750 part-2
landing (branch `work/bug-land-formal-pep750-tstring-proof-mod-3`).

## What I ran

    python3 tools/dangling_doc_refs.py --ratchet

## What I saw

    ratchet: 3 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
      test_regress_land_fix_rescue_suite_gimplegenerators.py: 2 (baseline 0) — mid/SUITE_gimplegenerators.md
      test_signature_ctypes_blank_evidence.py: 1 (baseline 0) — gate-ab-native-part3.md
      test_regress_land_fix_rescue_suite_gimplegenerators.py: 1 (BARE baseline 0) — SUITE_gimplegenerators.md

Neither file is touched by the branch (`git diff adca224f6 HEAD` is empty for
both), so the citations were already present on this branch's base and the
ceiling in `tools/dangling_refs_baseline.py` does not match the tree.

## What I expected

The ratchet is green on the tree it is run against: every citation of a
deleted doc is either rewritten to name the bug (symptom or fixing commit) or
the per-file ceiling was raised on purpose with `--write-baseline` after reading
the diff.

## Next step

1. Rewrite the three citations in the two test files to name the bug (the
   symptom, or the commit that fixed it). `test_signature_ctypes_blank_evidence.py`
   cites `gate-ab-native-part3.md` (deleted); `test_regress_land_fix_rescue_suite_gimplegenerators.py`
   cites `mid/SUITE_gimplegenerators.md` and `SUITE_gimplegenerators.md`.
2. Re-run `python3 tools/dangling_doc_refs.py --ratchet`; it must exit 0.
3. Do NOT simply run `--write-baseline` to make it green: that banks a
   new citation of a deleted doc, which is what the ratchet exists to stop.
