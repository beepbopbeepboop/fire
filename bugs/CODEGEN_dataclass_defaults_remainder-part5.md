# CODEGEN: an imported dataclass has no field repr or field equality

**Area:** per-file importer metadata for imported dataclasses. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (row 10).

## Goal

With `helper.py` defining `@dataclass class D: x: int; y: int = 2` and `main.py` writing

    from helper import D
    print(D(1))
    print(D(1) == D(1))
    print(D(1) == D(2))

the per-file build prints `<main.D object at 0x...>` and `False`, `False`; CPython prints
`D(x=1, y=2)`, `True`, `False`.

The defining unit knows `D` as a dataclass, synthesizes its `__eq__` in
`ast_rewriter.add_dataclass_eq_methods` and renders its fields through the reflective repr dump.
The importer has the definition only through `_register_imported_structs`'
`gen._imported_dataclass_defs` (set in `mojo/backend_gimple/emit_funcs.py`) but
`module_gen._struct_has_dataclass_decorator` / `_dc_field_names` consult only
`_struct_name_owner` / `_struct_decorators`, so the importer treats the class as a non-dataclass
for repr, and no `__eq__` is emitted or called for the imported class.

Teach the importer's dataclass questions to read the imported dataclass definition
(`funcs_shared.dataclass_def` / `_imported_dataclass_defs`) and provide the field repr and
fieldwise equality for it — either by dispatching to the definer's symbols or by synthesizing the
same methods locally from the imported layout. Equality must compare all fields in order, and
`repr=False` fields must stay out of repr as in the defining unit.

## Acceptance

- The per-file two-module build above prints exactly:

      D(x=1, y=2)
      True
      False

- `D(1) == D(2)` is False, the field dump has the class's own name and all fields in order, and
  `test_codegen_dataclass_defaults.py` stays green.

## Done when

Run the one quick case (currently `FAIL ... printed '<main.D object at ...>\nFalse\nFalse\n'`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part5 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case imported_dataclass_repr_eq

The test file is `test_codegen_dataclass_defaults_remainder.py`.
