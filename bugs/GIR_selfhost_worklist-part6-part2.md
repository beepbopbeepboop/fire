# GIR self-host worklist part 6 part 2: re-tag the f-string loop's conversion and spec slots

Split from `GIR_selfhost_worklist-part6` (hard). Fallback for the `gen` annotation on
`_lower_StringLiteral` (part 1, landed on this branch): it applies only if the self-hosted probe still
reads `DIFFERENT` after that annotation lands. If the probe reads `identical` after it, close this part
without landing it (delete this doc in the same commit).

## Goal

In `mojo/backend_gimple/emit_exprs.py::_lower_StringLiteral`, the f-string loop
`for kind, text, _spec, _conv in parts:` re-tags its conversion and spec slots with `_as_str`
at the top of the loop body, the same idiom the plain-literal loop in that function already uses
for `_pv2`. A boxed conversion slot then compares as a string, so `_conv == 'a'` and
`_conv == 'r'` match on the self-hosted path.

## Acceptance

- The loop body begins with `_spec = _as_str(_spec)` and `_conv = _as_str(_conv)` (a comment says
  why, citing the boxed-slot cause, as the plain-literal loop does).
- No change to the reference path: `fire.py --dump-full` of `tools/pydiff_corpus/strings/10_fstring_conversions.py`
  still emits exactly 2 `mojo_ascii_escape (` calls.
- Integrator's probe (not this part's quick test): `tools/selfhost_probe.py probe <dir>
  tools/pydiff_corpus/strings/10_fstring_conversions.py` reads `identical` after parts 1 and 2 together.

## Done when

`python3 test_gir_selfhost_worklist_part6_part2.py` exits 0 (prints `PASS: f-string loop re-tags
_spec and _conv with _as_str`). The test is `test_gir_selfhost_worklist_part6_part2.py`, a structural
AST guard that runs in milliseconds and fails on the loop today.

## Notes

- Re-tag only the two slots the arms read (`_spec`, `_conv`); `kind` already compares as a string
  per the existing comment, and `text` is read through `_c_escape` and `_intern_string`, so
  re-tagging it is a separate question for the probe to answer, not this part's.
- The self-hosted build is the integrator's job (`python3 tools/memcap.py --limit-gb 30 -- python3
  tools/selfhost_probe.py build <dir>`, then `probe`). This part's quick test does not prove the
  self-hosted behaviour; it proves the re-tag is present.
