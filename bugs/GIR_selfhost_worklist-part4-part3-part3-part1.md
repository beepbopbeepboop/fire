# GIR self-host worklist part 4 part 3 part 3, part 1: `module_gen`'s returned-literal `None` test goes through the one predicate

Split from `bugs/hard/GIR_selfhost_worklist-part4-part3-part3.md` (see its SPLIT line). The parent
doc owns the `'n'`/`'b'` per-slot kind bytes a list literal records on the self-hosted compiler.
Part 1 of the grandparent (`d6c9a9042`) consolidated the literal-`None` test into ONE function,
`is_none_literal_expr` (`mojo/middle/exprtypes.py:1013`,
`isinstance(e, NoneLiteral) or (isinstance(e, IdentExpr) and TypeLattice.is_none_type(_as_str(e.name)))`),
and routed `emit_exprs` / `emit_infra` / `resolve_shared` through it, each as a real delegating def
(a renamed-import alias is a stub returning 0 in the compiled compiler). `mojo/backend_gimple/module_gen.py`
was missed. Three raw `TypeLattice.is_none_type(<node>.name)` reads remain on the returned-literal
kinds path (`416ccecbb`):

| site | what it decides |
|---|---|
| `module_gen.py:1112`, in `_list_literal_slot_kinds` (def at `:1079`) | the long-form (`'none'`/`'int'`/`'double'`/`'str'`) spelling of a returned list/tuple literal's slots, which `_infer_return_maybe_kinds` registers as the function's `_return_value_slot_kinds` row (`module_gen.py:23026`) for a statically indexed read at the call site |
| `module_gen.py:1218`, in `_returns_kinds_valued` (def at `:1151`) | whether a returned literal counts as HETEROGENEOUS, i.e. whether the call result is marked `gen._return_maybe_kinds` and read per slot through the runtime kinds row instead of one static accessor |
| `module_gen.py:9593`, in the generator-API return scan | whether a `return rv` arm holds a literal `None` |

## Goal

Route all three through `is_none_literal_expr`, the one predicate, so the returned-literal kind paths
agree with the other four consumers.

The defect is the compiled-path name read: on the self-hosted compiled path `<node>.name` is an
`int64_t` handle that only reads as its text through the backend's static `str` view
(`fire_compiler._as_str`, whose `-> str` annotation is the point — the same mechanism
`test_gir_selfhost_worklist_part4_part3_part3.py` models for `_bool_valued`). The raw read compares the
handle with the text `'None'` and answers False, so a `None` slot is spelled `'int'` (or typed by
`_quick_type`, `int64_t`) instead of `'none'`, and a `return [None, 2]` is not even recognized as
mixed-kind: the caller then binds one static accessor and reads slot 0 as the integer `0`, where the
reference — whose `<node>.name` IS a str, so it answers True — reads the `None` box.

Measured 2026-12-13 on master `416ccecbb`, with a normalizing stand-in installed for `_as_str` in both
`module_gen` and `exprtypes` and an erased-name `IdentExpr`:

    _list_literal_slot_kinds(gen, [<erased 'None'>, 2])   -> ['int', 'int']      (want ['none', 'int'])
    _returns_kinds_valued(gen, same literal)              -> False               (want True)
    is_none_literal_expr(<erased 'None'>)                 -> True                (the predicate is enough)

Every reference-path (plain `'None'`) answer is unchanged by the fix: `['none', 'int']` / True.

## Acceptance

- With the compiled-path `str` view installed, the two model calls above answer `['none', 'int']` and
  `True`; on the real identity views the reference answers are unchanged.
- The three sites read the literal through `is_none_literal_expr`; `module_gen.py` has no
  `is_none_type(<expr>.name)` / `is_none_type(getattr(<expr>, 'name', ...))` left (the shared
  predicate's own body is the only place the bare-name arm is spelled).
- No second predicate or second kinds path: `is_none_literal_expr` already accepts both arms
  (`NoneLiteral` and `IdentExpr('None')` via `_as_str`), and the returned-literal kinds logic stays
  where it is.
- The new test is declared in `test_suite.py`'s `UNREGISTERED` with a one-line reason (the estate
  contract: every `test_*.py` is registered, declared, or covered by a declared family). NOT a bucket
  registration — this session's rule is to register only when the task says so.

## Done when

New test `test_gir_selfhost_worklist_part4_part3_part3_part1.py`, next to
`test_gir_selfhost_worklist_part4_part3_part1.py`. It does three things:

1. installs a normalizing stand-in for `_as_str` in `module_gen` and in `exprtypes` (the
   `_compiled_path_views` pattern in `test_gir_selfhost_worklist_part4_part3_part3.py`), hands the real
   `_list_literal_slot_kinds` / `_returns_kinds_valued` an erased-name `IdentExpr`, and asserts
   `['none', 'int']` / True — this half FAILS on the unfixed tree, as measured above;
2. runs the reference controls on the real identity views (plain `'None'` -> `['none', 'int']` / True,
   `IdentExpr('x')` -> `['int', 'int']` / False);
3. AST-walks `mojo/backend_gimple/module_gen.py` and fails naming the line for any surviving raw
   node-name `is_none_type` read.

Run:

    python3 test_gir_selfhost_worklist_part4_part3_part3_part1.py

No build, no `SELFHOST_OUT`, no gcc: it imports the modules and calls the two functions on hand-built
AST nodes (well under a second, fast tier).

## Notes

- Independent of parts 2 and 3: it touches only `module_gen.py` and its new test, so it can land first.
- The end-to-end compiled verdict is part 3's (`SELFHOST_OUT=<built dir> python3
  test_gir_selfhost_worklist_part4_part3.py`); a light worker cannot build the compiler (about 10-15 GB
  against the 8 GB cap), so the model test above is this part's proof and the binary run is the
  integrator's.
- Do not extend this into the other modules' raw name reads: `emit_exprs.py:197` and the
  `emit_calls`/`emit_stmts`/`calls_shared`/`coro` sites are not on the returned-literal kinds path and
  are outside this doc's scope (the parent doc's decision table keeps its fix to the `'n'`/`'b'`
  detection).
- Keep `_LITERAL_SLOT_KIND_LONG` (`emit_exprs.py:13550`) and `_STRUCT_KIND_BYTE` untouched: the long
  form `'none'` already exists, and the fix is detection, not a new table row.
