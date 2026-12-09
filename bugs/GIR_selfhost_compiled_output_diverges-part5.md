# GIR_selfhost_compiled_output_diverges-part5: `print(x)` frees a fresh argument temp

## Goal

`mojo/backend_gimple/emit_infra.py::_gen_print` (line 11840) already releases
the transient decimals it borrows (`_cstr_held`, line 11959) and the
repr-walker buffers (`_owned_reprs`), but never the printed argument's own
temp. On this tree, `python3 tools/pdump.py` on

    def main():
        s = "abcdef"
        print(s[1:4])
        print(str(12))
        print(f"v={s}!")
        print(s.replace("a", "z"))

emits `_t4 = mojo_cstr_slice_cp (...); mojo_print (_t4);` with no `free`,
the same for `_t7 = mojo_str_word_fresh (12)`, the f-string's final
`_t12 = mojo_str_cat (...)` (only the intermediate `_t10` is freed), and
`_t24` (the `char *` cast of `_char_replace_impl`). Every one is a fresh
allocation whose only consumer is `print`, and strings are 135M of the live
set at the parent doc's 2026-12-08c census.

Two pieces:
1. A fresh copy must be MARKED fresh where it is produced. `str()` already
   is (`_note_fresh_result` at emit_infra.py:8524), and `str.replace`'s cast
   is (`emit_methods.py:9460`), but the string-slice producers are not:
   `emit_calls.py:18187` (`mojo_cstr_slice_step`) and `:18194`
   (`mojo_cstr_slice_cp`) return a copy the caller owns and never note it.
   Add them to `_FRESH_STRING_RETURNS` (emit_infra.py:2456) or call
   `gen._note_fresh_result(t)` at those two sites (`mojo_cstr_slice_n` too:
   all three allocate their result, `runtime/fire_runtime.c:6089/6120/23676`).
2. `_gen_print` must free each printed argument that
   `is_fresh_container_operand(gen, args[i], aval)` proves fresh
   (emit_infra.py:2587), after the argument loop and before `_emit_end`,
   using `free_fresh_container(gen, aval, atype)` (emit_infra.py:2645). The
   `parts` list is index-aligned with `args`.

## Acceptance

- The repro's C frees each printed fresh temp (`free` for the strings,
   `mojo_list_free` for a `print([1, 2])` container), after the
   `mojo_print` call that reads it.
- Output is byte-identical to CPython for the repro and for
  `tools/pydiff_corpus` (the `pydiff-ratchet` set).
- No over-freeing:
  - a NAMED argument (`t = s[1:4]; print(t)`) is not freed by `print` — its
    temp is not in `_fresh_vals`; the name is freed by the owned-local pass if
    eligible;
  - a pooled transient (`mojo_cstr_or_int_str`) is still released with
    `mojo_cstr_or_int_release` and never `free`d: skip any value present in
    `_cstr_held`;
  - a plain string literal (`_slit_N`) is never freed
    (`is_fresh_container_operand` already rejects it).
- `test_gimple.py`, `test_runtime_diff.py` and `test_pydiff_ratchet.py` are
  green.
- Integrator measurement: the 10-minute footprint of
  `stage2/mojo --dump-full ../fire.py` falls.

## Done when

`python3 test_print_frees_fresh_temp.py`

New file, built on `gimple_codegen.compile_to_gimple(src)` (no build, no
link). It compiles the repro above and asserts:
- each producer temp (`mojo_cstr_slice_cp`, `mojo_str_word_fresh`, the final
  `mojo_str_cat`, the `_char_replace_impl` cast) appears in a `free (...)`
  statement AFTER the `mojo_print` that reads it;
- `t = s[1:4]; print(t)` frees nothing at the print (grep the `print`
  neighbourhood), so the test cannot pass by freeing every argument;
- `print(12)` and `print("literal")` emit no new `free`;
- the transient arm still emits `mojo_cstr_or_int_release` and no `free` of
  that value.

The first assertion is red on the unfixed tree (verified above: no free is
emitted for any of the four producers).

## Notes

- `mojo_print` copies out of its argument; it never stores the pointer. The
  free must still come AFTER the last print that reads the value (the
  separator print in between reads the previous argument's buffer, which is
  why `_owned_reprs` is already released last).
- Do not free a value that also reached `_owned_reprs` / `_owned_boxed_reprs`
  — those are the repr-helper outputs, not the argument.
- A `print(*xs)` spread is a `UnaryOp` node and `is_fresh_container_operand`
  answers False for it; that class is out of scope (and is a leak of the
  spread container, a follow-up if it shows in the profile).
