# TSTRING: the part3 render fix regresses the registered formal-run t-string rows

## What this doc is

Review outcome for the attempt to fix
`bugs/TSTRING_what_differs_from_the_languages-part3.md`. The fix commit
`b062f583a` ("fix(formal): render Mojo-source t-strings as TString text", on branch
`work/fix-proof-bug-tstring-what-differs-from-the-langua-2`; the review task named
worker branch `work/bug-tstring-what-differs-from-the-langua`) was **reverted on
review** and the part3 doc **restored** in the same commit as this one. This doc
records the measurements, the design conflict they expose, and the decision the next
worker needs before part3 can be fixed. The reverted fix is recoverable verbatim:
`git show b062f583a` (its branch history keeps it).

## What the fix did

`b062f583a` marked `.mojo`-source t-string literals as rendered
(`formal/build.py::_prepare_functions` →
`formal/model/strings.py::mark_mojo_rendered_tstrings`), classified them as
`STR_KIND` instead of `TEMPLATE_KIND` (`formal/model/builtins.py::_kind_of_simple`),
emitted a string concatenation of literal parts and rendered interpolation values in
both codegens (`formal/arm64_codegen.py::_emit_tstring_rendered`, the
`formal/x86_64_codegen.py` twin), added runtime helpers
`mojo_tstring_render_part_{int,bool,double,str}` (`runtime/fire_runtime.c/.h`), and
deleted the part3 doc.

The part3 acceptance itself does pass with the fix:

    python3 tools/memslot.py --gb 8 --label tstring-part3 -- \
      python3 test_formal_tstring_differs.py mojo_source

→ `PASS=2 FAIL=0`, exit 0, peak 0.7 GB. With the fix's `formal/`+`runtime/` diff
reverse-applied (base-state code), the same command fails `PASS=0 FAIL=2`, printing
exactly the `Template(strings=('v=', '!'), ...)` repr the doc describes — so the fix
is real for the doc's own program, and the doc's "currently fails" claim was true of
the base.

## Why it was reverted: it regresses registered green rows

`test_formal_run.py` is suite job `formal-run` (registered clean — no `expect=`,
the `'formal-run'` registration in `tools/suite.py`; bucket `proofs`, which is in
neither `check` nor `gate`, so the everyday gate would NOT catch this — but it is a
registered green test, and landing a fix that turns it red is landing a regression).
Measured on six sampled t-string rows, both tree states, same command shape
("base state" = the fix commit's parent `43ae4fa5c`, i.e. the fix's code
reverse-applied; master had already moved when the session ended — see the
re-verification note under Evidence commands):

    python3 tools/memslot.py --gb 8 --label t -- \
      python3 test_formal_run.py <rows...>

| row | base state | with the fix |
|---|---|---|
| `tstring_literal_refused` | PASS | FAIL — build refused, but with a link error, not `a Template value` |
| `tstring_strings_index_builds_and_evaluates` | PASS | FAIL — did not build (see mechanism 2) |
| `tstring_used_as_a_value_builds_and_evaluates_its_field` | PASS | FAIL — link error |
| `tstring_with_no_field_builds` | PASS | PASS (coincidence: a rendered non-empty string is truthy too) |
| `tstring_print_template_on_literal_builds_and_evaluates` | PASS | FAIL — stdout `n=10\n`, pinned wants the `Template(...)` repr |
| `tstring_str_builds_and_evaluates` | PASS | FAIL — stdout `[n=10]`, pinned wants `[Template(...)]` |

Aggregate readings: first sample with fix `PASS=121 FAIL=3`; base state
`PASS=124 FAIL=0`. Second sample with fix `PASS=120 FAIL=2`; base state
`PASS=122 FAIL=0`. The file holds 59 `tstring_*` row entries
(`grep -c '("tstring' test_formal_run.py`); the unsampled ones pin the same
Template semantics and are expected to fail the same way — unmeasured.

### Mechanism 1 — the new runtime helpers are not on the `fire.py` link line

Full refusal text (arm64, `printf("[%s]\n", t"n={k}")` as a `.mojo` source):

    build: refused.mojo: the image would bind 1 symbol(s) that nothing provides,
    so it could not be loaded: mojo_tstring_render_part_int.

