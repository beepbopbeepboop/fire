# CODEGEN: `del globals()[name]` is silently ignored in the compiled path

**Status: open. Found 2026-12-09 on `work/bug-codegen-globals-subscript-store-new`
(the branch that gave a compiled module a run-time `globals()` overflow
namespace). Deletions were listed as out of scope by
`CODEGEN_globals_subscript_store_new_module_global`; that doc is deleted with
its bug fixed, so the gap is carried here rather than lost.**

## What was run

    for k in ["a"]:
        globals()[k] = 1
    print(a)
    globals()["lit"] = 7
    print(lit)
    del globals()["a"]
    try:
        print(a)
    except NameError as e:
        print("gone:", str(e))
    print("still here")

`python3 <prog>` and `python3 fire.py build -o <bin> <prog>` (a few seconds,
under the 8 GB memslot).

## What was seen

CPython prints:

    1
    7
    gone: name 'a' is not defined
    still here

The compiled binary prints:

    1
    7
    1
    still here

so the `del` ran with no effect and the name still has its value. Exit status
is 0 in both. `globals()["lit"] = 7` (a literal, never-bound key) is stored and
read correctly — only the deletion is dropped.

## What was expected

A deletion through `globals()` removes the module binding, so the next bare
read is `NameError`. A `globals()` dict is a real dict: deleting a key that is
absent raises `KeyError` (not `NameError`), and that distinction matters for
the fix below.

## Why it is silent

`_gen_stmt_DelStmt` (`mojo/backend_gimple/emit_stmts.py:5613`) lowers a
subscript target's `target.obj` with the ordinary `lower_expr`, and a
`globals()` call lowers to `emit_infra.lower_module_globals_read` — a FRESH
snapshot dict rebuilt from the struct fields and the overflow namespace. The
`del` therefore removes a key from that temporary dict and drops it; the
module's own storage is never touched. Assignment is special-cased
(`emit_stmts.py:1639` calls `emit_infra.lower_module_globals_setitem`); the
`DelStmt` path has no equivalent.

## Exact next step

1. In `_gen_stmt_DelStmt`, before its generic `SubscriptExpr` branch, detect
   `emit_infra.is_module_globals_call(gen, target.obj)` (the same predicate the
   assignment path uses) and dispatch on the key, mirroring
   `lower_module_globals_setitem`:
   - a literal key is decided at build time; a run-time key needs the same
     comparison chain over `module_globals_bound_names(gen)`.
2. A key that names an overflow-namespace entry (a name created at run time)
   is deletable: call `mojo_dict_del_item` on the module's overflow dict
   (`emit_infra._mg_overflow_field_ref`). A missing key must raise `KeyError`
   (which is what `mojo_dict_del_item` already does), not `NameError`. After
   the delete, the bare-name read already raises `NameError`
   (`mojo_globals_overflow_get_boxed`).
3. A key that names a name BOUND AT COMPILE TIME cannot be deleted: its
   binding is a single typed C field with no presence bit. Do not silently
   ignore it. Either refuse the BUILD with a diagnostic naming the field (the
   honest interim, matching how the store refuses re-typing a field), or give
   every read of such a field a tombstone check — a real design decision, not
   a local patch.
4. Tests, in `test_module_globals_compiled.py` next to the store cases: the
   program above (overflow-created name deleted, then read -> `NameError`), a
   run-time-key delete, and whatever the chosen bound-name policy is (a
   build-time diagnostic, or the tombstone behaviour).

## Notes

- Measured on a tree with the overflow namespace and master's caller-scope fix
  (`c29b54a90`); neither changes this path.
- `del globals()[k]` for a run-time key is not known to differ from the literal
  form, but note it if it does while fixing.
