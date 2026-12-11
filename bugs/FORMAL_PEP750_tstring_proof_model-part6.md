# FORMAL PEP 750 x86_64: mirror the arm64 Template field reads — `t.strings[i]`, `t.interpolations[i].value`, `.expression`

Part 6 of bugs/hard/FORMAL_PEP750_tstring_proof_model.md (see its SPLIT line).
arm64 landed these reads (commit 900a428c2, the parent doc's parts 3+4); the
parent doc's last Status names "the x86_64 mirror of these reads" as still
open: x86_64 refuses EVERY Template field read by name today, so the same
source builds on one architecture and refuses on the other — the split this
pair of emitters exists to never have ("one backend refusing and the other
computing is exactly the divergence this pair must not have", said of a
neighbouring shape in formal/x86_64_codegen.py's own comments).

## Goal

Mirror the arm64 lowering into `formal/x86_64_codegen.py` so both
architectures build and evaluate, with the same answers:

- `<T>.strings[i]`: the Template pointer, then the `strings` word at offset 0,
  then element `i` at `8*i` (a `char *`).
- `<T>.interpolations[i].value`: the `interpolations` word at offset 8, record
  `i` at `8*i`, then the value word at offset 0.
- `<T>.interpolations[i].expression`: same record, then the `char *` at offset
  8.
- A NAME-BOUND base has no compile-time count (the name may be rebound on
  another branch), so the literal index is checked at RUN TIME against the
  struct's `count` word (offset 16, int64): `strings` holds `count + 1`
  entries (index <= count), `interpolations` holds `count` (index < count); an
  out-of-range read stops with the shared
  `M.subscript_out_of_range_message` and exit 1 before printing anything — the
  shape arm64 uses and x86_64's own subscript path already has
  (`_emit_stop_diagnostic` at x86_64_codegen.py L7583, the shared message used
  at L8274). Do not invent a second stop path.
- A LITERAL base (`(t"...").strings[i]`) past its own parts is refused at
  compile time via `M.template_index_refusal` (formal/model/strings.py
  L4131). The shared pass
  `formal/build.py::refuse_member_reads_through_a_literal_base` (L18659)
  already exempts subscripted `(t"...").strings` / `.interpolations` and is
  architecture-neutral — no change needed there.
- Kind classification: `strings[i]` and `.expression` answer `STR_KIND` (they
  are `char *` words, so `printf("%s")` and the string-comparison arms take
  them); `.value` has no kind of its own (the value's type is the interpolated
  expression's, which the Template does not carry) and falls to the ordinary
  integer read. Mirror `_template_field_kind` (arm64_codegen.py L9998) through
  x86's `_expr_str_kind` (x86_64_codegen.py L5306).

The reference diff is `git show 900a428c2 -- formal/arm64_codegen.py`. The
arm64 functions to mirror are `_template_field_parts` (L9961 — the shape
matcher: `<T>.strings[i]` and `<T>.interpolations[i].<member>`, asked of the
KIND of the base so a name bound to another value with its own `.strings`
field is not taken), `_is_template_base` (L9990), `_template_field_kind`
(L9998), `_emit_template_field` (L10017 — the loads, the two bound checks,
the refusals), and the `_TSTR_*` offset constants (L9955-9959: strings@0,
interpolations@8, count@16; value@0, expression@8). The offsets are the
runtime's (runtime/fire_runtime.h L3292-3301) and match lib/Extern.lean's
`TemplateAt`/`InterpolationAt` — they must not drift.

The x86 refusal arms to extend are the two "arm64 twin" arms: the subscript
address computation (x86_64_codegen.py L8070, `_emit_subscript_addr`) and the
member-read fall-through (L10000). Both currently raise
`M.template_subscript_refusal` / `M.template_member_refusal` for
`TEMPLATE_KIND`.

Mirror arm64's acceptance set EXACTLY, in both directions. What arm64 lowers,
x86 lowers; what arm64 refuses by name, x86 refuses by name — the refusal
texts are shared from formal/model/strings.py, so the words are the same by
construction. Concretely, on arm64 today (and so on x86 after this part):
only an `IntLiteral` index is read (a non-literal index is refused,
arm64_codegen.py L10042); only `.value` and `.expression` come off an
interpolation (`.conversion`, `.format_spec`, a bare `.interpolations[i]`
element are refused, L10045); bare `.strings` is refused; `t[...]` (a
subscript of the Template itself) is refused.

## Acceptance

- The five answered t-string rows pass through the BOTH-ARCH runner: their
  names join `both_arch_names` in test_formal_run.py's `main()` (the
  established mechanism — precedent: `fd_write_on_an_open_result_writes`), so
  each builds and runs on arm64 AND x86_64 with the same answer. The rows:
  `tstring_strings_index_builds_and_evaluates`,
  `tstring_strings_last_chunk_builds_and_evaluates`,
  `tstring_strings_index_on_literal_builds_and_evaluates`,
  `tstring_strings_out_of_range_stops_before_printing`,
  `tstring_interpolation_value_and_expression_build_and_evaluate`.
- The comment on `tstring_strings_out_of_range_stops_before_printing`
  (test_formal_run.py ~L2965-2969, "This stop is arm64's (x86-64 has no
  mirror of this lowering yet), so it is a host row") is updated — it is no
  longer a host-only row, and a comment that says otherwise is the stale-doc
  failure this tree keeps deleting.
- The refusal rows keep passing: `tstring_member_access_is_refused`,
  `tstring_member_conversion_is_refused`,
  `tstring_member_format_spec_is_refused`, `tstring_member_bare_strings_is_refused`,
  `tstring_member_literal_index_past_count_is_refused`,
  `tstring_literal_member_is_refused_as_a_template`. A `refuse:` row already
  checks BOTH backends with the same words from each (`run_case`), so they pin
  the mirror's refusal half for free.
- No second loader and no arm64 edit: the x86 emitter gets its own arms over
  the shared texts/offsets; `formal/arm64_codegen.py` is unchanged.
- The proof generator is NOT touched: reads of a Template binding stay refused
  at the MODEL level (the parent doc's unparted remainder). Codegen lowering
  and proof modelling are different layers; this part moves only the first.

## Done when

Test: the five rows above in `test_formal_run.py`, run as:

    python3 test_formal_run.py tstring_strings_index_builds_and_evaluates tstring_strings_last_chunk_builds_and_evaluates tstring_strings_index_on_literal_builds_and_evaluates tstring_strings_out_of_range_stops_before_printing tstring_interpolation_value_and_expression_build_and_evaluate

All pass, each row now built and RUN on both backends (before this part the
runner builds the host's architecture only for answered rows, so a green run
here after the `both_arch_names` change is the evidence the x86 mirror landed:
`run_both_arch_case` fails the row if `--backend=x86_64` refuses or answers
differently).

Cost: test_formal_run.py is the suite's `formal-run` job — `check` bucket,
`mem='tiny'`, measured 0.2 GB; row-level filtering keeps this to a handful of
small builds, no Lean.

## Notes

- x86_64 images build and run on this arm64 host — that is how `BOTH_ARCH_CASES`
  is already checked by the suite; no extra setup.
- `.format_spec` is deliberately NOT here: it is a new field read on both
  architectures (part 7, which depends on this part's loader for the x86 half).
  `.conversion` stays refused on both (semantics decision — see the parent
  doc's Status; it is not a field read the word flow can type).
- If the runtime bound check wants the count as a signed compare, note the C
  field is `int64_t` and lib/Extern.lean's `template_at_count_agrees` states
  the same assumption; match arm64's emitted compare rather than re-deriving
  it.