# CODEGEN: compiled-path gaps worked around in the compiler's own source

Found 2026-12-27 while making the self-built compiler's `--dump` match. Each was
avoided in the compiler's source or left alone; user programs can still hit them.

## Status 2026-12-28: items 1-9 fixed; item 5's INDIRECT-call remainder FIXED (this branch); one remainder open

Items 1-5 were fixed on branch `work/bug-mid-codegen-selfhost-workarounds-hid`
(commits `31c0be691` items 1/2/3/5, `f6353710c` item 4) and landed on master in
the merge of that branch. Each fix carries a regression test that fails before
and passes after (`test_re_sub_callback_match_object.py`,
`test_module_value_object.py`, `test_dict_tuple_key_word.py`,
`test_none_or_int_plain_int_return.py`, `test_mixed_word_str_arm_owned.py`), and
the `fire.py build` pipeline passed the four ratchet cases
(`re_sub_callback_match_object`, `dict_tuple_key_word`,
`plain_int_return_not_none`, `module_value_is_object` — 4 checked, 0 failing).
This branch's doc deleted the gap-list along with the item-4 fix on the
assumption all five items were the whole doc; master had since grown items
6-9 (commit `11449481e`), so the doc stays for those.

**Status 2026-12-28 (this branch): item 5's INDIRECT-call remainder is FIXED.**
The remaining open item is item 2's module-repr ` from '<source path>'`
qualifier — a design decision, not a straightforward fix (see Next step).

