# Formal module libraries: what is left of the export refusals

Status 2026-12-22. Concrete overloads now cross a module boundary
(`formal/overloads.py`, `doc/ABI.md` "Functions and methods"), and an import
that has nothing to bind needs no library. Five things are left (numbered from
2; item 1, a dead GPU arm in a library refusing it, is fixed and pinned by
`gpu_branch_in_a_library_is_not_asked` in `test_formal_external_call.py`).

## 2. Two templates of one name

`formal/template_overloads.py` selects by argument kind, by conformance to a
declared bound and by preferring a bound to `AnyType`
(`test_formal_template_overloads.py`). A bracket naming an enclosing bracket
parameter or a `comptime` constant is spelled by what it stands for
(2026-12-30). Left:

- An imported struct is judged by the traits it declares only when the call is
  resolved (`formal/overloads.py`). The instantiation
  (`monomorph._fn_template_source`) reads the template module's text alone, so
  where the two disagree the call is refused. Next step: hand `monomorph` the
  importer's struct bases, in its memo key.
- An unknown trait takes the first declaration.
  `std/algorithm/backend/tile.mojo` is told apart by arity and list kinds only.
- A bracket parameter named in a default of a generic function is not
  substituted when the function is instantiated, so `y: Int = pick[T](1)` of a
  called `outer[Int]` is refused.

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
- **`len(argv())`, `argv()[1]`, `for a in argv()`** (`std.sys.arg`). The words
  are right (`argv()._len` is the count) and all three are refused. 2026-12-30:
  a frame-returning call used as a container operand is bound to a temporary
  first (`build._hoist_frame_container_operands`); before, `argv()[1]` printed
  `(null)` and `for x in mk()` ran a field's value times.
  Left: `len` emits `Span_…___len__`, which NO library compiles. `Span` is a
  prelude name in `arg.mojo`, so the instantiated struct is declared (from the
  `formal-mono` text the manifest's `returns_frame` names) and its methods are
  never built; importing `std.collections.span` in the program changes
  nothing, and `from std.memory import Span` is refused (`dict.mojo: formal
  dylib has no public functions`). Next step: the library that returns an
  instantiated struct compiles and exports the methods of it that compile
  (`uncompiled` for the rest), then `for` lowers through `__iter__`.
- `from std.sys import argv` is `formal/hostmods/sys.mojo`'s Python `sys.argv`,
  an admitted empty list, not `std.sys.arg.argv`.

## 4. `Slice.write_to`, called

Importing `std.builtin.builtin_slice` works and `slice()` runs, because a method
nothing calls is left out together with what it calls
(`monomorph.without_dead_templates`). A program that calls
`s.write_to(w)` with a writer of its own is refused, on both architectures:

    Slice_write_to__existential_Out: `argument self.start` is an `Optional[Int]`
    used where only its payload or a test for `None` is lowered

The program has to annotate the slice (`var s: Slice = slice(1, 5, 2)`);
unannotated, the call is refused earlier as a template given no type.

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

## 6. Printing a struct that writes its own text, in a library

A program's own `print(x)` is spelled as `write_to`'s writes
(`formal/writable_print.py`, `test_formal_writable_print.py`) when the method
does nothing with its writer but `write` / `write_string`. A library's prints,
an imported struct's `write_to`, and `String(x)` / `str(x)` are refused as
before. Next step: run the rewrite on a library's sources before
`monomorph.without_undemanded_originals` removes `write_to`
(`bugs/focus/step-22-verdicts-c.md` row 29).
