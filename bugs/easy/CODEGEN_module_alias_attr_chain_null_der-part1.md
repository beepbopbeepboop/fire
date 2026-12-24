# CODEGEN: keep real uppercase module aliases out of the "UNRESOLVED import" stub

**Area:** attribute resolution for an uppercase module alias used as the
base of a nested attribute chain. Split from
`bugs/hard/CODEGEN_module_alias_attr_chain_null_deref.md` (hard — no slot:
opus).

## Goal

The stub guard at `mojo/backend_gimple/emit_exprs.py:4624`
`(module_name in gen.imported_symbols and ... and module_name[:1].isupper())`
was written for a CLASS NAME used as an attribute base
(`Parameter.VAR_POSITIONAL` inside enum.py's `__signature__`). A single-letter
UPPERCASE module alias (`import member_needle_mod as M`) satisfies the same
PascalCase heuristic, so the stub fires for `M.Kind` and emits `_t = 0`,
which the next attribute read (`M.Kind.group_name`) dereferences as NULL —
SIGSEGV.

The real module-alias resolution branch just below (from line ~4664,
`module_name in gen._module_alias_names`) is never reached for the crash
shape because the stub returns first. Value-path reads (`K = M.Kind`, `f(M.Kind)`)
and lowercase aliases (`mm.Kind.group_name`) are unaffected because they reach
the real resolution.

Keep real module aliases out of the stub: test `module_name` against
`gen._module_alias_names` (the importer's registered module alias table) BEFORE
the `isupper()` class-name heuristic. If `module_name` is a known alias, skip
the stub entirely and let the real module-alias branch answer.

## Acceptance

- `emit_exprs.py:4624-4633`'s stub guard gains an extra condition
  `module_name not in getattr(gen, '_module_alias_names', ())` (i.e. aliases
  are excluded from the "UNRESOLVED import" stub).
- For `import member_needle_mod as M` with `M.Kind.group_name(M.Kind.TYPE)`,
  `M.Kind` resolves through the real module-alias path instead of emitting
  the `_t = 0` stub; the subsequent `.group_name` call no longer dereferences
  NULL.

## Done when

Run this one-line reproduce (under `tools/memslot.py --gb 8`):

    python3 -c "
import member_needle_mod as M
print(M.Kind.group_name(M.Kind.TYPE))
"

(where `member_needle_mod.py` is any module with a class having a classmethod)
and confirm it prints CPython's output (`type`) instead of SIGSEGV. This is
checked by compiling the same program through `compile_to_gimple` and comparing
stdout against CPython; add a quick pin test next to the import-resolution
tests (part 2).
