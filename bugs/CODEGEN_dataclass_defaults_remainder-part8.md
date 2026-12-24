# CODEGEN: a dataclass __post_init__ taking InitVar parameters is never called

**Area:** dataclass constructor with `InitVar`. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (Status / remainder).

## Goal

    from dataclasses import dataclass, InitVar

    @dataclass
    class D:
        x: int
        scale: InitVar[int] = 2
        y: int = 0

        def __post_init__(self, scale):
            self.y = self.x * scale

    print(D(3).y)
    print(D(3, 4).y)

CPython prints `6` then `12`; the compiled one-file build prints `0` then `0`.

`funcs_shared.dataclass_defaults` deliberately skips `InitVar` pseudo-fields (they are not stored
fields), and `funcs_shared.has_post_init` returns False for any `__post_init__` whose
`len(fn.params) != 1`, so `emit_calls._lower_struct_constructor` never calls it.
`__post_init__` that takes `InitVar` parameters is a real CPython dataclass feature: the
constructor accepts the InitVar arguments (positional and keyword, in declaration order among the
fields, with their own defaults) without storing them on the instance, and passes them to
`__post_init__(self, ...)` after the stored fields and defaults are initialised.

Model the `InitVar` pseudo-fields for the constructor (name, annotation/type, default, position
relative to ordinary fields), extend `has_post_init` to accept the matching InitVar parameters,
bind and lower those arguments, and call `__post_init__` with them. Ordinary `__post_init__(self)`
and the non-InitVar dataclass rows must stay unchanged.

## Acceptance

- The program above prints `6` then `12`, matching CPython: `D(3)` uses the defaulted InitVar
  `scale=2`, `D(3, 4)` passes `4`.
- `scale` is not stored as an instance field (not part of the field dump/equality), and the
  existing `post_init` row of `test_codegen_dataclass_defaults.py` stays green.

## Done when

Run the one quick case (currently `FAIL ... want '6\n12\n', got '0\n0\n'`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part8 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case post_init_with_initvar

The test file is `test_codegen_dataclass_defaults_remainder.py`.
