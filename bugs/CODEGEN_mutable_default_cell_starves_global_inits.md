# CODEGEN: a mutable-default cell starves `_module_global_inits`, and the next declared global dies `KeyError: 'root'`

Found 2026-12-08 while pinning a fix for
`COMPILE_FAIL_Tools_c-analyzer_c_common_scriptutil` (a test fixture needed a
mutable `[]` kwonly default; the build died before any codegen of the
fixture's own shape mattered). NOT that bug — this one reproduces without
any generator delegation, cross-module import, or coroutine shape, and it
reproduces with the scriptutil padding fix reverse-applied (it is
independent of it).

## What runs, what happens

```
CWD = '.'


def g(x, *, t=[]):
    yield x


for v in g([1]):
    print(v)
```

`python3 fire.py build -o out kt5.py` (any module-level constant instead of
`CWD = '.'` works too — the constant is the SECOND ingredient, see below):

```
Error building: 'root'
...
  File "mojo/backend_gimple/module_gen.py", line 25489, in gen_module_impl
    _gmp_fill_missing_global_decls(self, _declared_global_inits, _declared_globals, ...)
  File "mojo/backend_gimple/module_gen.py", line 8080, in _gmp_fill_missing_global_decls
    self._module_global_inits[current_mod_name][_gname_s] = init_code
KeyError: 'root'
```

Expected: the build succeeds (the program prints `[1]`). The same module
WITHOUT the module-level constant (`def g(x, *, t=[])` + the top-level loop
alone) builds and runs fine, and so does the same module with a FAITHFUL
kwonly default (`t=None`): the crash needs BOTH ingredients below.

## The mechanism (read off the tree, 2026-12-08)

1. A mutable container default (`t=[]`, also `{}` / `set(...)`:
   `ListExpr`/`DictExpr`/`SetExpr`) on a function's parameter makes the
   def-site cell emitter (`module_gen.py` ~15889-15926, the
   `_dflt_cells`/`_mojo_dflt_<fn>_<param>` static cell) register the cell as
   a module global. Its guard creates ONLY the list:

   ```python
   if _mod not in gen._module_globals:
       gen._module_globals[_mod] = []          # <-- no _module_global_inits[_mod]
   gen._module_globals[_mod].append((_cell, _ctype, _ctype))
   ```

   (`_mod` is `"root"` when `gen.module_name` is empty — the same fallback
   at line 24765.)

2. Later, `_gmp_fill_missing_global_decls` seeds its own guard from that
   list (line 24766):

   ```python
   if current_mod_name not in self._module_globals:
       self._module_globals[current_mod_name] = []
       self._module_global_inits[current_mod_name] = {}
   ```

   The cell already created `_module_globals['root']`, so the guard is
   FALSE and `_module_global_inits['root']` is NEVER created.

3. The registration loop then reaches the next declared global whose
   composite key is not already in `_mg_seen` (the cell's own entry IS
   seeded from the list at 24781-24784, so the cell itself is skipped —
   which is why a mutable-default module with NO other global is fine), and
   the write at line 8080 hits the missing dict: `KeyError: 'root'`.
   In the 8-line repro the next global is the module-level constant `CWD`.

So: the cell path and the fill loop disagree about who creates
`_module_global_inits[mod]`. Any module combining a mutable-default cell
with another registered global (a module-level constant is the easiest)
dies here, at gen_module time, before any of its own codegen is exercised.

## Why it is not wider than it looks

The part-4 generator fixture (`consume(entries, *, sep=',', start=[])` in
`test_gimple_generator_runner.py`) has the mutable default but no second
global in its entry module, so it passes; the real
`Tools/c-analyzer/c_common/scriptutil.py` closure builds green (exit 0), so
nothing in that corpus hits the combination today. It is a latent trap for
the next module that has both.

## Next step

Make the two creators agree. The smallest honest fix is at line 8080 (and
any sibling write into `_module_global_inits[current_mod_name]`): create
the dict on demand —

```python
self._module_global_inits.setdefault(current_mod_name, {})[_gname_s] = init_code
```

— or make the cell path (15919-15921) create both dicts together, the way
24766-24768 does. Prefer ONE of the two, not both halves of the same
assumption; the fill-loop write is the one that must never assume the dict
exists, because the cell path runs at def time and can precede any number
of registration orders. Then pin the 8-line repro above (build + run,
output `[1]`) next to the other `params/06` mutable-default cases — the
cell mechanism's own regression home.

Note the comment at 8072-8078: the flat `_this_mod_inits` write and the
nested write are kept in sync deliberately (the nested one "for any
cross-invocation read") — whichever fix lands, keep both in sync.