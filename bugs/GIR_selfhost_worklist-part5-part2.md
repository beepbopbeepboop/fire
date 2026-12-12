# GIR self-host worklist part 5 part 2: `mojo_str_char_at` on a NUL-bearing wrapped `MojoStr` is unmeasured

Split from `bugs/hard/GIR_selfhost_worklist-part5.md` (hard). Part 5 made every plain `str` sink carry the
modified-UTF-8 NUL (`C0 80`) and audited `%`-format, f-string, slice and index-by-codepoint on the reference
codegen. One path was never reached: `mojo_str_char_at` (`runtime/fire_runtime.c`, `char mojo_str_char_at(MojoStr *s,
int64_t i) { return s->data[...]; }`), the byte accessor used by the wrapped-`MojoStr` forms in
`emit_resolve.py` and `emit_loops.py`. Its callers were not exercised by any part 5 program, so whether a
NUL-bearing value through that path is correct is unknown.

## Goal

Measure a NUL-bearing `str` through the wrapped-`MojoStr` codegen forms that reach `mojo_str_char_at`, and fix
the defect the measurement names, at the one place it is wrong. The defect is not yet known: the first step
below names it. Do not change `mojo_str_char_at`'s byte-index contract for ASCII input.

## Acceptance

- For a program that stores `"a\x00b"` in a wrapped `MojoStr` local and reads it by index in a loop
  (the forms in `emit_loops.py`) and by `ord` of the indexed value, the reference codegen's output matches
  CPython byte for byte, including `len` and the `repr` of each element.
- `mojo_str_char_at` on ASCII input is unchanged (same bytes for the same index, negative indexes included).

## Done when

New test `test_gimple_string_char_at_nul.py` (added by this part). It compiles a program with the
acceptance shape through `fire.py build` (reference codegen), runs it, and compares stdout with CPython's
output for the same text. Command: `python3 test_gimple_string_char_at_nul.py` (exit 0). It must FAIL on the
parent tree before the fix, and it runs under `python3 tools/memslot.py --gb 8 --label char-at-nul --
python3 test_gimple_string_char_at_nul.py`.

## Notes

- Step 1, measure: find which `emit_loops.py` / `emit_resolve.py` form lowers an index of a `str` local to
  `mojo_str_char_at` (grep the call sites), write the acceptance program so it takes that form, and record
  the four-column result (CPython, reference codegen, first differing byte) in the doc's Status before
  changing anything.
- Step 2, fix at the differing step only. Byte indexing is wrong for non-ASCII today; the NUL pair only has
  to count as one character where codepoint indexing exists. If the form is byte-indexed by design and the
  defect is that the caller should have used the codepoint path, fix the caller, not the accessor.
- This part does not touch the stdlib gate or the self-host build; those stay with the integrator.
