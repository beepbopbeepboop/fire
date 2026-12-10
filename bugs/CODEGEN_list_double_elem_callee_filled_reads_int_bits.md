# CODEGEN: a `List[Double]` filled only from a callee reads its elements back as int bit patterns

Found 2026-12-10 as a sanity edge case while fixing
CODEGEN_list_element_from_except_binding (deleted), commit `63bd31472`,
which made the ANNOTATION win at the binding site. That
fix cannot reach this shape: a `List[Double]` annotation carries no element
information through the annotation helper, so the empty literal's int64_t
storage default still wins and the double's bits are read as an integer.
PRE-EXISTING: measured identical output before and after `63bd31472`.

## Repro

    def fill(k: List[Double]):
        k.append(2.5)

    def main():
        var ds: List[Double] = []
        fill(ds)
        fill(ds)
        print(ds[0] + ds[1])

Run through `test_gimple_runner.compile_mojo_to_gimple_exe` (or `fire.py run`
— the interpreter prints `5.0`).

Actual: `9225623836668461056` — the IEEE-754 bits of 2.5 as an int64.
Expected: `5.0`.

The same-function spelling works (`var ds: List[Double] = []` + `ds.append(2.5)`
+ `print(ds[0])` prints `2.5`): the append refines the record to `double`
through the widening arm in `emit_methods.py`'s append lowering. Only the
callee-filled shape fails, because nothing in the CALLER's function refines
the record.

## What the generated C shows

Both subscripts lower to `mojo_list_get_int_checked (ds, i)` and the result is
arithmetically added as integers — the caller's `ds` carries the empty
literal's `int64_t` element record, not `double`.

## Root cause chain

1. `_resolve_type('Double')` answers `'int64_t'` (this codegen holds doubles
   as boxed/word scalars; the `double` C type only appears through the
   append/read suffix machinery).
2. `_annotation_container_elem_type` (`mojo/middle/stmts_shared.py`) therefore
   answers None for `List[Double]` — by design: "`int64_t` is never returned:
   it is the fallback every element read already assumes, so an annotation
   that resolves to it carries no information".
3. So the binding-site fix (`63bd31472`'s `_init_is_empty` gate) has no
   annotation answer to seed, and the reads fall to the int accessor over
   slots holding double bits.

The same chain should be checked for the other float spellings (`Float`,
`Float64`, …) — only `Double` was measured here.

## Next step

Two candidate directions, independently viable:

1. **Binding side:** teach the annotation path the element spelling behind a
   float annotation — e.g. `_annotation_container_elem_type` (or a
   container-aware `_resolve_type` variant) maps `Double`/`Float64` to
   `'double'` even though the scalar resolution is the word. Then the
   binding-site seed lands `double` and the subscript read takes
   `mojo_list_get_double_checked`. Verify the same-function append still
   agrees (the widening arm keeps a positively-recorded `double`:
   `is_unsolved`/`is_int_word_or_bool` are both False for it, so no
   re-refinement — measured reasoning, re-measure).
2. **Call side:** carry the callee's recorded element type back to the
   caller's argument name across the call (`_param_list_elem_types` is the
   callee-side twin; the str case needed neither because the annotation
   covered it). Broader, but it would also cover unannotated
   `List` parameters filled with doubles by a callee.

Pin either way with a `test_gimple_stdout` case next to
`gimple_list_element_annotated_empty_init_callee_filled` in
`test_gimple_runner.py`, expecting `5.0\n`.