`formal.first_build` (the path `test_formal_tstring_differs.py` uses) links the
helpers — the part3 test passes — but `fire.py build --formal` (the path
`test_formal_run.py` uses, `build_formal` at `test_formal_run.py:16918`) does not:
the fix registered its helpers nowhere for the link-line scan. The mechanism is
recorded in `bugs/focus/FORMAL_PEP750_tstring_proof_model.md` third round
(2026-12-09): `formal/build.py::_runtime_word_calls` must put emitter-made calls on
the link line ("Without this the scan under-approximated ... both architectures died
at the bind audit"). The fix's commit adds no such registration.

### Mechanism 2 — the rows pin Template VALUES for `.mojo` sources; the fix replaces them with rendered text

`run_case` (`test_formal_run.py:17426`) writes every CASES row as a `.mojo` source,
so `python_source=False` (`formal/build.py:1323`) and the fix's render path applies
to all of them. The pinned semantics are deliberate, not accidental —
`bugs/focus/FORMAL_PEP750_tstring_proof_model.md` third round: "the four pre-existing
`%s`-position rows now expect the Template-words refusal"; ninth round (2026-12-12)
landed `print(t)` → runtime repr with five both-arch answered rows. Concretely:

- `printf("%s", t"...")` rows expect `refuse:a Template value`; a rendered `char *`
  is a valid `%s` argument, so the refusal can no longer fire.
- `t.strings[i]` / `t.interpolations[i]` rows: with `t` bound to a rendered word the
  binding-based field lowering refuses — measured full text: "'t.strings' is a field
  access through 't', and this path has no way to say what 't' holds".
- `print(t"...")` rows (test_formal_run.py:3342-3379) pin
  `Template(strings=('n=', ''), interpolations=(Interpolation(10, 'n', None, ''),))`,
  and `tstring_str_builds_and_evaluates` (line 3390) pins `str`/`repr`/`String` of a
  Template → repr text ("the interpreter's `String` too"). The part3 doc's acceptance
  demands the OPPOSITE for exactly these shapes: `print(t"v={x}!")` and
  `print(String(t"v={x}!"))` must print `v=3!`.

## The conflict is in the docs, not only in the fix

The part3 doc's Goal says "Python `.py` t-strings must keep building `Template`
values (the existing `tstring_*` rows in `test_formal_run.py`)". That parenthetical
is factually wrong: those rows are `.mojo` sources (run_case writes `name.mojo`) and
they pin Template semantics FOR `.mojo` t-strings — the `.py` Template coverage lives
in `test_formal_tstring_differs.py`'s five `.py` cases (which belong to the still-open
parts 8/9/10, not part3). Meanwhile the parent doc
`bugs/hard/TSTRING_what_differs_from_the_languages.md` ("Mojo source" section) wants
the opposite for `.mojo` files: the literal "can be what an f-string is, as
`mojo/middle/comptime.py` treats it already", per `std/format/tstring.mojo`'s
`Writable` rendering.

**No fix can satisfy both the part3 acceptance and the registered rows as they
stand.** The part3 doc needs a revision (or a semantics decision that also rewrites
the registered surface) before it can be fixed and its doc deleted.

## Next step — a decision first

Which semantics should `.mojo` t-strings have in the formal backend?

- **Path A — Mojo rendering (the parent doc's vision).** Keep the worker's direction
  (`git show b062f583a`) and land it as a planned project, not a drive-by:
  1. register `mojo_tstring_render_part_*` on the link line via
     `formal/build.py::_runtime_word_calls` (the third round's mechanism), for both
     the `fire.py build --formal` and `formal.first_build` paths;
  2. rewrite the registered `.mojo` `tstring_*` rows in `test_formal_run.py` (the 59
     entries; at minimum the print/str/String rows, the `%s`-refusal rows, the
     field-read rows and the truthiness rows) to the new semantics — or move the
     Template-coverage rows to `.py` sources, where Template values are still the
     language's answer;
  3. update `bugs/focus/FORMAL_PEP750_tstring_proof_model.md` (its recorded rounds
     state the superseded semantics);
  4. re-run `formal-run` (all tstring rows), `formal-runtime-link`, the proof-gen
     t-string rows and `test_formal_tstring_differs.py` (every case).
- **Path B — keep the registered Template semantics.** Then part3's acceptance must
  be rewritten: note that `print(t"...")` and `String(t"...")` ARE pinned
  (test_formal_run.py:3342-3394), so as written part3 has no Path B — the doc itself
  must change first, and the parent doc's "Mojo source" section goes with it.

Either path: the part3 doc stays open until its acceptance matches the test surface,
and is deleted only with a fix that lands green (CLAUDE.md: the doc goes in the fix's
commit).

## Evidence commands (all run 2026-12-26 on this worktree)

    # part3 acceptance, with fix: PASS=2 FAIL=0, exit 0
    python3 tools/memslot.py --gb 8 --label tstring-part3 -- \
      python3 test_formal_tstring_differs.py mojo_source
    # part3 acceptance, base-state code (fix's formal/+runtime/ diff via
    # `git diff master...HEAD -- formal/ runtime/` then `git apply -R`):
    # PASS=0 FAIL=2, the Template(...) repr
    # registered rows, with fix: PASS=121 FAIL=3 / PASS=120 FAIL=2 (table above)
    # registered rows, base state: PASS=124 FAIL=0 / PASS=122 FAIL=0
    python3 tools/memslot.py --gb 8 --label t -- \
      python3 test_formal_run.py tstring_literal_refused \
        tstring_strings_index_builds_and_evaluates \
        tstring_used_as_a_value_builds_and_evaluates_its_field \
        tstring_with_no_field_builds \
        tstring_print_template_on_literal_builds_and_evaluates \
        tstring_str_builds_and_evaluates
    # full link refusal: fire.py build --formal --no-prove --backend=arm64 on
    # `def main(n): k=7; printf("[%s]\n", t"n={k}"); return 0` as .mojo
    # .py-path smoke with the fix (unaffected): spec_field + spec_field_runtime
    # cases of test_formal_tstring_differs.py: PASS=4 FAIL=0

Re-verification note (master moved during the review session, `43ae4fa5c` →
`f19385f91`): the fix is still unmerged (`git log master..work/fix-proof-...-2`
still shows `b062f583a`), the part3 doc still exists on master, and
`test_formal_run.py` is unchanged there — the print-template row still pins the
repr at the same lines (`tstring_print_template_on_literal_builds_and_evaluates`,
`test_formal_run.py:3363-3368` on current master). Master's `formal/`+`runtime/`
changes since the base (+79 lines, the `+=` template-concat link-line scan,
`6a2a31853`/`f31af7340`) do not touch the t-string rows' semantics. Every
measurement above stands against current master.
