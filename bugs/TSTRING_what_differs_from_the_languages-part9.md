# TSTRING: the formal backend refuses bare `.strings`/`.interpolations`/`.values` (part 9)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

The formal backend builds the Template and lowers subscripted reads, but a
bare field read is refused by name (`template_member_refusal`). The three
sequence fields must be values matching CPython:

- `t.strings` — the literal chunks (tuple of `str`),
- `t.interpolations` — the Interpolation records (tuple),
- `t.values` — the interpolation values (tuple, `t.interpolations[i].value`).

The runtime already has `mojo_template_strings_list`,
`mojo_template_interpolations_list` and `mojo_template_values_list` in
`runtime/fire_runtime.c` (tuple-marked `MojoList *`), so the formal lowering
can return those lists for the bare field reads instead of refusing, with the
emitters' `_emit_template_field`/member arms and the proof generator updated
for the new value kind. This is one part because the three fields share the
one refusal and the one conversion.

## Acceptance

- This `.py` program builds on arm64 and x86_64 with `formal.first_build`,
  runs, exits 0, and matches CPython:
  ```
  t = t"n={5}"
  xs = t.strings
  ys = t.interpolations
  vs = t.values
  print(len(xs), len(ys), len(vs))
  print(xs[0], xs[1])
  print(ys[0].value)
  print(vs[0])
  ```
  CPython prints `2 1 1`, then `n= `, then `5`, then `5`.
- Subscripted field reads (`t.strings[0]`, `t.interpolations[0].value`, etc.)
  and the existing `tstring_*` rows stay green.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part9 -- \
      python3 test_formal_tstring_differs.py bare_fields

It currently fails `bare_fields` on both architectures with the
`template_member_refusal` error at build time; it must exit 0 with
`PASS=2 FAIL=0`.
