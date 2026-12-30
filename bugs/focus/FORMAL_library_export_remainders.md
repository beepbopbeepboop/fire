# Formal module libraries: what is left of the export refusals

Status 2026-12-22. Concrete overloads now cross a module boundary
(`formal/overloads.py`, `doc/ABI.md` "Functions and methods"), and an import
that has nothing to bind needs no library. Four things are left (numbered from
2; item 1, a dead GPU arm in a library refusing it, is fixed and pinned by
`gpu_branch_in_a_library_is_not_asked` in `test_formal_external_call.py`).

## 2. Two templates of one name

`formal/monomorph.py::_fn_template_source` now skips a declaration whose
bracket parameters cannot take the arguments (`pick[Int]` beside `pick[7]`;
`test_formal_template_overloads.py`). Left:

- A VALUE specialization of a function is not instantiated: `pick[7](x)` binds
  by name to the module's last definition. Declared value-template first, it is
  refused (`build._refuse_value_bracket_on_type_template`) where it ran the
  wrong body. Next step: rename same-name templates per overload, as concrete
  overloads are.
- Two templates the argument KINDS do not separate (two trait bounds, or a
  non-literal argument) still take the first.
  `std/algorithm/backend/tile.mojo` needs the constraint read.

## 3. What a caller cannot do with a struct an imported function returns

The call itself works (`build._imported_frame_returns`,
`model.imported_returned_struct`). Left:

- **Two modules' structs of one name.** An image keys its structs by bare name,
  so a program holding `base.P` and `other.P` is refused by name. Next step: key
  the struct table by `(declaring path, name)`.

  **2026-12-25 probe (reverted):** a name-collision refusal in
  `imported_struct_defs` / build merge was tried (caught a synthetic two-module
  wrong-answer repro) but also fired on stdlib same-basename imports
  (`test_formal_imports.py` sweep hit `RTLD` collision from `bindings.mojo`), so
  the code change was stashed. The collision problem is real; the fix needs to
  distinguish true same-name collisions from benign cases before landing.
- **`len(argv())`, `argv()[1]`, `for a in argv()`.** The result is a
  `Span[StaticString, …]` instantiation. `len` emits a call to its `__len__`,
  which the library that instantiated it does not export, and the other two are
  refused as container operations on a frame. The words are right:
  `argv()._len` is the count and `_data` points at two-word strings.
  Next step: export the demanded `Span` methods from the module that
  instantiates them, then lower `x[i]` and `for` through `__getitem__` and
  `__iter__` when the operand is a frame.

## 4. `Slice.write_to`, called

Importing `std.builtin.builtin_slice` works and `slice()` runs, because a method
nothing calls is left out together with what it calls
(`monomorph.without_dead_templates`). A program that calls
`s.write_to(w)` with a writer of its own is refused, on both architectures:

    Slice_write_to__existential_Out: `argument self.start` is an `Optional[Int]`
    used where only its payload or a test for `None` is lowered

The call is `FormatStruct(writer, "Slice").fields(self.start, self.end,
self.step)`. Next steps, in this order: `optional_cells` passes a cell to a
`*args: *Ts` parameter as an `Optional[Int]`, so the instantiation knows the
type; `Optional.write_to` gets a body over the cell; and `fields()` on a
constructed `FormatStruct` is lifted like any other method call.

## 5. An import cycle: what the back edge still does not bind

A concrete function of plain words is now bound at load time across the edge
(`formal/back_edges.py`, `doc/ABI.md` "Import cycles";
`test_formal_imports.py`, the two `back edge` cases), so which half of a cycle
the program imports first no longer decides whether such a function has a body.

Status 2026-12-30. Still unbound across a back edge, and left out of the caller
as before: a struct or trait (its methods too), a template (the module on the
stack already fixed which instantiations it publishes), a function returning a
frame or `Optional`, an untyped parameter, a constant, and a name the module on the
stack only re-exports. Each needs a manifest fact that today comes out of
compiling the module (`frame_params`, the returned-frame convention, the
instantiation list). Next step: write those rows from source in
`back_edges.manifest`, starting with struct methods, and collect the demands a
back edge states before the module on the stack is compiled.
