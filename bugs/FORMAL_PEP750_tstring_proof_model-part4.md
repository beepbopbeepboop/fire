# FORMAL PEP 750 arm64: `t.interpolations[i].value` and `.expression` read the constructed interpolation (no refusal)

Part 4 of bugs/hard/FORMAL_PEP750_tstring_proof_model.md (see its SPLIT line).
Codegen-side. DEPENDS ON part 3: it reuses the Template-pointer load and the
array-element load that part 3 lowers for `t.strings[i]`. If part 3 has not
landed when this is picked up, do part 3 first (it is the smaller change); do not
write a second loader.

## Goal

After part 3, `t.strings[i]` reads a Template's literal chunks. The Template's
`interpolations` field (`MojoTStrInterpolation **`, offset 8) is still refused by
name. The two reads that are a word or a `char *` on arm64 are:

- `t.interpolations[i].value` — the interpolation's value word (offset 0 of the
  `MojoTStrInterpolation` record), a UInt64;
- `t.interpolations[i].expression` — the expression text pointer (offset 8), a
  `char *`.

Lower exactly those two. `conversion` (a byte, which CPython exposes as `'r'` or
`None`) and `format_spec` (a `char *`, but with CPython's `''` vs `None`
distinction) are NOT in this part. They stay refused, with the same by-name
refusal they have now.

## Acceptance

- `formal/arm64_codegen.py` lowers `<tstring-bound-name>.interpolations[<int
  literal>].value` and `.expression`: load the Template pointer, load the
  `interpolations` word at offset 8, load the `i`-th record pointer at `8*i`, then
  load the field at offset 0 (`value`) or offset 8 (`expression`).
- The offsets are the runtime's, measured and not guessed: confirm them against
  `runtime/fire_runtime.h` (the `MojoTStrInterpolation` struct) and the
  `offsetof`-measured layout the Lean side already states
  (`lib/Extern.lean` `InterpolationAt`: value@0, expression@8, conversion@16,
  format_spec@24). The two must agree; if they do not, stop and file a bug rather
  than picking one.
- `.conversion` and `.format_spec` keep their refusal, by name, as a Template
  member. Their rows in `test_formal_run.py` keep passing.
- Bounds: a literal index past `count` is refused by name at compile time.
- The model side (`formal/arm64_proof_gen.py`) is NOT changed. The proof
  generator's member refusal stays. Emitter change only.

## Done when

Test: `test_formal_run.py::tstring_interpolation_value_and_expression_build_and_evaluate`
(a NEW row beside `tstring_strings_index_builds_and_evaluates` from part 3).
Source:

    def main(n):
        t = t"n={n}"
        printf("%d", t.interpolations[0].value)
        printf("[%s]", t.interpolations[0].expression)
        return 0

Expected: the value of `n` (run with `n = 7` in a driver that passes it, or the
row's existing convention for a built field with a side effect), then `[n]`,
exit 0. Use the row shape the neighbouring `tstring_used_as_a_value_builds_and_evaluates_its_field`
row uses for its field.

Run it with:

    python3 tools/memslot.py --gb 8 --label tstring-interp-fields -- python3 -m pytest test_formal_run.py -k "tstring_interpolation or tstring_member" -q

The `tstring_member_access_is_refused` row (part 3's re-pointed `.interpolations[0]`
case) must still refuse for `.conversion` and `.format_spec`; add those as their
own refusal rows if the existing row does not already cover them, so the
refusal is pinned per member and not just by one example.

## Notes

- `expression` in CPython is the source text of the field (`n`), which the
  constructor `strdup`'d; the model term part 1 and the fifth round already state
  for it is the same text, so the value is the same text the proof model names.
- Do not change the constructor side (`_emit_tstring`): the record layout is
  already what the constructor writes.
