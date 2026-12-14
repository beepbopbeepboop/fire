# gate-ab-native part1: the `ab-native` registration narrative and its citations describe a job that is no longer registered

Parent: `bugs/hard/gate-ab-native.md` (SPLIT line names this part).

## Goal

`ab-native` is enabled: no `disabled=`, no `expect=`, in the `native` and `gate` buckets (`tools/suite.py`, the
`test('ab-native', ...)` registration). Its narrative still says it is disabled. Make the text match the registration,
and stop citing the deleted `gate-ab-native-part*` docs.

Specifically:

- `tools/suite.py`, the comment block above `test('ab-native', ...)` (about lines 3182-3228, "DISABLED, not `expect=`"
  and "The bug doc IS the switch"): rewrite it to describe the enabled registration. Keep the true facts it carries
  (class `program`, `excl`, `deps=['mojoc']`, the 20.5 GB measured peak and why the class is `program`). Drop the claims
  that the job is disabled and reserves 0. The `CODEGEN_ab_native_fails` doc it names was deleted 2026-11-13.
- `tools/suite.py`, the `memwhy=` of `ab-native`: remove "the job is disabled ... reserves 0 meanwhile". Keep the
  measurement and the `MEM_DEBT_DOC` pointer.
- `test_signature_ctypes_blank_evidence.py`, line 10: the citation "gate-ab-native-part3, whose fix 4601c82f5 deleted its
  doc" already names the fix commit. Keep it, and check that no other line names a `gate-ab-native-part` doc.

Do NOT change the registration itself (no `disabled=`, no `expect=`, class unchanged), do NOT refresh
`MEASURED_PEAK_GB` (that needs a run, and it belongs to the closure step in the parent doc), and do NOT run `ab-native`.

## Acceptance

- `python3 tools/suite.py --list` shows `ab-native` enabled, and its memwhy does not contain the word "disabled".
- No `.py` file at the repo root, under `mojo/`, or under `tools/` contains the string `gate-ab-native-part`.
- The comment block above the `ab-native` registration describes an enabled job; it contains no sentence saying the job
  is disabled or reserves 0.
- The change is comment and `memwhy` text only: `python3 tools/suite.py --dry-run native` lists `ab-native` with the
  same class and reservation it had before (`program`, 55 GB, EXCLUSIVE).

## Done when

    python3 test_ab_native_registration.py

exits 0 and prints `OK: ab-native is enabled and its memwhy does not say otherwise`. The test was committed on this
branch at `0c2b1cb1b` and is RED there with two failures: the memwhy still says "disabled", and
`test_signature_ctypes_blank_evidence.py:10` still cites a deleted part doc. Both must clear.

It runs in about 0.2 s and is not registered in any gate bucket. The test file must not be edited to pass; the fix is the
registration text and the citation.

## Status

Created 2026-12-13 by the replan of `bugs/hard/gate-ab-native.md`. Nothing landed yet.
