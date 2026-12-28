# CODEGEN: compiled-path gaps worked around in the compiler's own source

Found 2026-12-27 while making the self-built compiler's `--dump` match. Each was
avoided in the compiler's source or left alone; user programs can still hit them.

## Status 2026-12-28: items 1, 2, 3, 5 fixed; item 4 open; item 2 has a named remainder

Commit `31c0be691` (branch `work/bug-codegen-selfhost-workarounds-hide-co`) plus
the four `tools/ratchet_cases/` programs added in the same commit fix four of the
five items. Each fix has a regression test that FAILS on HEAD and PASSES after
(`test_re_sub_callback_match_object.py`, `test_module_value_object.py`,
`test_dict_tuple_key_word.py`, `test_none_or_int_plain_int_return.py` — all four
were run against a clean HEAD snapshot first and failed there), and the
`fire.py build` pipeline passes all four ratchet cases
(`python3 tools/ratchet.py cases re_sub_callback_match_object dict_tuple_key_word
plain_int_return_not_none module_value_is_object` — 4 checked, 0 failing).

1. **FIXED.** The `re.sub` callback form now rides the run-time pattern handle
   (`mojo_re_compile` + `mojo_re_call` -> `_re_sub`), the entry
   `pat.sub(cb, subj)` already takes: a real `MojoReMatch` per match, invoked
   through `mojo_fnptr_call_1`. The old static-table/POSIX arms'
   `callback(env, matched)` ABI could not fit the generated functions at all —
   a bare top-level `def` generates a ONE-parameter function, so the two-argument
   call landed the env word (0) in the parameter (the doc's "matched text" is
   what a CAPTURING lambda's bound method received). The dead
   `_lower_re_sub_callback` / `_cb_statics` / `_mojo_cb_` machinery is gone; the
   lifted-closure forcing types the match param as the word it now is. The
   replacement-STRING form is untouched.
2. **FIXED for registered modules, with a remainder.** A module name read as a
   value is now `mojo_module_object(<module name>)` — the word `sys.modules`
   holds — instead of the marker 0; `type(v)` answers `module` (a builtin-type
   handle, so `str(type(v))` is `<class 'module'>`) and the repr is
   `<module 'NAME'>`. Verified with an inlined local module (identity, type,
   `is not None`). REMAINERS, both measured:
   * **stdlib user-facing names are still 0.** `import os` resolves to the
     dylib's `std/os/__init__.mojo`, which registers under its INTERNAL name
     (`sys.modules` holds 260 entries, `std_os___init__` among them — the
     dylib's registrations ARE visible to the binary, so this is naming, not
     state). `mojo_module_object("os")` misses. Next step: at the marker arm,
     map the user-facing import name to the registered module string (the
     codegen resolves `os` to its stdlib path; `_gmp_module_object_accessors`'
     `mod_str` is the registered spelling) and emit that lookup — or register
     the public name beside the internal one.
   * A module's repr lacks CPython's ` from '<source path>'` qualifier (the
     compiled runtime tracks no source paths — imported modules carry the
     `<bootstrap>` sentinel). Cosmetic; a print-vs-CPython case would diverge.
3. **FIXED.** The dyn-word and pointer-typed dict-key arms hand the raw word to
   the `_kw` twins, and `_kw_kind` now covers the box kinds the text spelling
   used to answer kind-for-kind (None box -> the sentinel's STR arm — the
   sentinel is recognized by ADDRESS, so it cannot travel the free-after-use
   CONT arm; str box -> its payload; boxed container -> unwrapped content key,
   with `*kwp` carrying the inner word so the keyobj note copies the TUPLE;
   every other box / bytes / re_match / range -> its fresh text spelling).
   `mojo_dict_key_word` itself gained the container arm for the paths that
   still spell through it, and `_dict_note_key_object` only copies a
   registered-list word (a box must not be read as a MojoList). The elab_intu
   workaround's premise ("an untyped `key` is stored as its repr text") is no
   longer true; its ratchet case still passes.
4. **OPEN — not reproduced.** ~20 shapes tried against both engines' agreement
   (literal/computed/list/dict/tuple-element/boxed strings, mixed-kind and
   annotated params, methods, forwarding, keyword calls, chained None defaults,
   stress loops, class fields, `str()` results kept and reused): every one
   matches CPython, including on HEAD. The crash
   (`POINTER_BEING_FREED_WAS_NOT_ALLOCATED`) was found inside a larger program
   (the self-host --dump work), so the trigger may be heap-context-dependent or
   in a shape not yet guessed. Next step: get the ACTUAL program that crashed
   (the self-host build scratch / the dump-match work that filed this) and
   reduce it; guessing shapes from the sentence has spent ~20 attempts without
   a hit. Do not re-guess blindly — the free-census suspects
   (`is_fresh_container_operand`, `mojo_word_cstr_value`'s no-release contract,
   `mojo_cstr_or_int_release`'s pool tests) are all covered by the shapes above
   and none frees a pooled/borrowed pointer there.
5. **FIXED for named callees, with two named remainders.** A call result whose
   callee is proven plain-int (`_callee_returns_plain_int`: every return arm a
   plain-int expression, no bare `return`, no fall-through — or a declared
   scalar-int annotation with a body that never says None) is marked
   `int_word`, the existing fold answers, and the mark travels to the local
   through the assignment. The proof supersedes the unknown-slot dyn guess.
   Covered: int-literal arms, ternary, loop-internal return, `-> Int`,
   forwarder, imported callee. REMAINERS, both measured on HEAD-identical
   behavior (pre-existing, filed separately):
   * a NESTED def callee gets neither fact (the return-site recorder keys the
     LIFTED name, the call site consults the local name, and
     `_root_function_def` scans top-level statements only) — both directions
     wrong; see `bugs/CODEGEN_nested_def_callee_return_facts_missed.md`.
   * an INDIRECT call (function VALUE, `show(fn, arg)`) has no callee name to
     consult at all — same both-directions wrongness. Same doc's family.

Next step (was): one `tools/ratchet_cases/` program per item, then fix them one
at a time. DONE for items 1, 2, 3, 5 — their ratchet cases
(`re_sub_callback_match_object.py`, `module_value_is_object.py`,
`dict_tuple_key_word.py`, `plain_int_return_not_none.py`) pass through
`fire.py build`. Item 4 has no case yet: without a fix its case would be a new
ratchet failure, and the shape is not known (see item 4 above).

Done when: all five cases match CPython. — four of five do; item 4's case does
not exist until its shape is found.
