# Stage-2 gcc: "expected expression before '('" from the unpack arity guard

Status 2026-12-02. HEAD (c03edcc39) cannot build `stage2/mojo`: gcc -fgimple on
`stage1/fire.ci` reports 95 errors, none in the code this doc is about, and the
same 95 appear with the tuple-slot fix reverted, so they are not caused by it.

## Evidence (as filed 2026-12-02)

- `fire.py --dump-full fire.py` (run from `stage1/`) exits 0 with no `# ERROR` lines.
- gcc errors: `fire_compiler.py:4260:28: error: expected expression before '(' token`
  at `is_gen, yield_ids = _detect_generator(body)`, plus `fire_compiler.py:4274:1:
  invalid argument to gimple call`. Similar at `fire_compiler.py` 5319, 5555, 5612, and
  in `mojo/middle/comptime_fn.py`, `myinterpreter.py`, `infra_infer.py`, `elaborate.py`.
- The generated `.ci` for `GenexpDesugarer.desugar` has a guard that the baseline
  `f602ea9` build did not:

      _t232 = fire_compiler__detect_generator_815e8f (body);
      _t233 = mojo_list_len (_t232);
      _t234 = (int64_t)2;
      _t235 = _t233 == _t234;
      if (_t235) goto bb_80; else goto bb_81;
      bb_81:
      mojo_raise_unpack_error ((int64_t)2, _t233, (int64_t)0);

  GCC prints `<<< error >>>` for the erroneous `_t232` and the call; the `.ci` text has no
  error marker. The guard comes from `_unpack_len_guard` (`emit_stmts.py`), called from the
  single-iterable unpack path.

## Status 2026-12-08 (planning round: what is ruled out, what is open)

Measured on master 3a1ab24b8, all at quick-test scale (no stage1 build, no gate):

1. **The guard's own C is well-formed.** `fire_compiler.py` alone, compiled with
   `gimple_codegen.compile_to_gimple` (peak 0.2 GB), emits the same `_t1 = _detect_generator_815e8f (body);`
   / `mojo_list_len` / `mojo_raise_unpack_error` shape, and `gcc-mp-15 -fgimple -fsyntax-only -Iruntime`
   reports exactly ONE error: `implicit declaration of function
   'docstring_blocks_extract_module_docstring_mojo_blocks_c2eb2a'` (a cross-module
   callee missing in a single-file build, not this guard). No `expected expression`.
2. **A minimal repro compiles clean.** A small repro (tuple-returning callee
   `return False, None` / `return True, frozenset(...)`, unpacked into two names, inside a
   class method) compiled through `gimple_codegen` and `gcc-mp-15 -fgimple -c`: no errors.
3. **Link-mode repros run correctly.** Via `test_link_mode._build_and_run` (the
   `driver.compile_program` pipeline, the one `fire.py build` uses):
   - in-module callee, class method unpacks a tuple return: rc 0, output `1 0`
     (matches CPython);
   - the callee imported from a sibling module (`fc.py` -> `desugar.py` -> `main.py`):
     rc 0, output `1 0`.
   Repro scripts: `.tmp/lm_repro.py`, `.tmp/lm_repro2.py` (scratch, not committed).

So the guard shape alone does not produce the error. What the doc's evidence DOES pin:
the failing call is spelled `fire_compiler__detect_generator_815e8f` (module-qualified,
the SB-1 scheme in `bf96f552`) in the full closure, while the standalone and link-mode
compiles above use the bare or per-module spelling. The gcc diagnostic is
`expected expression before '('`, which gcc gives when the callee token names
something that is not a function declaration in scope (a non-function identifier, a
macro, or a typedef), not when it is merely undeclared (that gives `implicit
declaration`, as in item 1). So the open question is what `fire_compiler__detect_generator_815e8f`
resolves to in the full `stage1/fire.ci`.

## Status 2026-12-08, second pass (light worker; still no closure dump)

New measurements, all at quick-test scale on master ab20f8f62:

4. **The standalone emission is internally consistent.** `compile_to_gimple` of
   `fire_compiler.py` alone (0.2 GB, `.tmp/probe_dg.py`) emits the prototype
   `MojoList * _detect_generator_815e8f (MojoList *);` (line 9127, under
   `#ifndef _MOJO_STUB__detect_generator_815e8f`), the definition (66376), and the
   three call sites (73741, 97521, plus the 6055 caller) all spelled
   `_detect_generator_815e8f` with the same `MojoList *` parameter. No second
   declaration, no macro, no mismatched suffix. The only difference from the closure
   spelling is the module qualifier (`fire_compiler__`) and the dropped leading
   underscore, which the closure adds.
