#!/usr/bin/env python3
"""Regression: a value attribute (`exp.dtype`, `self.length`) is not a
concrete type argument, so `SIMD[exp.dtype, self.length]` in an isolated
generic body does not elaborate a bogus SIMD instance.

`exprtypes._is_concrete_type_arg` decides whether a generic-struct mention's
type arguments may be elaborated. It accepted `exp.dtype` and `self.length`
(attributes of the variables a method body is written in), so a `__pow__`
body that mentions `SIMD[exp.dtype, self.length]` elaborated a bogus
`SIMD[exp.dtype, self.length]` instance, whose gcc errors were printed by a
`fire.py build` that still exited 0. A value attribute is not a type argument.

Each case below names the shape and the answer. The value-attribute cases
FAIL on the pre-fix guard (it returned True for them) and pass after it.

Run: `python3 test_concrete_type_arg.py`
"""
import sys

from mojo.middle.exprtypes import _is_concrete_type_arg

_CASES = [
    # Value attributes of an in-scope variable: NOT types, must be refused.
    ('exp.dtype', False),
    ('self.length', False),
    ('other.width', False),
    ('exp.dtype[0]', False),
    # Types and type-like dotted names: still concrete.
    ('Int', True),
    ('Float64', True),
    ('DType.float64', True),
    ('std.collections.Int', True),
    ('SIMD[DType.float64, 16]', True),
    # Literal value arguments: still concrete.
    ('16', True),
    ('True', True),
    # Unbound placeholders: still refused (pre-existing behaviour).
    ('Self.T', False),
    ('T', False),
    ('', False),
]


def main() -> int:
    failures = []
    for ann, want in _CASES:
        got = _is_concrete_type_arg(ann)
        if got != want:
            failures.append(f'{ann!r}: got {got}, want {want}')
    if failures:
        print('FAIL  _is_concrete_type_arg:\n  ' + '\n  '.join(failures))
        return 1
    print(f'PASS  _is_concrete_type_arg: {len(_CASES)} type-argument shapes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
