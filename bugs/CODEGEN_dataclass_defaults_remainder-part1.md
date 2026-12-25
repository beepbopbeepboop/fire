# CODEGEN: a dataclass field annotated float that holds an int prints 2.0

**Area:** dataclass field typing / number slots. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (row 2).

## Goal

A plain `float` field is a C `double` today, for speed, so `@dataclass class D: x: int; y: float = 2`
prints `2.0` for `D(1).y` where CPython prints `2`. A `double` cannot hold an int as an int.

`int | float` and `float | None` fields are already the tagged word
(`mojo.middle.types.is_boxed_number_ann`), and the exact solve in `mojo/tsolve/exact.py` already
summarises every class's field kinds (`ExactProgram.field_kinds`, kind `'num'` when a field holds
both an int and a float). What is missing is that the solve's answer reaches the **class-body
field declaration**. `mojo/middle/cross_module.py::type_stmts` rewrites function parameters,
returns and `self.field = ...` stores from the published row, but leaves the `VarDecl` /
annotated-assignment field in `StructDef.fields` as the programmer's plain `float`.

Let the exact solve say which plain-`float` fields ever receive an int, and make only those the
tagged word (for example by rewriting that field's annotation to `NUMBER_UNION_ANN` in
`type_stmts` when `field_kinds` answers `'num'`, so the existing `is_boxed_number_ann` /
`funcs_shared.number_field` paths type it, seed its default and print it as a value). A field that
only ever holds floats must stay a C `double`.

## Acceptance

- `@dataclass class D: x: int; y: float = 2` / `print(D(1).y)` prints `2` (not `2.0`) in a
  one-file build, a two-file whole-program build, and the per-file build.
- A float-only field keeps its existing behaviour (`y: float = 2.5` prints `2.5`; the rows of
  `test_codegen_dataclass_defaults.py` stay green).
- An `int | float` or `float | None` field is unchanged (still the tagged word).

## Done when

Run the one quick case (currently `FAIL ... want '2\n', got '2.0\n'`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part1 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case int_default_in_float_field

The test file is `test_codegen_dataclass_defaults_remainder.py`; the case checks the one-file,
two-file whole-program and per-file builds against CPython.