5. **The qualifier is probably correct, which weakens "name absent".** The same-module
   call takes qualifier tier 1 of `_func_qualifier` (`mojo/backend_gimple/emit_funcs.py:4078`,
   `_local_top_level_func_names`), which is authoritative for a name the module defines
   itself. A tier-3 leak would give ANOTHER module's prefix, not `fire_compiler__`. So the
   prototype the closure emits should carry the same qualified spelling as the call.
   Outcome 2 below is less likely than the first pass implied.
6. **A link-mode probe ran but is contaminated; do not read it as a user-code bug.**
   `.tmp/probe_lm2.py` (`test_link_mode._build_and_run`, the `driver.compile_program` path,
   0.9 GB) builds a two-module program: `fire_compiler.py` defines `_detect_generator`
   and `class GenexpDesugarer` whose method calls it; `main.py` does
   `import fire_compiler` and calls `desugar`. Results:
   - module named `fire_compiler`: gcc clean, binary built, runtime `AttributeError: desugar`
     (`_mojo_dispatch_getattr`, exit 1);
   - same source with the module named `fcx`: prints `1` / `0`, exit 0;
   - `fire_compiler` module with `detect_generator` (no underscore): same AttributeError.
   The `fire_compiler`-named case is the only one that is wrong, and the probe scratch
   dir sits inside this worktree, so `methods_shared._is_compiler_root` (walk-up for
   `fire_compiler.py` + `gimple_codegen.py`, `mojo/middle/methods_shared.py:183`) and the
   `fire_compiler` entry of `_SELFHOST_SIBLING_MODULE_PREFIXES` (`methods_shared.py:304`)
   treat the probe module as the compiler's own sibling. So this is UNRESOLVED: it may be a
   contamination artifact of the location, or it may be the same self-host sibling gate that
   runs for the real closure (where `fire_compiler.py` IS in the tree). It is not the gcc
   error, which does not reproduce here. Next round: decide the question with the closure
   dump (below), and if the sibling gate turns out to rewrite a same-module call, file the
   runtime symptom under this doc as its own item.

**Implication for the decision below:** the three outcomes still hold, but outcome 1
(a non-function declaration or macro for the qualified name) and outcome 3 (declaration
present and correct, gcc rejects the `lhs = callee (args)` form) are now the likelier ones,
and outcome 2 is the least likely. Extra greps for the dump, to run with the same command:

    grep -n 'fire_compiler__detect_generator' fire.ci | head -20
    grep -n '_MOJO_STUB_fire_compiler__detect_generator' fire.ci | head

The first should show a prototype and a definition with the same qualified spelling and
`MojoList *`. If it shows only the call, that is outcome 2.

## Decision for the next round (owner's gate, not agents')

The one fact that settles it is in the full closure dump, which is too heavy for a
light worker (`fire.py --dump-full` peaks at several GB). Run it under the owner's gate:

    cd stage1 && python3 ../tools/memcap.py --limit-gb 16 -- ../fire.py --dump-full ../fire.py
    grep -n 'fire_compiler__detect_generator_815e8f' fire.ci | head

Then check, in that file:
- every declaration/prototype line that names `fire_compiler__detect_generator_815e8f`
  (`MojoList * fire_compiler__detect_generator_815e8f (...)`, and any `#define` or
  `#ifndef _MOJO_STUB_` stub of that name);
- whether a second definition of a same-named symbol (`detect_generator`, any module)
  declares it as a non-function (a variable, a `typedef`, a `static` global).

Expected outcomes and the next step under each:
- **A non-function declaration or macro for that name exists** -> the bug is the
  qualifier/stub emitter (`emit_funcs.py` `_func_csym` / the `_MOJO_STUB_` path) emitting
  a second, non-function symbol under the qualified name. Fix there; the guard is
  innocent. Quick test: a two-module link-mode repro whose callee's bare name collides
  with a global in another module (`test_link_mode.py` is the home).
- **No such declaration (the name is simply absent)** -> the call is emitted with a
  qualifier its definition never got. Find which emitter computes the call's qualifier
  for a SAME-module call (`_func_qualifier` tier order) and make it agree with the
  definition's. Quick test: the in-module repro above, with `_detect_generator` also
  defined in a second module, asserting the emitted callee name equals the definition's.
- **The declaration is present and correct** -> the error is gcc parsing the
  `lhs = callee (args)` form after a preceding statement; check the `#line` and the
  `_t232` declaration type (`MojoList *`) against the prototype's return type.

## Done when

The quick test chosen from the outcome above fails on master 3a1ab24b8 and passes
after the fix (added next to `test_link_mode.py` or `test_unpack_length_error.py`), and
`bootstrap-stage2-dumps` reaches exit 0 on `myinterpreter.py` (owner's gate). Then
`git rm` this doc and run `python3 tools/dangling_doc_refs.py --ratchet`
(`bugs/gate-bootstrap-stage2-dumps.md` cites it and must be rewritten in that commit).
