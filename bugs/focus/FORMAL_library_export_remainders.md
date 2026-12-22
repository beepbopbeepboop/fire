# Formal module libraries: what is left of the export refusals

Status 2026-12-22. Concrete overloads now cross a module boundary
(`formal/overloads.py`, `doc/ABI.md` "Functions and methods"), and an import
that has nothing to bind needs no library. Three things are left.

## 1. `readfirstlane`: an uncompiled template body refuses the module

`std/sys/intrinsics.mojo` declares two `readfirstlane` overloads and both are
templates, so neither has a boundary symbol. The only call in `std/_gpu` is in
`std/_gpu/primitives/id.mojo::_warp_id[*, broadcast: Bool = False]`, under
`comptime if broadcast: comptime if is_amd_gpu():`, which is dead on arm64 and
on x86_64.

Two facts combine, both read from the code:

- `formal/imports.py::check_library_free_calls` walks every body in the file,
  including a function template nobody has demanded.
- A library keeps its undemanded function templates and compiles them
  generically. `_without_own_template_bodies(drop_dead_fn_templates=…)` drops
  them for an executable only; its docstring gives the reason, which is that a
  library is several sources and the helper sees one at a time.

So skipping template bodies in the check alone moves the refusal to the bind
audit. Next step, in this order:

1. In `build_module_dylib`, where all of the library's sources are in hand,
   compute the function templates no source names outside their own body and
   drop them (`monomorph._dead_fn_template_names` over the union). This changes
   what every library contains, so it needs the full formal suites.
2. Skip those same bodies in `check_library_free_calls`.
3. `comptime if is_amd_gpu():` and the other GPU predicates are folded when an
   image is compiled (`build.drop_gpu_target_branches`), but
   `check_library_free_calls` reads the module's own parse, before that. Give it
   the folded statements, so `_warp_id` demanded with `broadcast=True` passes.

Proof: a library with an undemanded template calling an overloaded imported
template builds; the same template demanded is still refused.

## 2. Two templates of one name

`formal/monomorph.py` instantiates by NAME and takes the first template
(`_fn_template_source`). `formal/overloads.py::_Resolver._template_call` refuses
a call the first cannot take. A call that fits the first AND another is still
given the first body, as before. In the stdlib that is 77 call sites
(`size_of[T]` beside `size_of[dtype]`, `abort`, `alloc`, `get_defined_string`,
…). None is known to be wrong; none has been shown right either.

Next step: make the demand key `(name, overload)`, with the overload chosen from
the bracket parameters' kinds as well as the arguments, and mangle it into the
instantiation's symbol. `std/algorithm/backend/tile.mojo` needs the same.

## 3. What a caller cannot do with a struct an imported function returns

The call itself works (`build._imported_frame_returns`,
`model.imported_returned_struct`). Left:

- **Two modules' structs of one name.** An image keys its structs by bare name,
  so a program holding `base.P` and `other.P` is refused by name. Next step: key
  the struct table by `(declaring path, name)`.
- **`len(argv())`, `argv()[1]`, `for a in argv()`.** The result is a
  `Span[StaticString, …]` instantiation. `len` emits a call to its `__len__`,
  which the library that instantiated it does not export, and the other two are
  refused as container operations on a frame. The words are right:
  `argv()._len` is the count and `_data` points at two-word strings.
  Next step: export the demanded `Span` methods from the module that
  instantiates them, then lower `x[i]` and `for` through `__getitem__` and
  `__iter__` when the operand is a frame.
- **A library that constructs an imported struct** (`from base import P` and
  `P(1, 2)` in a module something else imports) is refused as having no
  declaration. `build._returned_struct_declarations` already reads one for a
  returned struct; the same reader would serve a constructed one.
