# FORMAL PEP 750 arm64: `t.strings[i]` reads a Template's literal chunk (build and evaluate, no refusal)

Part 3 of bugs/hard/FORMAL_PEP750_tstring_proof_model.md (see its SPLIT line).
Codegen-side; independent of parts 1, 2 and 4.

## Goal

A Template's `strings` field is a `char **` in the runtime's `MojoTStrTemplate`
(`runtime/fire_runtime.h` ~L3087: `char **strings`, `MojoTStrInterpolation
**interpolations`, `int64_t count`). Member access on a Template has no lowering
yet, so `t.strings[0]` is refused by name in both emitters and in the literal-base
pass. The current row is `test_formal_run.py::tstring_member_access_is_refused`
(~L2962), which pins the refusal for `printf("[%s]", t.strings[0])`.

Lower the one shape `t.strings[i]` on arm64 Mach-O: load the `i`-th pointer of the
Template's `strings` array and yield it as a `char *` word, which `printf("%s")`
already accepts. This is the smallest member read that is a word and not a struct.

## Acceptance

- `formal/arm64_codegen.py` (`_emit_tstring` at ~L9861 is the constructor side)
  lowers `<tstring-bound-name>.strings[<int literal>]` and
  `(t"...").strings[<int literal>]` to a load: Template pointer, then the
  `strings` word at offset 0, then the `i`-th element at `8*i`, yielding the
  element pointer as the value. Bounds are the program's own: a literal index
  past `count + 1` is a compile-time refusal by name, not an out-of-bounds read.
- The refusal stays for every OTHER member: `.interpolations`, `.strings` used
  without a subscript, `len(t)`, and `print(t)`. Those rows keep passing.
- The model side (`formal/arm64_proof_gen.py`) is NOT changed by this part.
  Its refusal of member reads stays, and the proof generator still refuses. Say
  so in the commit message. Part 3 is an emitter change only.
- The CPython meaning is kept: `t"n={n}".strings[0]` is `"n="`, and for an
  empty leading chunk it is `""`, which the constructor's `strdup` already
  produces (a NULL string becomes `""`).

## Done when

Test: `test_formal_run.py::tstring_strings_index_builds_and_evaluates` (a NEW row
in the same table as `tstring_member_access_is_refused`, beside the t-string rows
around ~L2936-2990). Source:

    def main(n):
        t = t"n={n}"
        printf("[%s]", t.strings[0])
        return 0

Expected output: `[n=]`, exit 0 (the row's existing shape for a built-and-run
t-string, like `tstring_used_as_a_value_builds_and_evaluates_its_field`). The
`tstring_member_access_is_refused` row stays for `.interpolations`, bare
`.strings`, and the literal-base refusal. Its bound-name `.strings[0]` case is
re-pointed at `.interpolations[0]` so it still refuses, and its name says so.

Run it with:

    python3 tools/memslot.py --gb 8 --label tstring-strings-index -- python3 -m pytest test_formal_run.py -k "tstring" -q

If that filter selects more rows than you need, use `-k tstring_strings_index`
for the new row alone and `-k tstring_member_access` for the refusals.

## Notes

- Use the existing printf-helper path (the `_emit_list` discipline: any word held
  across an extern call must live in frame storage). The Template pointer is a
  heap pointer from the constructor and must be kept in a frame slot before the
  printf call.
- The x86_64 mirror is NOT in this part. It is a separate emitter change and is
  named in the original doc's remainder.
- The refusal for `print(t)` (its repr walk) is NOT in this part.
