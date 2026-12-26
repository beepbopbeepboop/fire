# Formal module libraries: what is left of the export refusals

Status 2026-12-22. Concrete overloads now cross a module boundary
(`formal/overloads.py`, `doc/ABI.md` "Functions and methods"), and an import
that has nothing to bind needs no library. Five things are left.

## 1. `readfirstlane`: a GPU branch nobody folds refuses the module

`std/sys/intrinsics.mojo` declares two `readfirstlane` overloads and both are
templates, so neither has a boundary symbol. The only call in `std/_gpu` is in
`std/_gpu/primitives/id.mojo::_warp_id[*, broadcast: Bool = False]`, under
`comptime if broadcast: comptime if is_amd_gpu():`, which is dead on arm64 and
on x86_64.

A library no longer carries a template nothing reaches, and
`formal/imports.py::check_library_free_calls` reads only the bodies it does
carry (`monomorph.without_undemanded_originals`). What is left is `_warp_id`
demanded with `broadcast=True`: `comptime if is_amd_gpu():` and the other GPU
predicates are folded when an image is compiled (`build.drop_gpu_target_branches`),
but the check reads the module's own parse, before that. Next step: give it the
folded statements.

**2026-12-24 partial (uncommitted):** `formal/build.py` now folds GPU-target
branches (`drop_gpu_target_branches([stmts])`) before `library_free_edges` /
`check_library_free_calls` on the program import-check path. Syntax-checked only;
not end-to-end verified because `std._gpu.primitives.id` still stops earlier at
`_builtin_targets.mojo`'s `_metal_m1_target` (per this doc).

`std._gpu.primitives.id` does not get this far today. It stops at
`_builtin_targets.mojo`'s `_metal_m1_target`, an MLIR attribute template.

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

## 5. An import cycle leaves the back edge unbound

`std.sys` and `std.memory` import each other. A module already being built is
left off the link line of the ones it imports (`build_module_dylib`, "the caller
links us, we link them"), so a call along that edge has no library to bind. It no
longer refuses the module: the function that makes the call is left out
(`doc/ABI.md`, "Any definition the formal path cannot compile"), and a use of it
says that the two modules import each other. So which half of a cycle has its
bodies depends on which module the program imports first. Next step: compute the
exports of a module on the stack from its source, as the overload rows already
are, and bind them undefined until load time.
