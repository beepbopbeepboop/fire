# CODEGEN: method and constructor calls lack CPython's argument-binding TypeError (too many -> gcc error, too few -> silent zero-pad)

Found 2026-12-11 re-measuring the round-6 non-shape controls of
`GIR_selfhost_worklist-part2-part2` on that branch's tree (reference GIMPLE
backend: `test_gimple_runner.compile_mojo_to_gimple_exe`, gcc `-fgimple`, run
output vs CPython on the same text). Free functions and constructor SPLAT
calls already raise the catchable TypeError; every OTHER method/constructor
call shape diverges, and the too-few facet is silent wrong behavior, not just
a compile failure.

## Measured (2026-12-11, this branch; CPython is the oracle)

Every program wraps the call in `try: ... except TypeError: print("caught")`;
CPython prints `caught` and exits 0 in all of them.

| shape | callee | CPython | compiled | verdict |
|---|---|---|---|---|
| B1 `o.m(1, 2, 3)` | method, too many, ordinary | `caught` | gcc error: `too many arguments to function 'A_m'; expected 3, have 4` | DIVERGES (compile-time hard error) |
| B2 `o.m(*[1, 2, 3])` | method, too many, static spread | `caught` | same gcc error | DIVERGES |
| B3 `C(1, 2, 3)` | ctor, too many, ordinary | `caught` | gcc error: `too many arguments to function 'C___init__'; expected 3, have 4` | DIVERGES |
| B4 `C(*[1, 2, 3])` | ctor, too many, splat | `caught` | `caught` | ok (splat binder) |
| B5 `f(1, 2, 3)` | free fn, too many (control) | `caught` | `caught` | ok |
| B6 `o.m(1)` | method, too few | `caught` | prints `1 0`, exit 0 | WRONG SILENTLY (b zero-padded, no raise) |
| B7 `C(1)` | ctor, too few | `caught` | prints nothing, exit 0 | WRONG SILENTLY (constructs, no raise) |
| B8 `f(1)` | free fn, too few (control) | `caught` | `caught` | ok |

B6/B7 are the severe facet: the program RUNS with a padded argument and the
`except TypeError` arm never fires — silent divergence, where B1-B3 at least
fail loudly (at compile time instead of runtime). B4 and the imported-ctor
splat shapes already pinned by
`test_gir_spread_static_literal_args.py::XMOD_PROGRAMS`
(`imported_ctor_too_many`/`too_few`, `qualified_ctor_too_many`/`too_few`)
cover the splat spellings; the ordinary spellings and ALL method spellings do
not.

## Cause, by reading (line numbers on the 2026-12-11 tree)

- The project's standard is CPython binding semantics, and free functions
  meet it: `_direct_call_binding_error` / `_direct_call_binding_message`
  (`mojo/backend_gimple/emit_calls.py:15800` / `:15837`) compute CPython's own
  message (too many positional, unexpected keyword, required parameter
  supplied nowhere) and raise it with `mojo_raise_type_error` via
  `_emit_binding_type_error` (`:15969`), which longjmps into the innermost try
  frame so `except TypeError` catches it (funcs/29).
- But `_direct_call_binding_message` starts with `if fname_raw not in
  gen._func_param_names: return ''` (`emit_calls.py:15848`) — that table is
  built from THIS module's free `FunctionDef`s (`:15853` comment), so a method
  (`MemberExpr` callee) or a constructor callee is never in it and NEITHER the
  too-many check nor the required-parameter check ever runs for them.
- What runs instead: the surplus arguments reach the C call with the wrong
  count (gcc's "expected 3, have 4"), and a missing argument is supplied by
  the padding machinery as 0 (B6's `1 0`, B7's silent construction).
- Constructor SPLAT calls are owned separately by `_bind_call_with_star_splat`
  (`emit_calls.py:892`), which raises the CPython arity TypeErrors — B4 and
  the XMOD tests pass through it. It does not cover the ordinary spellings,
  and methods have no equivalent binder.

## Next step

Mirror `_direct_call_binding_message` for the two callee kinds it misses,
raising through the same `_emit_binding_type_error`:

1. Method calls: a `MemberExpr` callee whose receiver resolves to a StructDef
   method (reuse the receiver resolution the evidence collectors / Pass 1.3e
   already do — bare `self`, typed `<Struct> *` local, ctor-call receiver; the
   class-name receiver is a separate filed gap,
   the class-name evidence fix (commit "CODEGEN: a bare class name resolves as a method's owning struct for param evidence")). Compare the
   argument count against the method's parameter count INCLUDING `self`, and
   check required parameters the way the free-function path does.
2. Constructor calls (ordinary spelling): same check against `__init__`'s
   parameter count including `self`, for this module's structs and inlined
   imported structs. Do NOT double-judge the splat spelling —
   `_bind_call_with_star_splat` owns it (and the too-few splat case must keep
   raising "too few" exactly as the XMOD tests pin).
3. Place the check where B6/B7's padding cannot run first: the raise must
   fire before arguments are padded/lowered (CPython evaluates arguments
   before binding; the free-function path is called AFTER lowering for that
   reason — for methods the padding IS the lowering, so the count check has to
   precede it).
4. Mind the exemptions the free-function path already models: a `*args`
   parameter accepts surplus positionals, `**kwargs` accepts any keyword,
   defaulted parameters are not "required", and overload sets key
   last-def-wins.

## Done when

B1, B2, B3, B6 and B7 print `caught` (exit 0) under the named test, controls
B4, B5 and B8 (and the XMOD splat tests) still pass, and this doc's deletion
happens in that same commit (with `python3 tools/dangling_doc_refs.py
--ratchet`). The regression shapes belong next to
`test_gir_spread_static_literal_args.py` (a sibling `test_*` file, registered
per the estate rules).
