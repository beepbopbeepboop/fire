# check_emitter_builtin_agreement is red on HEAD: named _emit_<suffix> methods do not exist

## Symptom, measured 2026-12-10

`check_emitter_builtin_agreement()` in `test_formal_run.py` (called from the
census function near line 26528) returns ten failures on HEAD, all of the form:

    emitter-builtins: arm64_codegen.py does not define _emit_sorted, which EMITTER_BUILTINS names
    (also _emit_sum, _emit_enumerate, _emit_str, _emit_repr; same for x86_64_codegen.py)

## Cause

The loop `for suffix in set(m.EMITTER_BUILTINS.values())` requires each table
suffix to be a `def _emit_<suffix>(` in both emitters. For `sorted`, `sum`,
`enumerate` the emitters dispatch by `if name == "<x>":` and RAISE a refusal, and
there is no `_emit_<x>` method at all. For `str` and `repr` the emitters name the
method differently (not verified which). The table value is the suffix the check
expects, so the check and the table disagree with the emitters for these five.

The refused-by-name names are now recorded as `EMITTER_REFUSED_BY_NAME` in
`formal/model/methods.py` (added 2026-12-10); that set is the natural exclusion for
the refusal arms, but the `str`/`repr` mismatch is separate.

## Expected

The check passes on HEAD: every table suffix that claims a lowered emitter method
names a method that exists, and refused-by-name names are exempt from the method
requirement (they are checked against their `if name ==` refusal arm instead, as
the new invariant does).

## Next step

1. Exempt `EMITTER_REFUSED_BY_NAME` from the `def _emit_<suffix>(` loop.
2. For `str` and `repr`, find the real emitter method (`grep -n "def _emit_str\|def _emit_repr\|str(" formal/arm64_codegen.py`) and either fix the table suffix or add the method name the table should name.
3. Quick test: `python3 -c "import test_formal_run as t; print(t.check_emitter_builtin_agreement())"` prints `[]`.
