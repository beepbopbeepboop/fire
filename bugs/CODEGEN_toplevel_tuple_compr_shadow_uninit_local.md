# Top-level tuple-target list comprehension: the post-comprehension read hits an uninitialized local

Found 2026-12-15 while writing regression guards for
bugs/CODEGEN_tuple_slot_is_none_nested (DELETED with its fix); a pre-existing
defect that guard work surfaced, not caused by that fix. All repros via
`compile_mojo_to_gimple_exe` (the `test_gimple_runner` helper),
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`.

```python
a = 99
print([a for a, b in [(0, 10)]])
print(a)          # compiled ['<the exe's own argv[0] path>'] -- want 99
```

The compiled program prints a LIST CONTAINING A STRING (measured: the process's
own argv[0] -- the executable path), i.e. the read resolved a garbage word as a
heap string. The pre-fix source printed `0` for the same shape: also wrong
(CPython: 99), also an uninitialized read -- the tuple-slot fix changed the
stack layout (the local's declared type went `int` -> `int64_t`), which changed
which garbage the read returns. Both are undefined behavior; neither is the
answer.

The three neighboring shapes all work (measured 2026-12-15, post-fix):

```python
def main():                       # function-local: works, prints 99
    a = 99
    print([a for a, b in [(0, 10)]])
    print(a)
a = 99                            # top-level SINGLE-target: works, prints 99
print([a for a in [1, 2]])
print(a)
a = 99                            # top-level ZIP tuple-target: works, prints 99
print([a for a, b in zip([0, 7], [10, 20])])
print(a)
```

So the defect is specific to TOP-LEVEL + TUPLE-TARGET + `_compr_list_loop`.

## Root pointers (measured by dumping the generated C)

- The broken program declares a local `int64_t a;` in the module-init function
  that is NEVER written: the top-level store went to the global
  (`_root_globals.a = _t1;`), the comprehension bound its own shadow
  (`_shadow1_a = ...`), and the final `print(a)` lowered to
  `mojo_cstr_or_int_str(a)` -- the bare local, not `_root_globals.a`. The
  working zip program declares NO local `a` at all and its final print reads
  `_t24 = _root_globals.a;`.
- So the write side and the read side disagree about where the bare name lives:
  the tuple-target declaration path minted a local the assignment never wrote,
  while the read (`_lower_IdentExpr`'s module-global branch, gated on
  `(name in _func_declared_globals or name not in var_types)` per
  `_compr_target_is_shadowed`'s docstring) should have resolved the global.
  `_compr_target_is_shadowed` / `bare_global_read_plan` (mojo/middle/module_shared.py)
  are the write-side decision the docstring says mirrors the read -- the
  tuple-target path evidently departs from it somewhere (the single-target and
  zip paths do not).
- WHO declares the unwritten local is not yet pinned: the declaration precedes
  the comprehension's shadow in the decls list, so it is emitted before
  `_compr_bind_target`'s force-mint -- candidate: the top-level AssignStmt
  path or the tuple arm's own `_declare_target_name`/`_compr_bind_target`
  sequence declaring the leaf name even when it shadows.

## Next step

1. Dump the decls + `_c_names`/`var_types` state for the broken program at each
   declaration site (instrument `_declare_var` with the caller stack, as done
   for the tuple-slot work) to find who declares the unwritten local `a` and
   why the read resolves it instead of `_root_globals.a`.
2. Make the top-level tuple-target comprehension agree with the single-target
   and zip paths: either no local is declared for a name the read resolves as
   a module global, or the post-comprehension read resolves the global like the
   zip program's does.
3. Quick test: the repro above through `compile_mojo_to_gimple_exe`, exact
   stdout compare (`[0]\n99\n`), plus the three working shapes as guards.
