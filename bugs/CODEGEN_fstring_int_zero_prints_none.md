# CODEGEN: an int struct field of 0 interpolated in a generator's f-string prints `None`

## Symptom

Inside a compiled (C++ coroutine) generator body, `print(f"{item.mode}")` where
`mode` is an `int` field holding `0` prints `None`. CPython prints `0`.

## Measured

- A plain (non-generator) function in the same kind of program prints correctly
  (`fire build` of a `Table("a", 0)` read via `t.mode` in `main()` and in
  `show(t)`: output `direct 0` / `mode 0`). So this is the generator path only.
- The generator C++ lowering emits `mojo_str((void *)(item->mode))` for the int
  field (dump of a single-struct nested generator on master, before the
  mixed-struct change). `mojo_str(NULL)` returns `"None"` (`runtime/fire_runtime.c`,
  `if (obj == NULL) return none;`), so an int 0 is rendered as `None`.
- Reproduced in `test_regress_codegen_generator_closure_factory.py`'s harness
  for the mixed-struct program with `mode = i` (0 for the first yield):
  `table table None` where CPython prints `table table 0`.

## Expected

`table table 0`, the CPython output.

## Suspected cause

The f-string `_stringify` helper (`mojo/backend_gimple/cpp_core.py`, the
`def _stringify(operand, conv)` block) takes the int branch only when
`_operand_ctype(operand)` is a known scalar; for a struct-field read inside a
generator the operand type is not resolved, so it falls to the generic
`mojo_str((void *)(...))` word spelling, which cannot tell 0 from None.

## Next step

1. Confirm the operand type for `item.mode` inside a generator body
   (`_operand_ctype` on a MemberExpr whose object is a struct-typed local).
2. If unresolved, resolve it from `gen.struct_field_types`, so an int field goes
   to the int formatter instead of the word spelling.
3. Regression test: a generator that prints `f"{item.mode}"` for a 0 field,
   compared to `0`, in `test_regress_codegen_generator_closure_factory.py`.
