# FORMAL PEP 750 x86_64: lower the Template `.format_spec` read, and route both `.format_spec` rows through the both-arch runner

Part 2 of the part-7 umbrella — lower the Template `.format_spec` read on
both architectures (fixed 2026-12-10 in dca2f6357 + 2d9c36175, its doc
deleted); part 7 is itself a part of the parent PEP 750 proof-model doc
(bugs/hard/FORMAL_PEP750_tstring_proof_model.md).
This is the x86_64 half of the `.format_spec` read, plus the row routing that
makes the read a claim about BOTH architectures.

**Lands after part6 of the same parent — the parent SPLIT line's
`FORMAL_PEP750_tstring_proof_model-part6`, the x86 mirror of the Template field
reads (`.strings[i]`, `.interpolations[i].value`, `.expression`) — and after
this part's `-part7-part1`** (the arm64 arm and the two rows it adds). Neither
is optional: this part extends part6's loader with one more member and promotes
part1's rows, so it neither re-implements the loader nor invents the rows.

## Goal

- Extend the x86_64 mirrored loader with the `format_spec` arm: the same
  member whitelist part6 adds for `.value` / `.expression` gains
  `format_spec`, reading the `char *` at **offset 24** (the Interpolation
  layout part6 already transcribes: value@0, expression@8, conversion@16,
  format_spec@24 — `runtime/fire_runtime.h` L3315-3320 and lib/Extern.lean
  L275 pin the same numbers), with the same interpolation-record load path
  (interpolations word @8 → record @`8*i` → field). No new bound check and no
  new refusal: a name-bound base keeps part6's run-time `count` compare, a
  literal base keeps `M.template_index_refusal`.
- Answer `M.STR_KIND` for `.format_spec` in the x86 kind hook
  (`_expr_str_kind`, formal/x86_64_codegen.py L5306 — where part6 mirrors
  arm64's `_template_field_kind`, arm64_codegen.py L9998), exactly as for
  `.expression`, so `printf("%s")` and the string-comparison arms take it as a
  `char *`.
- Promote the two rows `-part7-part1` adds —
  `tstring_format_spec_builds_and_evaluates` and
  `tstring_format_spec_is_the_spec_not_the_expression` — into
  `both_arch_names` in `test_formal_run.py`'s `main()` (L27710), which routes
  them through `run_both_arch_case` (L16947): each builds AND runs on arm64 and
  x86_64 and the two must give the same answer. This is the mechanism part6
  uses for its five rows and the reason the rows are host-only until this part
  lands.
- `.conversion` is NOT widened here: one char byte at offset 16 with no
  NUL-terminated string behind it, so a CPython-matching read is a
  run-time None-or-str choice the word flow cannot statically type (the parent
  doc's Status carries the measurement). Its refusal row and text are
  untouched.

## Precondition — check this before editing anything

After part6 the five rows it promotes build and RUN on x86_64. The check:

    python3 test_formal_run.py -v tstring_strings_index_builds_and_evaluates

must print an `x86_64: exit=0` line. A green run WITHOUT that line means the
row is still host-only, i.e. part6 has not landed — a filtered run of a
host-only row passes with only arm64 built, so the `-v` line is the evidence
(do not read the exit status alone). The decisive alternative, if the row
looks ambiguous, is one direct build:

    printf 'def main(n):\n    t = t"n={n}"\n    printf("[%%s]", t.strings[0])\n    return 0\n' > .tmp/fmt_probe.mojo
    python3 fire.py build --formal --no-prove --backend=x86_64 -o .tmp/fmt_probe .tmp/fmt_probe.mojo && .tmp/fmt_probe

`[n=]` means the loader is there; a `Template` refusal means part6 has not
landed: STOP, report that this part is blocked on part6's loader, and do not
implement part6's arm here — two docs for one question is the swarm failure
this queue keeps paying for.

## Acceptance

- `t.interpolations[i].format_spec` builds and evaluates on BOTH
  architectures: for `t = t"n={n}"`,
  `printf("[%s]", t.interpolations[0].format_spec)` prints `[]` on arm64 and
  x86_64 (the brackets make the empty answer visible; a NULL field would print
  `(null)` and offset 8 would print `[n]`). For `t = t"n={n:04d}"`, the spec
  then the expression print `[04d][n]` on both — the row that tells offset 24
  from offset 8.
- Both names are in `both_arch_names`, so the rows are no longer host-only. The
  evidence is the `-v` run below: `run_both_arch_case` prints a per-backend
  line, and before the promotion the same command passes having built arm64
  only.
- `.conversion` stays refused on both with the same words
  (`tstring_member_conversion_is_refused`, and `tstring_member_bare_strings_is_refused`,
  `tstring_member_access_is_refused`, `tstring_len_is_refused`,
  `tstring_number_conversion_is_refused` with it). A `refuse:` row already
  checks BOTH backends, so those rows pin x86's refusal half for free.
- No arm64 edit: `formal/arm64_codegen.py` is unchanged by this part (part1
  owns it), and no second loader — the x86 emitter's own arms over the shared
  texts and offsets.
- No proof-generator change: the model still refuses reads of a Template
  binding (the parent doc's unparted remainder), and these rows build with
  `--no-prove` (`build_formal`, test_formal_run.py L16100).

## Done when

Test: `test_formal_run.py`, the two rows, run with `-v` so the per-backend
answers are visible:

    python3 test_formal_run.py -v tstring_format_spec_builds_and_evaluates tstring_format_spec_is_the_spec_not_the_expression

Both pass, and the `-v` output shows an `x86_64: exit=0` line for each row
next to the arm64 one. That line is the whole assertion: without the promotion
the same command is green while building arm64 only, so a green run is not by
itself evidence the x86 arm landed (the same argument part6's Done-when makes).

Cost: `test_formal_run.py` is the suite's `formal-run` job — `check` bucket,
`mem='tiny'`, no Lean; two small builds per row. Measured this round on a
single tstring row (two small builds plus the file's census sections): 1m38s
wall, 1.3 GB peak.

## Notes

- If `-part7-part1` has not landed, the two rows do not exist; land part1 first
  rather than adding rows of the same names here (one doc/row per question).
- If a literal-base row (`(t"n={n:04d}").interpolations[0].format_spec`) is
  wanted, it is the same member read over part6's exempted literal path
  (`formal/build.py::refuse_member_reads_through_a_literal_base`, L18675) and
  belongs in this promotion, not in part1.
