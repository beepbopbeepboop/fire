# FORMAL PEP 750: pin each Template string's UTF-8 content in `TemplateAt`, so field equality is provable

Part 1 of bugs/hard/FORMAL_PEP750_tstring_proof_model.md (see its SPLIT line).
Lean-only; independent of parts 2-4.

## Goal

`TemplateAt` in `lib/Extern.lean` (~L327) pins each string and expression of a
Template only by its byte LENGTH: `cstring_at mem e (utf8ByteLen i.expression)`
and the same shape for `format_spec`. `cstring_at` pins run lengths, not bytes,
so two Templates whose texts have equal byte lengths and different content are
both witnesses at one address. The fifth round therefore landed only
`interpolation_at_agrees` and `template_at_count_agrees` (value word,
conversion, run lengths, count), and deliberately did NOT land a
`TemplateAt_unique`, because it is false as the predicate stands.

Close that gap: make the predicate pin the bytes, then prove full field
agreement for two Templates at one address.

## Acceptance

- `lib/Extern.lean` defines the content-pinning predicate (for example a
  `cstringBytes_at mem addr (bytes : List UInt8)` that states
  `mem (addr + k) = bytes[k]` for every `k`, plus a `TemplateAt`/`InterpolationAt`
  that uses it for expression and format-spec, and for each string of the
  template). The length-only `cstring_at` may stay as the lemma it already is,
  but `TemplateAt` must no longer be satisfiable by two different texts of equal
  length.
- Theorems, all with no `sorry`:
  - `cstring_bytes_unique`: two byte-pinning facts at one address agree on the bytes.
  - `interpolation_at_agrees` strengthened (or a sibling) to give equal
    expression and format-spec TEXT, not just run lengths.
  - `template_at_agrees : TemplateAt mem addr t → TemplateAt mem addr t' →
    t.strings = t'.strings ∧ t.interpolations.length = t'.interpolations.length ∧
    (per-index: expression, format_spec, value, conversion equal)`, under the same
    in-range bounds `template_at_count_agrees` uses.
  - Stated as `TemplateAt_unique` only if it is actually provable as stated
    (same `mem`, same `addr` → equal `t`), and otherwise stated as
    `template_at_agrees` with the exact conclusion written out.
- The existing `TemplateNewReturns` / `InterpolationNewReturns` contracts still
  typecheck. If their `res` clause needs the pinning bytes to be provable at
  all, update the clause in the same change. Do not weaken them to make
  anything pass.
- The change is not a second copy of `cstring_at`: reuse it, or state the byte
  pinning once and derive `cstring_at` from it, so there is one definition of
  "a C string is at this address".

## Done when

Test: `test_formal_call_proof_gen.py::TestTemplateContentPinned::test_template_at_agrees_is_lean_checked`
(a NEW test class in that file; add it beside `TestStringValueInTheModel`).
It writes a small `.lean` file that `import Extern` and states
`#check @template_at_agrees` plus one theorem that applies it to two `TemplateAt`
facts, then runs it through `_check_proof` (the same Lean path layers 4-5 of
`test_a_tstring_value_proof_states_the_built_template` use) and asserts 0
sorries and `ok`. It also asserts `lib/Extern.lean` contains no `sorry`.

Run it with:

    python3 tools/memslot.py --gb 12 --label tstring-pin -- python3 -m pytest test_formal_call_proof_gen.py -k test_template_at_agrees_is_lean_checked -q

Note: the Lean library build (`prooflib`) peaked at 9.6 GB in the fifth round,
so the 8 GB ceiling kills it. Use `--gb 12` for this run, and say so in the
report. If the run is still not cheap (more than a couple of minutes once the
olean is built), name that in the report rather than dropping the Lean check.

## Notes

- `cstring_at_unique` (lib/Extern.lean L20) is the existing length-uniqueness
  lemma; the byte version is its strengthening, not a parallel definition.
- The predicate's byte facts must be the UTF-8 bytes (`String.toUTF8`), matching
  `utf8ByteLen`, because the image stores decoded text as UTF-8.
- Once this lands, the remainder "content pinning for full Template equality"
  in bugs/hard/FORMAL_PEP750_tstring_proof_model.md is closed.
