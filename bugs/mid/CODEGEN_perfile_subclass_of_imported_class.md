# CODEGEN: per file, a subclass of an imported class has none of its base's methods

Found 2026-12-22 while fixing floats that cross files. "Per file" is the build in which each
module is its own object and the importer sees extern declarations only; run two files that way
with `test_codegen_imported_method_none_return.run_per_file(name, {'helper': .., 'main': ..},
want, tmpdir)`, which compares the run with CPython.

## Measured

```python
# helper.py
class Box:
    def __init__(self, w):
        self.w = w
    def read(self):
        return self.w
# main.py
from helper import Box
class Sub(Box):
    def dbl(self):
        return self.w * 2
b = Sub(3)
print(b.read(), b.w, b.dbl())           # CPython: 3 3 6
```

Compiled: `AttributeError: 'Sub' object has no attribute 'read'`. The same with an int or a
float. A subclass in the same file as its base works across files.

## Cause

`_merge_struct_inheritance` copies a base's fields and methods into the subclass, from the
`StructDef`s of the unit. Per file the base is an extern, so nothing is merged: `Sub(3)` runs no
`__init__`, and `Sub`'s struct lacks `w`.

## Status (2026-12-23): planning round, no fix landed

### Measured

The doc's next step was tried as written: the imported base's StructDef added to the
merge's base pool, read from the defining module's parse (`_parsed_import`), for `.py` homes.
That pool fixes the measured program (`3 3 6`). It does not fix the unit, and it cannot be
landed alone. Each program below, run per file with the pool in place (CPython value in
brackets; pre-fix the same programs fail loudly with `AttributeError` on the inherited name):

| helper.py | main.py | got | CPython |
|---|---|---|---|
| `SCALE = 10`; `Box.scaled` returns `self.w * SCALE` | `class Sub(Box): pass`; `print(Sub(3).scaled())` | `0` (silent) | `30` |
| `def g(x): return x + 1`; `Box.r` returns `g(self.w)` | `class Sub(Box): pass`; `print(Sub(3).r())` | `g: unavailable in compiled mode` then `0` | `4` |
| `class Inner` with `self.k = 7`; `Box.mk` returns `Inner()` | `class Sub(Box): pass`; `print(Sub(3).mk().k)` | `AttributeError: k` | `7` |

A top-level `from helper import SCALE, f` in the importer works per file: the importer reads
`helper__mojo_global_get_SCALE()` and calls the extern `helper_f`. Those registrations are
per-unit and keyed on the importer's own `from` statements, so an inherited body never gets them.

### Root cause, refined

There are two gaps, and the doc named only the first.

1. The merge has no base StructDef for a per-file unit, so `Sub` gets no base fields and no
   base methods. The pool fixes this.
2. Once the methods are grafted, their bodies are compiled into the importer's unit, where
   bare names resolve in the importer's scope. A body is written against its HOME module's
   scope: its globals, its functions and its classes. Copying the body across the file
   boundary is wrong by construction, and a pool alone turns loud failures into wrong output.

### Decision needed

- **A. Compile inherited bodies in the home's scope.** Synthesize the home's top-level names as
  from-imports for the unit, so the existing import registrations apply. Cost: unit-wide
  visibility of names the importer never imported, and collisions with the importer's own names,
  which the `own_bound` skip resolves in the importer's favour, against Python's scoping.
- **B. Forwarders (recommended).** The importer does not compile an inherited body at all. Its
  `Sub___m` is a forwarder to the definer's own symbol for `Box.m`, which the definer compiles
  once, in its own scope, and which existing imported-class call sites already call. Layout comes
  from the pool, and every call site and method table keeps its `Sub___m` name. No name
  resolution happens in the importer, and no code is duplicated. The recommendation is B.

### Plan for B (exact)

1. `mojo/backend_gimple/emit_infra.py`, next to `_imported_struct_bases`: add
   `_per_file_base_structdefs(gen, own_stmts) -> list`. Worklist over `(home module, its
   statements, StructDef)`. A base name is resolved first as a StructDef in that module's
   statements, then through its `FromImportStmt` edges with
   `mojo.middle.funcs_shared._find_symbol_home_pair(gen, _abs_module(ref, ctx), orig, 'struct', 0, True)`
   (returns `(home_module, home_name)` or `()`), then `gen._find_imported_struct(home, name)`.
   Skip `.py` homes that do not parse, generic (`bracket_params`) classes, and ids already seen.
   A draft of this function (about 70 lines) ran in this round: it made the doc's program print
   `3 3 6`, and the other cases in the table above failed as described. Re-create it from this
   description.
2. `mojo/backend_gimple/module_gen.py`, the `_base_pool` block (about line 26660): add an `else:`
   branch for `not (do_imports or link_imports)` that sets `_base_pool` to the helper's result.
   The merge itself (`gimple_codegen._merge_struct_inheritance`) needs no change.
3. `module_gen.py`, the `_decl_home` build (about line 26758): it maps method nodes only from
   `all_struct_defs`. Also map the methods of the pool entries, with `_imported_struct_home`
   or the pool entry's home module. Without this, `_inherited_method_src` does not mark the
   grafted methods as coming from the home, and step 4 cannot tell them apart.
4. `module_gen.py`, the method emission loop (about lines 24600-24650): for an inherited method
   whose `_inherited_method_src` names a foreign `.py` home, emit the prototype and a forwarder
   body `return <definer symbol>(<args>);`, with a pointer cast on `self` and the merged
   FunctionDef's C signature, instead of the body. Get the definer symbol's exact spelling
   from the probe's C (the `helper_<Class>___<m>` pattern), and handle overload ids the same way
   the definer names its own methods. Same-unit subclasses keep the body copy.
5. Test: `test_codegen_perfile_subclass_of_imported_class.py`, next to
   `test_codegen_imported_method_none_return.py`, using its `run_per_file`. Cases: the doc's
   program (`3 3 6`); inherited method reads a home global (`30`); inherited method calls a
   home free function (`4`); inherited method constructs a home class (`7`); a float field
   through `__init__` (`3.0 1.5`); a two-level chain across two files. The first five fail at
   HEAD (confirmed in this round). This round did not keep the file in the tree, since nothing
   passes yet. Its Done-when is that file passing.
6. Quick verification for the implementation round: that test, plus
   `test_codegen_imported_method_none_return.py` and `test_codegen_imported_float_slots.py`.
   The integrator runs `compile_stdlib.py` and `build_stdlib_dylib.py`, because the generated C
   changes for every stdlib class that derives from another file's class.

### Risks for the implementation round

- Forwarders change dynamic dispatch. A method table entry for `Sub___m` must still resolve, and
  the forwarder must have the same C ABI as the definer's method, including float and boxed-word
  returns. `test_codegen_imported_method_none_return.py` covers the boxed-None return shape.
- `.mojo` homes are not probed. Keep this to `.py` homes, as the doc's original step did, until a
  `.mojo` probe is measured.

## Done when

`python3 test_codegen_perfile_subclass_of_imported_class.py` passes (cases listed in step 5,
built and run through `run_per_file`). Then delete this doc in the same commit and run
`python3 tools/dangling_doc_refs.py --ratchet`.
