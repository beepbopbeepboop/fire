# CODEGEN: the importer's classattr seed clobbers an imported module's post-hoc class attribute

**Area:** class-attribute globals / `_mojo_classattr_init` seeding across a
from-import closure. Filed 2026-12-22 while building the gate-enum-desugar
regression (that fix landed; this is a separate latent defect it exposed).

## Symptom

An imported module assigns a class attribute post-hoc from an INLINE CALL
(`Kind.TYPES = frozenset([Kind.TYPE])`); the definer's toplevel builds and
stores the value, but every later read from the entry module sees the type's
ZERO value (an empty set). Membership tests and reads answer against an empty
container — a silent wrong answer, exit 0.

## Reproduce

Module `member_needle_mod.py`:

```python
from enum import Enum
class Kind(Enum):
    TYPE = 'typedef'
    DECL = 'decl'

    @classmethod
    def group_name(cls, m):
        return 'type' if m in cls.TYPES else m.value

Kind.TYPES = frozenset([Kind.TYPE])
```

Entry `__main__.py`:

```python
from member_needle_mod import Kind
print(Kind.group_name(Kind.TYPE))
print(Kind.group_name(Kind.DECL))
```

Compile with `compile_to_gimple(..., do_imports=True)` + `gcc -fgimple`
(the closure path; any harness works — `test_enum_desugar.py`'s
`_run_compiled_closure` shape).

- **Got:** `typedef` / `decl` — the membership test answered False for TYPE.
- **Expected (CPython):** `type` / `decl`.

## Mechanism (measured in the generated C)

- The definer's toplevel builds the set (`mojo_set_new` + `mojo_set_add_int`
  per member) and stores it into the file-scope classattr global
  `_classattr_Kind__TYPES` (a tentative definition shared by both TUs).
- The ENTRY's `_toplevel` calls `_mojo_classattr_init()` FIRST
  (`mojo/backend_gimple/emit_funcs.py` `_cai_call`, "Initialize this
  module's class-attribute defaults before ANY of its top-level statements
  run"), and the entry's `_mojo_classattr_init` body re-assigns
  `_classattr_Kind__TYPES = mojo_set_new();` — the zero seed for a set-typed
  attribute, because the entry's TU cannot see the definer's stored value.
- `main()` runs `_member_needle_mod_toplevel()` then `_toplevel()`, so the
  zero seed lands LAST and wins. The body/seed emission lives around
  `mojo/backend_gimple/module_gen.py:32575-33025` (`class_attr_inits`).

## Why the shapes around it are unaffected

- Variable RHS (`TYPE_GROUP = frozenset([Kind.TYPE]); Kind.TYPES =
  TYPE_GROUP`) creates NO classattr global at all — the read lowers to a
  dynamic `mojo_class_getattr` — so it never hits the seed. (This is why the
  enum-desugar closure tests missed it; the new
  `test_struct_needle_membership_under_solver_defaults` in
  `test_enum_desugar.py` uses this shape.)
- Literal RHS (`Kind.EXTRA = 'extra'`) seeds the SAME literal
  (`_classattr_Kind__EXTRA = "extra"`), so a late re-seed is idempotent and
  harmless. Only a computed/call RHS gets a zero seed that differs from the
  stored value.

## Exact next step

1. Find where the importer's `class_attr_inits` picks up entries for
   post-hoc attributes of from-imported classes (`module_gen.py` around
   32575-33025; the call site is `emit_funcs.py:5991-6017`).
2. Decide the ownership rule and implement it: a `_mojo_classattr_init` seed
   must only re-seed attributes whose store runs in THIS TU's toplevel — or
   the seed for an imported class's attributes must run BEFORE any imported
   module's toplevel stores (today the entry's init runs after all of them).
   A zero seed for a value another module computes is wrong under either
   ordering if it runs after that module's store.
3. Pin the test: the module/entry pair above must print `type` / `decl`;
   put it next to the classattr-area tests (or `test_enum_desugar.py`'s
   closure cases, where the shape was found).

## Done when

The pair above prints CPython's output through `do_imports=True` codegen,
the pinning test is registered or run next to the area's tests, and this doc
is deleted in that commit.