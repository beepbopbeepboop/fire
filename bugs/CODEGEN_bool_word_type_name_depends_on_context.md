# `type(False).__name__` is "int" in one program and "bool" in another

**Found:** 2026-12-09 while fixing `gate:pydiff-ratchet` (the runtime string
discriminator change in `runtime/fire_runtime.c`).

## Symptom

The same list literal `[0, '', False]`, iterated and mapped through
`type(x).__name__`, gives different answers depending on the rest of the
program:

- `tools/pydiff_corpus/funcs/34_callback_each_element.py` (inside `main()`,
  with other `for_each` calls earlier in the file): prints `'bool'` for
  `False`. Matches CPython. **OK** in pydiff.
- A minimal program with the same list and the same callback shape (the
  `for_each` / `seen.append(type(x).__name__)` pattern inside `def main()`),
  but without the earlier calls: prints `['int', 'str', 'int']`. CPython
  prints `['int', 'str', 'bool']`.

Both observations were made against the working tree runtime after the
`_str_lit` registration change, so the runtime string discriminator is not the
cause.

## Expected

`type(False).__name__` is `'bool'` regardless of what else the program does.

## Where to look

`False` reaches `_mojo_type_name_word` as a bare word. `mojo_box_kind_name`
(runtime/fire_runtime.c, near `mojo_box_kind_name`) answers `bool` only for a
bool **box** (kind `'b'`); a bare `0` answers `int`. Whether the codegen boxes
`False` as a bool box or leaves it a bare 0 appears to depend on program-wide
state, not on the expression. Check how `False` is lowered in the list literal
versus in `funcs/34`.

## Next step

Emit the C for the minimal program (`gimple_codegen.compile_to_gimple`) and for
`funcs/34`, diff the lowering of the `False` element and of the list build, and
find the condition that decides box vs bare word. Add the minimal program as a
case in `test_rowless_list_repr.py` once it is understood.

The module-level variant of the list (raw addresses from `mojo_repr_list_ints`)
is a separate gap: `bugs/CODEGEN_module_level_list_append_typed_as_int_list.md`.
