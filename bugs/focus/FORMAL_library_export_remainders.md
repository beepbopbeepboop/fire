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
3. If `_warp_id` is demanded with `broadcast=True`, fold `comptime if` on the
   target predicates (`is_amd_gpu`, `is_nvidia_gpu`, `is_apple_gpu`) before the
   callee check. No such fold exists on this path.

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

## 3. `KGEN_CompilerRT_GetArgV` has no provider (owner's decision)

`std/sys/arg.mojo::argv` calls it to fill a `Span[StaticString]`. It is Modular's
compiler runtime; nothing on a formal link line defines it
(`step-22-verdicts-d.md`, row 40).

It is no longer one file's problem. Measured 2026-12-21, arm64:
`std/atomic/atomic.mojo` gets past its `is_apple_gpu` calls and stops here,
because its `std.memory.unsafe` import reaches `std/sys/arg.mojo` as a library.

| option | what it takes | cost |
|---|---|---|
| A. Define it in `runtime/fire_runtime.c` | the runtime dylib is already put on a formal link line for `mojo_*` calls (`build.py::runtime_library`); admit this name too, and read `_NSGetArgc`/`_NSGetArgv` on Darwin and the process arguments on Linux, since a formal entry stub never calls `mojo_set_argv` | pins the `Span`/`StringSlice` layout in C; the proof treats it as an external call |
| B. Entry stub saves argc/argv and the backend emits the function | both backends' stubs, the start-state model and every example proof | largest; nothing external to trust |
| C. Link Modular's own runtime library | a binary dependency on the link line | not self-contained |
| D. Keep refusing | nothing | `std.sys` as a whole stays unbuildable as an entry file |

A is the smallest change that gives a correct answer. Not checked: whether this
path lays `Span[StaticString]` out as the pointer/length pairs the callee
writes. That has to be measured before A is written.
