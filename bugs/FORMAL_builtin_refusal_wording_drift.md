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

## Done when

The doc is deleted (with a `dangling_doc_refs.py --ratchet` pass) in the commit
where ALL of these hold:

- `python3 test_formal_x86_64_parity.py` reports `PASS=90 FAIL=0`.
- `python3 test_formal_builtins_conformance.py` reports `14 of 14 groups ok`.
  Blocked today by `bugs/FORMAL_debug_prints_leak_into_build_stderr.md` (the
  `DEBUG compile_formal:` prints contaminate the compared stderr in most
  groups) and by the `setattr` chokepoint question below.
- `check_emitter_builtin_agreement` in `test_formal_run.py` reports no failure
  for `EMITTER_REFUSED_BY_NAME` (its `emitter-builtins` suffix loop is red for
  an unrelated, already-filed reason: `bugs/FORMAL_emitter_builtin_suffix_check_red.md`).

## Status (2026-12-10, worker bug-formal-builtin-refusal-wording-drift)

Re-measured on `work/bug-formal-builtin-refusal-wording-drift` at `58ffd74ad`:

- `test_formal_x86_64_parity.py`: **90/90** (the originally named failing case
  `an_unlowered_callee_names_the_call` now passes).
- `test_formal_builtins_conformance.py`: **2 of 14 groups ok** (`folds`,
  `harvested`). Failing groups: range, len, minmax, sorted, zipenumerate,
  foreignabi, cursors, runtimetype, namespace, textbuiltins, subscript,
  hashoracle. Read from the first failure line of each:
  - Most (range, len, minmax, sorted, zipenumerate, foreignabi, cursors,
    runtimetype, namespace, and the `DEBUG` prefix on the rest) say `the two
    backends refuse DIFFERENTLY` or `refused to build`, and the compared text
    begins with `DEBUG compile_formal: ordered functions = ['main']`. That is
    the debug-print bug, not this one.
  - `setattr` (namespace group): refused at a different chokepoint. The build
    says `setattr returns nothing — void setattr (int obj, int attr, int value)`
    (`formal/model/builtins.py` ~2504, the typed-signature path), and that fires
    before the pre-pass sentence `` `setattr(...)` is not lowered on this path ``
    is reached. **Decision for the owner:** whether the pre-pass
    (`not_lowered_builtin_refusal`) runs before the typed-signature refusal for
    a call used as a value. That changes which refusal wins for every builtin
    returning nothing, so it is a build-ordering decision, not a wording fix.
  - `callable_of_a_builtin`: `'len' has no home: the module-level symbol table
    is empty` (the wrong-chokepoint class, same as `setattr`).
- **Canonical spelling is still open.** `is refused on this path` is the
  dominant sentence across `formal/model/` (init.py, strings.py, types.py and
  the emitters' `with no operand` arms), while the pre-pass alone says
  `is not lowered on this path`. Picking one spelling is a tree-wide rename
  touching both emitters and the census marks, so it is left to the owner.

**Landed earlier (commit `58ffd74ad`, on this branch):** the root-cause fix
(`emitter_answers` / `EMITTER_REFUSED_BY_NAME`, the pre-pass no longer defers
`sorted`/`list`/`sum`/`enumerate` to the emitter), the regression check in
`test_formal_run.py`, and `formal/model` added to `formal-x86-parity`'s `extra`.

## Status (2026-12-10, worker bug-formal-builtin-refusal-wording-drift-2)

**Root cause corrected.** The "one-sided rename" framing above was wrong. Both
sentences are old: `is refused on this path: {reason}` (the emitter-side
`builtin_binding_refusal` branch) dates to `c9726356b`, not `162f29ec8`. The real
cause is that `formal/model/methods.py`'s `EMITTER_BUILTINS` lists `sorted`,
`list`, `sum` and `enumerate`, and the build pre-pass
(`formal/model/builtins.py::not_lowered_builtin_refusal`, called from
`formal/build.py`) skipped any name for which `emitter_lowers` is true. Those four
are NOT lowered: both emitters dispatch them in the same `if name == …` chain only
to raise a refusal. So the pre-pass deferred them to the emitter, whose older
sentence then reached the user, and the proof census's `UNLOWERED_CALLEE_MARKS`
(which carries only `not lowered on this path`) misfiled them as `codegen-refused`.

**Landed:**
- `formal/model/methods.py`: `EMITTER_REFUSED_BY_NAME = {sorted, list, sum,
  enumerate}` and `emitter_answers(name)` (= `emitter_lowers` minus those).
- `formal/model/builtins.py`: the pre-pass skips on `emitter_answers`, so the four
  names get the pre-pass sentence (`` `sum(...)` is not lowered on this path … ``).
  The old `if name in EMITTER_BUILTINS: continue` block was dead for lowered names
  and would have swallowed the refused ones, so it is removed.
- `test_formal_run.py::check_emitter_builtin_agreement`: asserts each refused name is
  in both tables, is not `emitter_answers`, and has a refusal arm in both emitters.
  (Fails before the change: `EMITTER_REFUSED_BY_NAME` does not exist.)
- `tools/suite.py` `formal-x86-parity` `extra` gains `formal/model` (step 3).

**Measured after the change:** `test_formal_x86_64_parity.py` 90/90 (was 89/1);
`test_formal_builtins_conformance.py` 2/14 (was 0/14: `folds` and `harvested` now
pass).

**Not done, and why this doc stays:** the Done-when (conformance 14/14) is not met.
The remaining conformance reds are not this bug:
- `sorted`, `zipenumerate`: arm64 stderr is prefixed with unconditional `DEBUG …`
  prints from the formal backend, so the compared message is the debug dump. Filed
  as `bugs/FORMAL_debug_prints_leak_into_build_stderr.md`.
- `setattr`: refused at a different chokepoint, with a named-refusal sentence rather
  than the `is not lowered` needle.
- `range`, `len`, `minmax`, `foreignabi`, `cursors`, `runtimetype`, `namespace`,
  `textbuiltins` (`chr`, `repr` built and ran), `subscript`, `hashoracle`: not
  examined in this round. Next step is to read each group's first failure line with
  the DEBUG prints removed.
- The `emitter-builtins` suffix loop in the same agreement check is red on HEAD
  for `sorted`, `sum`, `enumerate`, `str`, `repr` (no `_emit_<suffix>` method).
  Filed as `bugs/FORMAL_emitter_builtin_suffix_check_red.md`.

**Decision still open (for the owner):** the emitter's own refusal arms in
`arm64_codegen.py` / `x86_64_codegen.py` still raise the older `is refused on this
path: …` sentence. They are now reached only by direct emitter use, not by the
build. Consolidating them onto the pre-pass sentence would remove the last second
spelling; not done here to keep the change in `formal/model/` and the tests.
