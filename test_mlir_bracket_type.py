#!/usr/bin/env python3
"""Regression: the `__mlir_type[...]` bracket spelling of a `!kgen.simd<
N, D>` alias resolves to the element dtype's scalar C type.

A stdlib struct alias that names an MLIR type from Mojo values,

    comptime _mlir_type = __mlir_type[`!kgen.simd<`, Self.length._mlir_value,
                                      `, `, Self.dtype._mlir_value, `>`]

is folded by `resolve_struct_aliases` into the field's annotation as the
BRACKET spelling. `types._mojo_type` mapped only the dotted
`__mlir_type.<name>` form, so the bracket spelling fell through to the
`int64_t` default and every float intrinsic on `SIMD[.bfloat16, 2]` (the
`__pow__` branch the casesgen sibling elaborates) mis-typed: gcc reported
"invalid conversion in gimple call" and the build still exited 0.

The shapes below FAIL on the pre-fix `_mojo_type` (it returned `int64_t` for
every bracket spelling and had no `__bf16`) and pass after it.

Run: `python3 test_mlir_bracket_type.py`
"""
import sys

from mojo.middle.comptime_fn import _type_alias_text
from mojo.middle.types import _mojo_type

_SIMD_BRACKET = (
    '__mlir_type[`!kgen.simd<`, 2._mlir_value, `, `, .bfloat16._mlir_value, `>`]'
)

_CASES = [
    # The field annotation of the failing instance: a bfloat16 SIMD, scalar-erased.
    (_SIMD_BRACKET, '__bf16'),
    # The same spelling for a float64 element: one C double, whatever N.
    ('__mlir_type[`!kgen.simd<`, 16._mlir_value, `, `, .float64._mlir_value, `>`]',
     'double'),
    ('__mlir_type[`!kgen.simd<`, 4._mlir_value, `, `, .float32._mlir_value, `>`]',
     'float'),
    # A dtype the codegen has no C type for keeps the conservative fallback.
    ('__mlir_type[`!kgen.simd<`, 2._mlir_value, `, `, Self.dtype._mlir_value, `>`]',
     'int64_t'),
    # A non-SIMD MLIR type in bracket form is not a scalar of a dtype: fallback.
    ('__mlir_type[`!kgen.index`]', 'int64_t'),
    # The bracket path and the `SIMD[...]` annotation agree on the element type.
    ('SIMD[.bfloat16, 2]', '__bf16'),
    ('SIMD[DType.float64, 16]', 'double'),
    # The dotted form still resolves through the MLIR table, unchanged.
    ('__mlir_type.i64', 'int64_t'),
]


# The alias as the stdlib writes it, folded for one instance (the fold is what
# carries the bracket spelling into the field's annotation).
_ALIAS = ('__mlir_type[`!kgen.simd<`, Self.length._mlir_value, `, `, '
          'Self.dtype._mlir_value, `>`]')


def main() -> int:
    failures = []
    folded = _type_alias_text(_ALIAS, {'length': '2', 'dtype': 'DType.bfloat16'})
    if folded is None or _mojo_type(folded) != '__bf16':
        failures.append(f'_type_alias_text fold of the bfloat16 alias: got {folded!r}')
    for ann, want in _CASES:
        got = _mojo_type(ann)
        if got != want:
            failures.append(f'{ann!r}: got {got!r}, want {want!r}')
    if failures:
        print('FAIL  _mojo_type on __mlir_type[...] spellings:\n  '
              + '\n  '.join(failures))
        return 1
    print(f'PASS  _mojo_type: {len(_CASES)} MLIR / SIMD annotation shapes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
