# Formal module libraries: what is left of the export refusals

Status 2026-12-21. Concrete overloads now cross a module boundary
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

## 3. A struct returned across a module boundary

A function whose result is a struct of two or more fields copies it into a
block its caller passes as a hidden trailing word. The manifest publishes that
(`returns_frame`), and no importer reserves the block, so every such call
crashed or wrote through a stale register. It is refused by name since
2026-12-21 (`model.imported_frame_return_refusal`, both emitters).
`std.sys.arg.argv()` is the call that needs it: `KGEN_CompilerRT_GetArgV` is
defined in `runtime/fire_runtime.c` now, and the module builds as a library, but
no program can call `argv()`.

The missing fact is the struct's layout in the importing image. Next step:

1. Publish the layout beside `returns_frame["struct"]`: the block size
   (`struct_frame_block_bytes`) and each slot's name and declared type.
2. Rebuild a `StructDef` from it and seed the holder fixpoint's
   `by_name_returns_frame` (`build.py`, "The by-name view of `returns_frame`")
   with the imported callee. That one table drives the caller's reservation,
   `return imported()` and the field reads, so nothing else reserves a block.
3. A method call on the result needs the exported method symbol; keep refusing
   it until the holder's struct resolves to the exporting module.

Proof: `from lib import mk; var p = mk(5); print(p.x, p.y)`, the same value
returned through a local wrapper, and an `argv()` whose elements print, on both
architectures.
