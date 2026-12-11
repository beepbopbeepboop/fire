# GIR self-host worklist part 4, part 2, part 1: return-side runtime-kinded tag on a returned tuple

Split from `GIR_selfhost_worklist-part4-part2` (hard). The literal-side arms of
`_lower_tuple_literal` are already paired with `gen._word_mark_runtime_kinded(t)`
(landed in 2924d6b45). What is left of that doc's Goal is the case where the tuple is
built in one function and printed in another.

## Goal

When a function returns a tuple holding `None` (or `bool`), the caller's `repr(f())`
must route through `mojo_repr_list_kinds`, as `repr((None,))` already does on the
reference path. Today the caller's temp loses the runtime-kinded tag and falls to
`_mojo_repr_list`, which the self-hosted compiler then takes too.

## Measured (2026-12-11, reference `gimple_codegen._run_pipeline`, `do_imports=False`)

- `def f() -> tuple: return (None,)` then `print(repr(f()))`: the call site is
  `_t3 = _mojo_repr_list (_t2);`. No `mojo_repr_list_kinds` call. This is the defect.
- `def make_pair(a: int, b: str) -> tuple: return (a, b)` then `print(str(make_pair(3, "x")))`:
  `_t5 = _mojo_repr_list (_t4);`. Not yet judged wrong (output is not compared here).
- `repr((True, 2.5))` returned from a function: not yet measured. Measure it in the part's
  test before asserting it.

The return-side slot-kinds publish is `module_gen.py` (`self._return_value_slot_kinds[name] = _slotkinds`,
~line 22022) and the caller's read is `emit_calls.py` (`_rsk = getattr(gen, '_return_value_slot_kinds', {})...`,
~line 17158). Start there; do not add a second repr dispatch path beside `_list_repr_fn`.

## Acceptance

- In the reference `.ci` for `def f() -> tuple: return (None,)` / `print(repr(f()))`, the
  `repr` of the caller's temp is `mojo_repr_list_kinds (<temp>, ...)`, not `_mojo_repr_list`.
- The same holds for a returned `(True, 2.5)` (after measuring it) and the
  `_word_is_runtime_kinded` answer for the caller's temp is True.
- Existing `test_gimple_list_repr_precedence.py` cases (a)–(f) still pass.

## Done when

Test: `test_gimple_list_repr_precedence.py`, new case `(g) test_returned_tuple_none_routes_to_kinds`
(added by this part, same helper `_tuple_repr_temp` style, reference path, no self-host build).
Run: `python3 test_gimple_list_repr_precedence.py`. It must exit 0 with (g) present and failing
before the fix (verify by reverse-applying the patch).

## Notes

- The self-host acceptance (`test_gir_selfhost_worklist_part4_part2.py`, needs `SELFHOST_OUT`) is
  the integrator's run over the already-landed literal arms; it is not a code part.
- The helper `_word_mark_runtime_kinded` pairing consolidation belongs to
  `GIR_selfhost_worklist-part4-part1`, not here.
