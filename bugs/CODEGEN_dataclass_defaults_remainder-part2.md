# CODEGEN: a float class-body attribute is declared int64_t and starts at 0.0

**Area:** class-body attribute globals / dataclass field defaults. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (rows 3, 7, 8).

## Goal

Three spellings of a float class-body attribute are wrong:

- `@dataclass class D: x: int; y: float = 2.5` / `print(D.y)` prints `0.0` (row 7);
- `class C: f = 2.5` / `print(C().f)` prints `0.0` (row 8);
- `K = 1.25` / `@dataclass class D: x: int; y: float = K` in another file fails the whole-program
  gcc compile with `conflicting types for '_classattr_D__y'` (row 3).

The field registration pass in `mojo/backend_gimple/module_gen.py` (`_gmp_register_struct_fields`)
already gives a `FloatLiteral` field the C type `double`, and `_gmp_class_attr_reader_arms` already
boxes a `double` class attribute for `D.y`. The defect is in `_gmp_class_attr_globals` (near line
11191): it asks `_class_attr_ctype(v)` for the global's declaration, falls through to
`_module_class_attr_global_ctype(self, v) or 'int64_t'`, and emits no initializer for a float
literal. The global is therefore `int64_t` (or conflicts with the definer's `double`) and is
left zero.

Fix the declaration/initializer there (and any pre-pass that types the field from the annotation,
including the case where the value is a module global `K` whose type an importer cannot read):
a plain-`float` annotated attribute or a `FloatLiteral` initializer is a `double` global seeded
with `_float_c_literal`, and `_init_<S>` then copies it (its type already equals the field's).
Do not change the tagged-word `int | float` / `float | None` classes, and keep string/int/container
class attributes as they are.

## Acceptance

- Row 7: one-file build of `@dataclass class D: x: int; y: float = 2.5` / `print(D.y)` prints `2.5`.
- Row 8: one-file build of `class C: f = 2.5` / `print(C().f)` prints `2.5`.
- Row 3: whole-program two-file build with `K = 1.25`, `y: float = K` compiles and prints `1.25`.
- All three agree with CPython; `test_codegen_dataclass_defaults.py` stays green.

## Done when

Run the one quick case (currently `FAIL ... want '2.5\n', got '0.0\n'`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part2 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case float_class_attributes

The test file is `test_codegen_dataclass_defaults_remainder.py`; the case exercises all three rows.
