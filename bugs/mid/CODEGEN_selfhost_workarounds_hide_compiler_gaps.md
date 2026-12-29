# CODEGEN: compiled-path gaps worked around in the compiler's own source

Found 2026-12-27 while making the self-built compiler's `--dump` match. Each was
avoided in the compiler's source or left alone; user programs can still hit them.

## Status 2026-12-28: items 1-5,7,8,9 fixed; item 6 open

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
   2026-12-28, `test_str_concat_forwarded_none_raises.py`),
   `bugs/TEST_print_frees_fresh_temp_stale_producer.md`.
5. **FIXED for named callees, with two named remainders.** A call result whose
   callee is proven plain-int (`_callee_returns_plain_int`) is marked
   `int_word`, the existing fold answers, and the mark travels to the local
   through the assignment. REMAINERS, both pre-existing (same doc's family):
   * a NESTED def callee gets neither return fact (the return-site recorder
     keys the LIFTED name, the call site consults the local name, and
     `_root_function_def` scans top-level only) — see
     FIXED 2026-12-28 (test_codegen_nested_def_callee_return_facts.py).
   * an INDIRECT call (function VALUE, `show(fn, arg)`) has no callee name to
     consult at all — same doc's family.
6. **OPEN.** `list(x) == ['Enum']` on an untyped `x` is always False (CPython
   True). Original symptom from the 2026-12-27 dump-match work; needs a
   reproducer pinned to the actual failing shape (a naive untyped-param case
   passed in this tree, so the real trigger is narrower than the headline).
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

Next step: item 6 (still open — its headline `list(x) == ['Enum']` shape needs
a reproducer pinned to the actual failing shape; the naive untyped-param cases
already match CPython), then the remainders filed above.

Done when: every case matches CPython.