1. **FIXED.** The `re.sub` callback form now rides the run-time pattern handle
   (`mojo_re_compile` + `mojo_re_call` -> `_re_sub`), the entry
   `pat.sub(cb, subj)` already takes: a real `MojoReMatch` per match, invoked
   through `mojo_fnptr_call_1`. The old static-table/POSIX arms'
   `callback(env, matched)` ABI could not fit the generated functions at all —
   a bare top-level `def` generates a ONE-parameter function, so the two-argument
   call landed the env word (0) in the parameter (the item's "matched text" is
   what a CAPTURING lambda's bound method received). The dead
   `_lower_re_sub_callback` / `_cb_statics` / `_mojo_cb_` machinery is gone; the
   lifted-closure forcing types the match param as the word it now is. The
   replacement-STRING form now routes through the same run-time handle path
   (`mojo_re_compile` + `mojo_re_call` -> `_re_sub`), so backreferences
   (`\\1`, `\\g<name>`) expand and `count` is honoured.
2. **FIXED for registered modules, with a remainder.** A module name read as a
   value is now `mojo_module_object(<module name>)` — the word `sys.modules`
   holds — instead of the marker 0; `type(v)` answers `module` (a builtin-type
   handle, so `str(type(v))` is `<class 'module'>`) and the repr is
   `<module 'NAME'>`. REMAINERS, both measured:
   * **stdlib user-facing names now resolve.** `import os` registered under
     its internal name (`std_os___init__`); the marker arm maps the
     user-facing name to that spelling, so `mojo_module_object("os")` hits.
   * A module's repr lacks CPython's ` from '<source path>'` qualifier (the
     compiled runtime tracks no source paths). Cosmetic.
3. **FIXED.** The dyn-word and pointer-typed dict-key arms hand the raw word to
   the `_kw` twins, and `_kw_kind` now covers the box kinds the text spelling
   used to answer, kind for kind, so ONE dispatch decides the key domain for
   every key path. `mojo_dict_key_word` gained the container arm for the paths
   that still spell through it, and `_dict_note_key_object` only copies a
   registered-list word. The elab_intu workaround's premise ("an untyped `key`
   is stored as its repr text") is no longer true; its ratchet case still
   passes. A bytes-key domain fault was found while fixing this (a bytes word
   key stored through an untyped variable landed in the str domain as its
   repr text, so a bytes-literal read probing keykind 1 missed it); fixed by
   routing bytes words to the keykind-1 bytes domain in `_kw_kind` and the
   `_kw` twins.
4. **FIXED.** The real program was recovered from the dump-match session's
   subagent transcript and the machine's `prog-2026-12-*.ips` crash reports:
   a cross-module call (`kmb.pair(0, 1, pc="int64_t")` over a re-exported name
   whose signature stays hidden) whose `pc=None`-default parameter joins
   `mixed_value_locals`, then `+ str(pc)`. ROOT CAUSE:
   `_repr_boxed_container`'s `mojo_boxed_is_str` arm wrote the BORROWED payload
   of a registered string into its result temp while the temp is fresh-marked
   at emission time by the allocating arms, so a consumer that frees it once
   read (`mojo_str_cat`'s tail, an f-string, a reassignment) `free`d a literal's
   static storage or a live heap string's payload — the malloc abort. The fix
   copies through `mojo_str_own` so every arm owns, and the print route's
   release is unconditional (the old borrowed-arm free-skip would now leak).
   `test_mixed_word_str_arm_owned.py` reproduces both crash shapes (exit 134
   before the fix) and pins the release contract. Sibling spellings filed:
   the str()-of-forwarded-None identity fold (fixed 2026-12-28,
   `test_str_of_forwarded_none.py`; its `+` sibling, `s + '!'` on a forwarded
   None silently concatenating `""` instead of raising TypeError, fixed
   2026-12-28, `test_str_concat_forwarded_none_raises.py`).
   The literal-int stale-producer pin in `test_print_frees_fresh_temp.py`
   (proven-plain `str()`/`print(int)` now emits `mojo_str_from_int`; the
   unproven-word path still emits `mojo_str_word_fresh`) was fixed by
   pinning both producers (2026-12-28).
5. **FIXED for named callees; the INDIRECT-call remainder FIXED (this branch).**
   A call result whose callee is proven plain-int (`_callee_returns_plain_int`)
   is marked `int_word`, the existing fold answers, and the mark travels to the
   local through the assignment. The two named remainders, both pre-existing
   (same doc's family):
   * a NESTED def callee gets neither return fact (the return-site recorder
     keys the LIFTED name, the call site consults the local name, and
     `_root_function_def` scans top-level only) — see
     FIXED 2026-12-28 (test_codegen_nested_def_callee_return_facts.py).
   * an INDIRECT call (function VALUE, `show(fn, arg)`) had no callee name to
     consult at all, so its result kept the unknown-kind answer
     (`_word_mark_dyn`) and `v is None` fell to the word compare — an integer
     0 read as None (CPython `show(pick, 0)` prints 8, compiled printed 9).
     FIXED (this branch): `infra_infer.monomorphic_func_value_bindings`
     recovers the callee name from the AST before any body is emitted, for
     both shapes that have one — a PARAMETER every visible call site binds to
     the same known function (positionally, by keyword, or from the declared
     bare-name default), and a LOCAL the function's own body assigns that
     function everywhere. `emit_calls._bound_func_callee` reads the table at
     the fnptr-call result marking, and `_mark_bound_fnptr_result` applies
     exactly the marks the direct-call word block gives that callee (mixed →
     boxed+tagged, struct-union, proven plain-int → int_word, refs-none,
     pass-through-None → maybe_none), so the three shapes — parameter, local,
     default-bound — now match CPython. Every soundness guard that fails
     REMOVES the binding (the pre-fix unknown-kind answer, never a wrong
     mark): the bound callee must be a top-level plain def of this compile;
     the enclosing function must escape as a value nowhere and be undecorated;
     the value name must be rebound by no other binding form (the parameter
     shape allows a rebind only to the SAME function — a rebind to a different
     function voids it, the soundness pin `rebind_different_voided`); spread /
     unnameable / unexpected-keyword call sites void the position; the local
     shape also requires the bound name unbound in the function (no shadow).
     Known limits, all answering "no binding", never a wrong mark: a
     second-hop argument (a local bound to the function — the rule
     `callback_kind_param_names` states for its lambdas), a lambda argument, a
     binding consumed inside a NESTED def (a lifted closure's current name is
     the lifted one), and a CROSS-MODULE call passing a different value (the
     same exposure `callback_kind_param_names` accepts). Pinned by
     `test_codegen_indirect_call_callee_return_facts.py` (7 end-to-end cases
     against CPython + 14 analysis-level guard pins; the 5 e2e cases the fix
     addresses fail before it — `9\n9` where CPython prints `9\n8`).
6. **FIXED (this branch).** `list(x) == ['Enum']` on an untyped `x` was
   always False (CPython True). The naive untyped-param shape passed in this
   tree; the real trigger is the MERGE — `x or []`, and the ternary/`and`
   twin. ROOT CAUSE: each merge edge stores its branch through
   `_safe_coerce_emit`/`_copy`, and `carry_value_info` carries the source's
   container-element record into the merge temp — but the merge temp holds
   WHICHEVER branch was selected, not one branch's value, so the "dst holds
   the same VALUE as src" premise is false exactly there. An empty-list
   literal's `int64_t` STORAGE default (`_lower_list_literal`: "that is a
   STORAGE default, not evidence") landed on the merge temp from the `[]`
   edge (the carry fills from the LEFT branch first, so a falsy `[]` left
   won even when the selected value was the right's string list), and `==`
   reads the table as its element code: `(x or []) == ['Enum']` became
   `mojo_list_eq(a, b, MOJO_EQ_INT, MOJO_EQ_STR)`, whose per-slot arm
   answers `ea != eb` for EVERY slot — False for every list whatever it
   held. The compiler source's `list(sd.bases or []) != ['Enum']`
   (ast_rewriter.py `_plain_enum_members`) and `list(getattr(func,
   'decorators', None) or []) == ['classmethod']` (infra_infer.py) are
   exactly this shape — which is why the self-built compiler rejected every
   enum. The fix (`_merge_forget_disagreeing_elem`, emit_exprs.py, called
   from both the `or`/`and` merge and `_lower_TernaryExpr`) drops the merge
   temp's `_elem_types`/`_nested_elem_types` records when the two branches
   disagree or one has none, so consumers read the runtime's per-slot kinds
   — the answer a direct attribute read (no merge) already gave. The two
   element-by-element comparisons in the compiler source are now redundant
   but LEFT IN PLACE: reverting them is a self-host-build change this lane
   cannot verify. Pinned by `test_codegen_merge_elem_type.py` (12 cases;
   the 7 merge cases fail before the fix — `rejected` for every enum,
   False for every `==` — all 12 pass after).
7. **FIXED (this branch).** A local reused for a node and later a list got one
   C type and `isinstance` on it silently answered False. ROOT CAUSE: the
   declaration-time local-type scan (`resolve_shared._infer_local_var_types_core`)
   types a subscript `nodes[0]` from `gen._elem_types`, but `_reset_func`
   empties that table per function, so a subscript of a container-bound local
   fell to the int64_t unknown fallback. A name bound to that subscript AND a
   list literal (`x = nodes[0]` then `x = [9]`) therefore showed no
   struct/container disagreement, kept the list's C type (`MojoList * x;`), and
   stored the node into it; `isinstance(x, Node)` then lowered through the
   list-subclass arm (`mojo_listsub_isinst`) and answered False. The fix seeds
   the body's own container element types during the scan
   (`_body_container_elem_seed`, saved/restored like `var_types`), so the
   subscript resolves to the element, the conflict is seen, and the name is
   boxed like every other multi-kind pointer. A later inference pass already
   boxed it once the emission pass had populated `_elem_types`; the declaration
   now agrees. Pinned by
   `test_codegen_subscript_node_then_list_isinstance.py` (4 cases; the two
   rebind cases exit-False before the fix, all pass after).
8. **FIXED (already, by item 1).** `re.sub` with a callback and a pattern known
   only at run time used to fall to the POSIX engine (no `\b`, no lookarounds).
   The item-1 fix routes the callback form through the run-time pattern handle
   (`mojo_re_compile` + `mojo_re_call` -> `_re_sub`) for BOTH a literal and a
   run-time pattern, so the full `fire_re_engine.inc` engine is used in either
   case. Confirmed 2026-12-28: a compiled program passing a `\b`-bounded pattern,
   a lookahead pattern, a lookbehind pattern, a runtime-concatenated pattern and
   a counted runtime-pattern callback all match CPython; pinned by
   `test_re_sub_callback_runtime_pattern.py` (passes).
9. **FIXED (this branch).** `shutil.rmtree` now raises the documented
   `module 'shutil' is not compiled into this binary` marker instead of a
   link error. ROOT CAUSE: in `_lmc_name_receiver` (mgc branch) a member that
   is a plain function in the resolved source was treated as compilable
   regardless of whether its module is actually compiled into this binary;
   shutil resolved to the host Lib file (which declares `rmtree`) even though
   only the surgical shim is linked, so `rmtree` was emitted as an extern
   symbol nobody defines. The plain-function branch is now gated on the
   module being in `_compiled_modules`, so undeclared-in-compiled-module
   members fall through to the `mojo_module_not_compiled` stub. Pinned by
   `test_shutil_rmtree_not_compiled.py` (links and raises the marker; was a
   link error before).

Next step: the ONE remainder left open — item 2's module-repr ` from
'<source path>'` qualifier. It is a DESIGN DECISION, not a straightforward
fix, measured 2026-12-28: the compiled runtime's module registration
(`mojo_register_module_object(name, get, set)`, emitted at module_gen's
`_mojo_moduleattr_register_*`) carries no source path, and `MojoModuleObj`
is `{magic, name}` — adding the qualifier means a path field on the object,
a registration-signature change (runtime + `rt_sigs.py` + the emitted ctor),
and a decision on WHICH path to show: CPython's ` from '...'` is the runtime
import path of a `.py` file, but a module compiled into this binary has no
runtime import — the only path that exists is its BUILD-TIME `.mojo` source
path, which is machine/build-specific. Embedding an absolute build path would
put build-machine paths into program output and break the cross-machine
output determinism the self-host dump-match work ratchets on; a repo-relative
path is deterministic but is not what CPython spells. Pick the semantics
(before committing to the signature change) and then land it. Then optionally
reverting the two now-redundant element-by-element comparisons
(ast_rewriter.py `_plain_enum_members`, infra_infer.py `_infer_param_types`)
to the original `list(...)` spelling; that revert is a self-host-build change
and needs a stage build to verify, which this lane does not run.

Done when: every case matches CPython.
