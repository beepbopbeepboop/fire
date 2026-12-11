# The builtin refusal wording drifted; two tests still expect the old words

## Symptom, measured 2026-12-10

    python3 test_formal_x86_64_parity.py
    ...
      FAIL  an_unlowered_callee_names_the_call: --backend=arm64 refused, but
            not with the expected words 'is not lowered on this path':
            reg=X0, imm=1
    x86-64 formal parity: PASS=89 FAIL=1 (90 cases)

`formal-x86-parity` is a REGISTERED, UNMARKED test in bucket `x86`
(`tools/suite.py`), so this is an undeclared red — the state CLAUDE.md says
must not exist. It is the only failing case in that file.

The same drift takes the unregistered `python3 test_formal_builtins_conformance.py`
down with it:

    builtin conformance: 0 of 14 groups ok; 41 cases ANSWER what CPython
    answers and 24 are refused by name; FAILED: range, len, minmax, folds,
    sorted, zipenumerate, foreignabi, cursors, runtimetype, namespace,
    textbuiltins, subscript, hashoracle, harvested

## What changed, and where

`formal/model/builtins.py` (~line 257) now words the `NOT_LOWERED_BUILTINS`
refusal as

    f"{name}(...) is refused on this path: {reason}."

so `sum(xs)` on arm64 says

    build: sum(...) is refused on this path: a fold over a sequence — requires
    iterating and accumulating with a call through a value, which this path
    cannot express. Write the loop out in the source..

Both test files still needle `is not lowered on this path`:
`test_formal_x86_64_parity.py:2389` (the case above) and
`test_formal_builtins_conformance.py:407-463` (14 groups, one per builtin).
The rename is one-sided: `formal/model/builtins.py:388` still says "is not
lowered on this path", and so do `formal/model/module.py:4008` and
`formal/model/values.py:1133`, so the tree now has two spellings of one
refusal.

The refusals themselves still happen — this is a MESSAGE drift, not a
behaviour change. `git log -1 -- formal/model/builtins.py` is
`162f29ec8` (landed 2026-12-10 01:40), a bulk land whose message says nothing
about the wording.

## Not caused by, and not fixable inside, this lane

Neither test imports `formal/x86_64_endtoend_test.py`, so the
`list_literal_index` shift-count change (2026-12-10, same day) cannot reach
either one; the failing needle is a string in `formal/model/builtins.py`.
Filing only: the fix touches the shared model and the parity/builtins tests,
not this lane's `formal/x86_64_endtoend_test.py`.

## Next step

1. Decide which spelling is canonical. The smaller, more consistent fix is to
   restore `is not lowered on this path` in `formal/model/builtins.py`'s
   `NOT_LOWERED_BUILTINS` message (three other model refusals already say it,
   and "not lowered on this path" is the phrasing the two test names use:
   `an_unlowered_callee_names_the_call`). If "is refused on this path" is what
   is wanted, update BOTH files' needles in the same commit — do not mark
   `formal-x86-parity` with `expect=`: it is a wording assertion, not a real
   refusal difference, and a marker here would silence a whole file.
2. Re-run `python3 test_formal_x86_64_parity.py` (expect 90/90) and
   `python3 test_formal_builtins_conformance.py` (expect 14/14 groups).
3. Separate, and the reason this was found late: `formal-x86-parity`'s
   `extra` list in `tools/suite.py` is
   `['test_formal_x86_64_parity.py', 'formal/x86_64.py', 'formal/arm64.py',
   'formal/x86_64_codegen.py', 'formal/arm64_codegen.py']` — it does NOT
   include `formal/model/*`, which is where the messages the test asserts on
   live, so a recorded PASS would be replayed across a change to the wording.
   Add the model files (or the directory) to that `extra` in the same commit.
4. `test_formal_builtins_conformance.py` is registered NOWHERE in
   `tools/suite.py`, which is why the same drift is only visible when the file
   is run by hand. Register it or say why it is out; that is a coverage
   decision, not part of the wording fix.

3. Separate, and the reason this was found late: `formal-x86-parity`'s
   `extra` list in `tools/suite.py` is
   `['test_formal_x86_64_parity.py', 'formal/x86_64.py', 'formal/arm64.py',
   'formal/x86_64_codegen.py', 'formal/arm64_codegen.py']` — it does NOT
   include `formal/model/*`, which is where the messages the test asserts on
   live, so a recorded PASS would be replayed across a change to the wording.
   Add the model files (or the directory) to that `extra` in the same commit.

## Verified 2026-12-10 (landed)

The wording fix is landed: `formal/model/builtins.py:257` now says
`is not lowered on this path` (was `is refused on this path`).  Measured after
the fix:

- `test_formal_x86_64_parity.py`: **PASS=90 FAIL=0** (was PASS=89 FAIL=1).
  The one red was the `an_unlowered_callee_names_the_call` needle, which
  builds `sum(xs)` and gets `build: sum(...) is not lowered on this path: ...`
  — the same refusal the three other model refusals already word.
- `test_formal_builtins_conformance.py`: **still 0 of 14 groups ok — but this
  is PRE-EXISTING, not caused by the wording drift.**  Measured by stashing
  the fix: it was already 0 of 14 groups ok before.  Its failures are separate
  behaviour differences ("the two backends refuse DIFFERENTLY" in `hashoracle`,
  "was refused without naming `sum`" in `harvested`, slice refusals), not the
  message spelling.  So the doc's line "the same drift takes the conformance
  test down with it" is inaccurate: the conformance test was red before the
  drift and stays red for other reasons.  The conformance file is unregistered
  in `tools/suite.py` and run by hand; those pre-existing failures are a
  separate filing, not part of this wording fix.

Item 3 (the `extra` list) is landed too: `tools/suite.py`'s
`formal-x86-parity` `extra` now includes `formal/model/builtins.py`,
`formal/model/module.py`, `formal/model/values.py`, so a recorded PASS can no
longer replay across a wording change in the model.

Item 4 is decided as **not registered, and why**: `test_formal_builtins_
conformance.py` stays unregistered.  It has pre-existing failures (0 of 14
groups ok, stash-measured before this fix) unrelated to the wording drift, so
registering it now would add an undeclared red to the suite — the state
CLAUDE.md says must not exist.  It becomes registrable once those pre-existing
failures are fixed (a separate filing; the failures are
"the two backends refuse DIFFERENTLY" in `hashoracle`, "was refused without
naming `sum`" in `harvested`, and slice refusals, not the message spelling).
