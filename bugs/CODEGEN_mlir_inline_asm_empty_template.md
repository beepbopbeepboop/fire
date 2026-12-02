# `__mlir_op.`pop.inline_asm`` lowers to an EMPTY asm template (silent miscompile)

Found 2026-12-01 while moving inline-asm lowering onto `mojo/ir` (`AsmStmt`).

## Symptom

A user file that writes the MLIR form directly:

```mojo
def mlir_add(x: Int64) -> Int64:
    return __mlir_op.`pop.inline_asm`[
        _type=Int64,
        assembly="add $0, $1, $1;",
        constraints="=r,r",
        hasSideEffects=False.__mlir_i1__(),
        isStackAligned=False.__mlir_i1__(),
    ](x)
```

`python3 fire.py --dump` emits `__asm__ volatile("" : : "r" (x) : );`. The
template `"add $0, $1, $1;"` is dropped, so the function silently does nothing
with its input. Exit status is 0 and no diagnostic is printed.

## Cause (verified in the debug output)

`emit_infra._lower_inline_asm` receives `attr_members=[]` and `named_attrs={}`
for this call. Both the template and the constraints fall back to empty
values, so `asm_template` becomes `''`, not `None`. The `None` check that
emits the "no asm template found" placeholder therefore never fires, and an
empty asm is emitted in its place. The attributes are not being parsed out of
the `__mlir_op` attribute list at all.

## Status and next step

Not fixed. The shared emitter (`_emit_inline_asm`) is byte-identical to the
old code on this input, so the bug is upstream of it: attribute extraction for
`pop.inline_asm` in `mojo/middle/mlir.py` / `_maybe_lower_mlir_op`. Next step:
make `_maybe_lower_mlir_op` pass the parsed `assembly=`, `constraints=` and
`hasSideEffects=` values to `_lower_inline_asm`, then check that the fixture
above emits `add %0, %1, %1;` and that an unparsed attribute raises instead of
producing an empty template.

The `std.sys` form (`inlined_assembly[...]`) takes its template from the call's
type parameters and does not go through this path; the fixture for it emits the
right `add %0, %1, %2;` template.
