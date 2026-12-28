# CODEGEN: a stdlib module read as a value is still 0 — the user-facing import name misses the registered module string

Carried over 2026-12-28 from item 2's named remainder in the compiled-path
gap list found in the self-host dump-match work (that doc was deleted with
its fix; this is the part of item 2 that is still open). Item 2 fixed the
marker itself: a module name read as a value is now
`mojo_module_object(<module name>)` — the word `sys.modules` holds — instead
of the marker 0, `type(v)` answers `module` and the repr is
`<module 'NAME'>`. Verified with an inlined local module (identity, type,
`is not None`; `tools/ratchet_cases/module_value_is_object.py` and
`test_module_value_object.py` pin it). What is STILL broken is the name the
lookup is given for stdlib imports.

## What was measured (2026-12-28, in the tree that had the dylib)

* **stdlib user-facing names are still 0.** `import os` resolves to the
  dylib's `std/os/__init__.mojo`, which registers under its INTERNAL name
  (`sys.modules` holds 260 entries, `std_os___init__` among them — the
  dylib's registrations ARE visible to the binary, so this is naming, not
  state). `mojo_module_object("os")` misses and answers 0.
* A module's repr lacks CPython's ` from '<source path>'` qualifier (the
  compiled runtime tracks no source paths — imported modules carry the
  `<bootstrap>` sentinel). Cosmetic; a print-vs-CPython case would diverge.

## The code path, unchanged as of this filing

`_gen_stmt_ImportStmt` (mojo/backend_gimple/emit_funcs.py) records
`imported_symbols[local_name] = {'module': <the user-facing name>}`, and the
marker arm (mojo/backend_gimple/emit_exprs.py, the `_module_alias_names`
read) emits `mojo_module_object(_real or name)` with `_real` = that
user-facing string. The dylib registered the stdlib module under its
path-derived spelling, so the two never meet for `import os`-style imports.

## Exact next step

At the marker arm, map the user-facing import name to the registered module
string (the codegen resolves `os` to its stdlib path;
`module_gen._gmp_module_object_accessors`'s `mod_str` is the registered
spelling) and emit that lookup — or register the public name beside the
internal one in `mojo_register_module_object`. Then pin with a program that
imports a stdlib module and reads it as a value (`type(v)`, `v is not
None`) through `fire.py build` — that needs the stdlib dylib, so it is a
heavy pin; the unit-level pin is the emitted lookup name.

The repr-qualifier remainder is cosmetic and folds into the same doc: the
runtime would have to track source paths to answer CPython's full
`<module 'os' from '...'>` spelling.