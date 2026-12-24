SPLIT: CODEGEN_module_alias_attr_chain_null_der-part1, CODEGEN_module_alias_attr_chain_null_der-part2

# CODEGEN: `import mod as M` + `M.Class.<attr>` binds the class to 0 and the binary segfaults

**Area:** attribute resolution for an uppercase module alias used as the
base of a nested attribute chain. Filed 2026-12-22 while building the
gate-enum-desugar regression (that fix landed; this is a separate pre-existing
defect — it reproduces with `FIRE_TSOLVE_PARAMS=0` too).

## Symptom

Valid Python crashes at run time:

```python
import member_needle_mod as M
print(M.Kind.group_name(M.Kind.TYPE))   # SIGSEGV in _mojo_dispatch_getattr
```

The entry lowers `M.Kind` to a `0` stub —
`_t2 = 0;  /* class attr M.Kind — UNRESOLVED import, not yet inlined as a
struct */` — and the next attribute read dereferences the NULL:
`_mojo_dispatch_getattr((void *)0, "group_name")` → exit 1 with a backtrace
through `_mojo_dispatch_getattr` ← `_toplevel` ← `main`.

## Reproduce / measured shapes

Module `member_needle_mod.py` (any class with a classmethod works; the
enum-desugar regression's module is the one used here), entry variants:

| entry | result |
|---|---|
| `import ... as M` + `M.Kind.group_name(M.Kind.TYPE)` | **SIGSEGV** (method-call chain) |
| `import ... as M` + `print(M.Kind.TYPE.value)` | **SIGSEGV** (member read on the chain) |
| `import ... as M` + `K = M.Kind` then `K.group_name(...)` | works |
| `import ... as M` + `f(M.Kind)` (class as an argument) | works |
| `import ... as mm` (lowercase alias) + `mm.Kind.group_name(...)` | works |

So a BARE `M.Kind` as a value resolves (assignment RHS, call argument);
`M.Kind.<anything>` as the BASE of another attribute crashes. And the alias's
case is the trigger: a lowercase alias takes the working path.

Expected (CPython): the uppercase-alias shapes print what CPython prints
(`type` for the row above, once the classattr-seed clobber — an importer's
`_mojo_classattr_init` re-zeroing a computed post-hoc class attribute after the
imported toplevel stored it, fixed by running the seed before any sub-module
toplevel — is out of the way; with a plain class and no post-hoc attribute the
printed value is unambiguous).

## Mechanism pointer

`mojo/backend_gimple/emit_exprs.py:4572-4580`: the stub's guard is
`module_name in gen.imported_symbols and ... and module_name[:1].isupper()` —
written for a CLASS NAME used as an attribute base (`Parameter.VAR_POSITIONAL`
in enum.py's `__signature__`, per the comment above it), but a single-letter
UPPERCASE module alias (`M`) satisfies the same PascalCase heuristic, so the
stub fires for `M.Kind` before the "real module alias" resolution below it
(from 4582: `lx.Token` where `import lexer as lx`) can answer. The nested
call-target/attribute-base path reaches the stub; the value path
(assignment/argument) reaches the real resolution — which is why the table
above splits on base-vs-value.

## Exact next step

1. Trace which lowering path handles the base of a nested Attribute inside a
   call target (`M.Kind.group_name`) versus a standalone attribute value
   (`K = M.Kind`), and confirm both meet at `emit_exprs.py:4572`.
2. Keep real module aliases out of the stub: test `module_name` against the
   registered module aliases (the importer's module table) BEFORE the
   `isupper()` class-name heuristic, or order the module-alias branch (4582)
   ahead of the stub and let it decline for non-struct members.
3. At minimum, when the stub does fire for a genuine unresolved import, the
   program should fail with a diagnostic, not a NULL dereference — but the
   resolution fix is the real one.
4. Pin the test: the two SIGSEGV rows above must print CPython's output
   through `do_imports=True` codegen; put it next to the import-resolution
   tests (or `test_enum_desugar.py`'s closure cases, where the shape was
   found).

## Done when

Both crash shapes print CPython's output, a diagnostic replaces any remaining
NULL-deref stub path, the pinning test runs next to the area's tests, and
this doc is deleted in that commit.