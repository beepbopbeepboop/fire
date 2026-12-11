# FORMAL PEP 750 arm64: lower the Template `.format_spec` read (offset 24)

Part 1 of bugs/hard/FORMAL_PEP750_tstring_proof_model-part7.md (see that doc's
SPLIT line); part 7 is itself a part of the parent PEP 750 proof-model doc.
The parent's last Status lists ".conversion and .format_spec stay refused on
both architectures" as open; this part takes `.format_spec` on arm64 only.

## Goal

`.format_spec` is the Interpolation struct's `char *` at **offset 24**
(`runtime/fire_runtime.h` L3315-3320: value@0, expression@8, conversion
char@16, `format_spec` @24; `lib/Extern.lean` L275 pins the same layout,
"format_spec @ 24 (sizeof 32)", and `InterpolationAt` L333-338 reads it at
`addr + 24`).
It is the same read SHAPE as `.expression` (offset 8, `char *`), which arm64
already lowers (commit 900a428c2, the parent doc's parts 3+4).

Arm64 only. The x86_64 half is `-part7-part2`, which rides part6's mirrored
loader; not touching `formal/x86_64_codegen.py` here is the point of the split.

The whole change is one member added to the existing record read — no new
loader, no new bound check, no new refusal:

- `formal/arm64_codegen.py`, `_TSTR_*` constants (L9955-9959): add
  `_TSTR_ISPEC = 24` beside `_TSTR_IVALUE = 0` / `_TSTR_IEXPR = 8`, and name
  the field in the comment block above them (L9950-9954).
- `_emit_template_field` (L10017): the member whitelist at L10045
  (`if member not in ("value", "expression")`) gains `"format_spec"`, and the
  `member_off` selection at L10047-10048 gains the 24 arm. The load sequence
  below it (interpolations word @8 → record @`8*i` → field @`member_off`) is
  unchanged.
- `_template_field_kind` (L9998): answer `M.STR_KIND` for `.format_spec`
  exactly as it does `.expression`, so `printf("%s")` and the string
  comparison arms take it as the `char *` it is.
- `_emit_template_field`'s docstring (L10023) currently lists `.format_spec`
  among "Every OTHER Template field read is refused by name here". Drop it from
  that list; the docstring and the code must not disagree.
- Not touched, deliberately: the bound checks (`_TSTR_COUNT` run-time compare
  for a name-bound base, `template_index_refusal` for a literal base), the
  name-bound out-of-range stop, and `template_member_refusal`'s text — see
  Acceptance.

Measured this round (2026-12-10, this host, arm64), so the next round does not
re-derive it:

- `python3 test_formal_run.py tstring_member_format_spec_is_refused` PASSES
  today, on BOTH backends ("refused identically on arm64 and x86-64:
  'Template'"). That row is the one this part replaces, and it is the correct
  pre-fix red: after the change arm64 must BUILD it, so the row cannot survive
  as a `refuse:` row on arm64.
- `t = t"n={n:04d}"` already BUILDS and RUNS on both backends today (measured
  with `build_formal(..., backend=...)`, i.e. `--no-prove`: exit 0, stdout
  `1`). `mojo_interpolation_new` `strdup`s the spec text
  (`runtime/fire_runtime.c:22002`) and `model.tstring_template_parts`
  (formal/model/strings.py L3940) hands it the source spelling, so the
  non-empty-spec row below is a buildable program whose ONLY missing piece is
  the read. A format spec with its own nested field (`t"{n:>{w}}"`) is a
  separate, pre-existing build refusal (`tstring_build_refusal`, L3982) and is
  not in this part.

## Acceptance

- arm64 builds and evaluates the read: for `t = t"n={n}"`,
  `printf("[%s]", t.interpolations[0].format_spec)` prints `[]` — the empty
  spec in brackets, so the empty answer is visible. The brackets are
  load-bearing: a NULL field would print `(null)` and a read of offset 8 would
  print `[n]`.
- A non-empty spec prints ITSELF, not the expression: for
  `t = t"n={n:04d}"`, `printf("[%s]", t.interpolations[0].format_spec)` then
  `printf("[%s]", t.interpolations[0].expression)` prints `[04d][n]`. This is
  the row that distinguishes offset 24 from offset 8; `[]` alone cannot.
- Both rows are added to `test_formal_run.py` beside the existing tstring rows
  (in `CASES`, the tstring block ~L2936-3055) as host answered rows — an
  answered row is built and run on the host unless its name is in
  `both_arch_names`, and this part does not add them there. Names:
  `tstring_format_spec_builds_and_evaluates` and
  `tstring_format_spec_is_the_spec_not_the_expression`.
- `tstring_member_format_spec_is_refused` (test_formal_run.py L3015-3019) is
  DELETED in the same commit as the rows that replace it. A replaced refusal
  row must not be left beside its replacement.
- INTERIM, stated because it is real: a `refuse:` row always checks BOTH
  backends (`run_case`, test_formal_run.py L16607), so no row in this file can
  express "x86_64 still refuses `.format_spec`". Deleting the shared refusal
  row therefore leaves x86_64's refusal unpinned until `-part7-part2` re-pins
  the field as an answered both-arch row. Do NOT add a host-only refusal row or
  a per-arch expectation mechanism to stand in for it; that mechanism does not
  exist in this file and inventing one is not this part.
- The refusals that stay refused keep passing with the same words from both
  backends: `tstring_member_conversion_is_refused`,
  `tstring_member_access_is_refused` (bare `.interpolations[i]`),
  `tstring_member_bare_strings_is_refused`,
  `tstring_member_literal_index_past_count_is_refused`,
  `tstring_literal_member_is_refused_as_a_template`, `tstring_len_is_refused`,
  `tstring_number_conversion_is_refused`.
- No proof-generator change: `formal/arm64_proof_gen.py` is untouched. The
  model still refuses reads of a Template binding (the parent doc's unparted
  remainder), and these rows build with `--no-prove`
  (`build_formal`, test_formal_run.py L16100), so the layer below is unchanged
  by construction.
- Refusal text: `template_member_refusal` (formal/model/strings.py L4086) names
  the member it refuses (its message reads the field `{expr.member}` and says
  WHY that field cannot be read), so the rows that remain refused need no text
  change — the parent doc's judgement, not a new decision here. The one clause
  that goes loose on arm64 once this lands ("has no lowering for its fields
  yet", said while four of the five field reads are now lowered) is a
  shared-message wording question the parent doc already carries; do not widen
  this part into a wording campaign and do not add `refuse_without:` rows for
  it here.
- Ordering with part6 (the parent SPLIT line's
  `FORMAL_PEP750_tstring_proof_model-part6`, the x86 mirror of the Template
  field reads): that doc's Acceptance lists
  `tstring_member_format_spec_is_refused` among the refusal rows that must keep
  passing. If this part lands first that name is gone; part6's own Done-when
  command does not run it, so nothing breaks, and the worker on part6 should
  drop the name from that sentence. Do not re-add the row here.

## Done when

Test: `test_formal_run.py`, the two new rows, run as:

    python3 test_formal_run.py tstring_format_spec_builds_and_evaluates tstring_format_spec_is_the_spec_not_the_expression

Both pass on the host (arm64). The first row prints `[]`, the second
`[04d][n]`; the pre-fix state is a BUILD refusal of the same sources
(`refuse:Template`, exactly what the deleted row pinned), so a green run here
is the refusal disappearing rather than a row that was never red.

The pre-fix shape of the COMMAND itself is exit 2, `ERROR: unknown case(s)` —
`main()` refuses a filter naming no row (test_formal_run.py L27748-27753), so
the run before the rows exist cannot be mistaken for a green empty one. To see
the red the rows are written against, build either source once before adding
them (it refuses the way the deleted row pinned); this round's measurement of
that refusal is above.

Cost: `test_formal_run.py` is the suite's `formal-run` job — `check` bucket,
`mem='tiny'`, no Lean. Measured this round on the row this part replaces
(two small builds plus the file's census sections): 1m38s wall, 1.3 GB peak.

## Notes

- A LITERAL base (`(t"n={n:04d}").interpolations[0].format_spec`) needs no row
  of its own: the shared pass `refuse_member_reads_through_a_literal_base`
  (formal/build.py L18675) already exempts subscripted `(t"...").interpolations`
  (L18713-18727), and the literal's own index bound is pinned by
  `tstring_member_literal_index_past_count_is_refused`. If a row is wanted
  anyway, it is the same member read and belongs with these two in `-part7-part2`'s
  promotion rather than here.
- `.conversion` is NOT part of this and stays refused on both architectures:
  the C struct holds one char byte at offset 16 with no NUL-terminated string
  behind it, and a CPython-matching read is a run-time None-or-str choice the
  word flow cannot statically type (the parent doc's Status has the
  measurement). Do not touch its refusal row or text.
