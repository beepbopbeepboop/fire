# Gate: import-class-name-collision is red on master

**Job:** `import-class-name-collision`. Filed by the full gate at `45b9e40837`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py import-class-name-collision`), then fix the cause.

## Gate ledger

- **Last known working:** `cf0f6f0db3` integrate bug-mid-codegen-varargs-bool-var-prints
- **First known not working:** `45b9e40837` Merge branch 'master' into integ
- **Seen red in the full gate at:** `45b9e40837` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-45b9e408.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/hard/gate-import-class-name-collision.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status 2026-12-23: the cause, and why it is not one line

`26c774067` makes it red (`3a6329c07`, before it, is green): `import a` now puts `a`
in the unit whether or not anything is read from it, as it must, since the import
runs the module. The case has `import a` beside `from b import K`, and both modules
have a dataclass `K`. The unit then has one `typedef struct K`, the one of `a.py`, and `K()`
of `b` is stored and read through it: `k.x` prints `b`.

The bug is older than that commit. With both classes in use, exit 0 each time:

| program | CPython | before `26c774067` |
|---|---|---|
| `from a import K as A`, `from b import K`, both constructed | `b 9.5 4 1 0.5` | `b b 4 b 9.5` |
| `import a`, `from b import K`, `K()` and `a.K()` | `b 9.5 4 1 0.5` | `b b 4 1 0.5` |
| `import a`, `import b`, `b.K()` and `a.K()` | `b 9.5 4 1 0.5` | right |

So `_inline_bare_import_struct` (`mojo/backend_gimple/emit_resolve.py`) is right and
must not go back to dropping the module. What is missing is that a struct is known by
its bare name: `struct_field_types`, `_imported_dataclass_defs`, the typedef, `_init_K`,
`_alloc_K`, the class tag and the `_mojo_getattr_K` family are all keyed by `K`.

Next step: give the second class of a name in one unit a name of its own (its module and
its name), decided once where the unit's structs are collected in `gen_module_impl`,
and resolve the bare name through the import that bound it. `K.__name__` and the repr keep
the name of the source. Tests: the three programs above beside `same_named_dataclass`
in `test_import_class_name_collision.py`.
