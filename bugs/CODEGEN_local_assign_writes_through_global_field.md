# CODEGEN: a function-scope write-only assignment to a global-shaped name writes through to the globals field

## Symptom

```python
g = False
def f():
    g = 5          # a LOCAL under real Python scoping (no `global g`)
    print(g)
f()
print(g)           # CPython: False -- the global was never touched
```

- CPython (`python3 -c`): `5` then `False`.
- fire.py interpreter (`python3 fire.py run`): `5` then `False` (same).
- Compiled path (`test_gimple_runner.compile_mojo_to_gimple_exe`):
  `5` then `True` -- measured 2026-12-15, work-11282, with and without
  the own-global-bool record fix in flight (the record fix does not change
  this shape's output; see Mechanism for why the two answers differ only
  in formatting of the same corrupted word).

The generated C shows the write going to the module struct inside the
function, not to a C local:

```c
void f (void)
{
  ...
  _t1 = 5;
  _root_globals.g = _t1;     /* <- the "local" rebinding the global field */
  ...
}
```

so the toplevel `print(g)` after `f()` reads the corrupted field (5,
formatted as a bool because the toplevel `g = False` store re-marked the
name -- the formatting half is consistent with the record; the VALUE is
the bug).

A method body has the same shape (`class C: def m(self): g = 5` writes
`_root_globals.g`), measured the same day.

The read-then-write sibling (`def f(): print(g); g = 5`) is a related
divergence: CPython raises `UnboundLocalError`, fire.py answers the read
off the global (`False`) and leaves the global unbound-by-the-write
(`False` at toplevel), the compiled path writes the field (`True` at
toplevel). Pinned nowhere yet; the write-only case above is the clean
one to fix first.

## Mechanism

`_gen_stmt_AssignStmt` (mojo/backend_gimple/emit_stmts.py) routes a
bare-name IdentExpr store to the globals struct when

```python
tname in gen._func_declared_globals
or (tname not in gen.var_types
    and getattr(gen, '_global_to_module', {}).get(tname) in (None, this_mod))
... and tname in gen._global_var_types
```

The second disjunct is the write-through: the name is not a local in
`var_types` (it never was declared as one -- this IS the first binding)
and this module owns a global of that name, so the store goes to the
field and NO local is declared. The branch's comment says the disjunct is
the BUG-2026-018 interpreter-parity fix ("the read half of
`_passed + 1` already resolved to the module global while this write used
to create a dead local") -- correct for a function that READS the name
before/without binding it, but it also fires for a WRITE-ONLY binding,
which under real Python scoping (and under fire.py's own interpreter,
measured) binds a local and leaves the global alone.

## Exact next step

1. Split the disjunct on "does this function READ the name": route to the
   field only when the function body reads `tname` somewhere (the
   BUG-2026-018 parity case -- `_passed + 1`, `check()`/`assert_*`
   increments -- reads then writes, so the field route must stay); a
   write-only bare-name binding declares a local instead (the regular
   local path below the branch already does the declaration). The
   read-prescan can mirror `_phase17_scan_global_reassignments`'s
   module-wide walk of function bodies (it already collects `global`
   rebinds per function; a "bare reads of name N in function F" table is
   the same shape), or a per-function first-read-at-lowering-time mark if
   a pre-pass is not wanted -- measure which fits the FuncState
   save/restore boundaries.
2. Pin next to the write-through shapes: the write-only function case
   above (global untouched after the call), the method case, and the
   BUG-2026-018 parity case itself (`_passed + 1`-style read-then-write
   incrementing the global -- whatever test_framework.mojo shape that fix
   landed for must keep passing). The read-then-write UnboundLocalError
   shape can stay unpinned (CPython raises; fire.py is lenient; pick the
   interpreter's answer as the oracle if pinned at all).
3. Byte-compare generated C outside the write-only-global-name shape.

Found while fixing the own-module global bool print bug (that fix's
record is consistent with this shape's corrupted field -- the mirror at
the routing branch keeps the record describing what the field holds; the
field's value is what is wrong).