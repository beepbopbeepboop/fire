SPLIT: FORMAL_PEP750_tstring_proof_model-part7-part1 (fixed, doc deleted), FORMAL_PEP750_tstring_proof_model-part7-part2 (fixed 2026-12-12, x86_64 `.format_spec` read at offset 24 + both-arch rows incl. the literal-base row, doc deleted)

# FORMAL PEP 750: lower the Template `.format_spec` read on both architectures

Part 7 of bugs/hard/FORMAL_PEP750_tstring_proof_model.md (see its SPLIT line).
The parent doc's last Status lists ".conversion and .format_spec stay refused
on both architectures" as open. This part takes `.format_spec`; `.conversion`
stays in the parent doc unparted — its semantics need a decision first (see
Notes; measured there so this doc does not re-derive it).

## Goal

`.format_spec` is the Interpolation struct's `char *` at offset 24
(runtime/fire_runtime.h L3300, "Format specifier string (owned, may be
empty)"; lib/Extern.lean's `InterpolationAt` pins the same layout:
value@0/expression@8/conversion@16/format_spec@24). Its semantics are measured
and agree on every engine this tree has, for `t"n={n}"`:

- CPython 3.15.2 (this host): `t.interpolations[0].format_spec` is `''`.
- The interpreter (`python3 fire.py run` on the same text): prints the empty
  string.

It is the same read SHAPE as `.expression` (offset 8, `char *`), which arm64
already lowers (commit 900a428c2). Today both architectures refuse it by name:
the row `tstring_member_format_spec_is_refused` in test_formal_run.py expects
`refuse:Template` (a `refuse:` row checks both backends with the same words).

Land the read:

- **arm64** (independent): extend the 900a428c2 loader with a `format_spec`
  arm — the member whitelist at formal/arm64_codegen.py L10045 gains
  `"format_spec"` with offset 24 (a `_TSTR_ISPEC` constant beside
  `_TSTR_IVALUE`/`_TSTR_IEXPR`, L9955-9959), and `_template_field_kind`
  (L9998) answers `STR_KIND` for it exactly as it does `.expression` (L10013).
  The bound checks, the literal-base compile-time refusal and the name-bound
  run-time count check come along unchanged — `format_spec` rides the same
  record read as `.value`/`.expression`.
- **x86_64** (depends on part 6): the mirrored loader part 6 lands gets the
  same arm, same offset, same kind answer. Land part 7's x86 half after
  part 6; the arm64 half may land first.

## Acceptance

- `t.interpolations[i].format_spec` builds and evaluates on BOTH
  architectures: for `t = t"n={n}"`,
  `printf("[%s]", t.interpolations[0].format_spec)` prints `[]` (the empty
  spec, in brackets, so the empty answer is visible).
- The row `tstring_member_format_spec_is_refused` is REPLACED by a build row
  (e.g. `tstring_format_spec_builds_and_evaluates`, expected exit 0, expected
  stdout `[]`), routed through the both-arch runner — its name joins
  `both_arch_names` in test_formal_run.py's `main()`, the same mechanism part
  6 uses. A replaced refusal row must not be left beside its replacement: one
  doc/row per question, the swarm rule.
- `tstring_member_conversion_is_refused` keeps passing UNCHANGED —
  `.conversion` stays refused on both architectures (this part does not widen
  to it).
- The refusal texts stay true for what they still refuse:
  `template_member_refusal` (formal/model/strings.py L4086) is per-member
  ("reads the field `{expr.member}` ... has no lowering for its fields yet"),
  so the remaining refusals (`.conversion`, bare `.strings`, bare
  `.interpolations[i]`) need no text change; verify the sentences do not claim
  a field is unreadable that part 6/7 made readable.
- No proof-generator change: the model still refuses reads of a Template
  binding (the parent doc's unparted remainder); this is a codegen-layer part.

## Done when

Test: the new build row in `test_formal_run.py`, run as:

    python3 test_formal_run.py tstring_format_spec_builds_and_evaluates

It passes on BOTH backends (the row rides `both_arch_names`, so
`run_both_arch_case` builds and runs it on arm64 and x86_64 and requires the
same answer from each; before part 6 lands the x86 half cannot pass — that is
the stated dependency, not a surprise at Done-when time).

Cost: test_formal_run.py is the suite's `formal-run` job — `check` bucket,
`mem='tiny'`; one filtered row is two small builds, no Lean.

## Notes

- Why `.conversion` is NOT part of this, measured 2026-12-10 on this host:
  CPython 3.15.2 gives `None` for `{n}` and the single-char string `'r'` for
  `{n!r}` (conversion is `!conv`, format spec is `:spec` — `t"n={n:r}"` puts
  `'r'` in format_spec, conversion stays `None`); the interpreter matches
  (prints `None` / `r`). The C struct holds ONE char byte at offset 16
  (0 = none) with no NUL-terminated string behind it, so a CPython-matching
  read is a run-time None-or-str choice — byte 0 prints "None", else a
  one-character string materialised for `%s` — which the word flow cannot
  statically type. That is a semantics decision plus a small emitter program,
  not a field-read extension; the parent doc carries it as unparted with this
  measurement.
- The literal-base index check and the run-time bound semantics are part 6's /
  900a428c2's, unchanged here: `format_spec` is reached through
  `.interpolations[i]`, so the record's own bounds guard it.
- Do not touch `.conversion`'s refusal row or text to make this part's test
  pass; the two fields are separate questions and the doc/row split follows
  the split.