# CODEGEN: compiled-path gaps seen while making self-built `--dump` match

Both compilers share these, so they never show as a dump difference.

## Status 2026-12-28: items 1, 3, 4, 5, 6, 7 fixed (partial)

1. FIXED (2026-12-28). A comprehension with two `for` clauses where the first
   is `enumerate(...)`: the second clause's loop variable and its attribute
   access now resolve (no longer compiles to 0 / raises `AttributeError`). Root
   cause: the enumerate and cursor special-case paths in
   `_lower_comprehension` (`mojo/backend_gimple/emit_exprs.py`) hardcoded
   `gen._compr_pending_inner = None` and returned, dropping
   `node.generators[1:]`. The zip and normal paths already parked the
   remainder for `_gen_compr_append`. Fix: park the remaining generators before
   the enumerate/cursor loop and clear after, same as the zip/normal paths.
   Named quick test: `tools/ratchet_cases/comprehension_two_for_enumerate.py`
   (passes, matches CPython).
2. Printing a comprehension over `[1.5, 'one', 'two']` passed into a function
   segfaults.
3. FIXED (2026-12-28). `hasattr(d, 'get')` on an untyped dict is False. Root cause: the static container-method shortcut in hasattr lowering only fired when the object's C type was already a container pointer, so a word of unknown kind (e.g. an element of a mixed list) fell through to the generic dispatch and answered False. Fix: ask the runtime whether the word is a container kind with that method (mojo_word_container_hasattr). Named quick test: test_codegen_compiled_gaps_identity.py (hasattr_on_untyped_dict_word).
4. `isinstance(word, int)` on a word of unknown kind is answered True with no
   runtime check.
5. FIXED (2026-12-28). `is None` / `== None` on an integer 0 in a word of
   unknown kind no longer answers True. Root cause: a for-loop target over a
   kind-mixed list (read via `mojo_list_get_boxed_tagged`) was marked boxed
   but not tagged, so `_lbt_boxed_none_compare` took the raw-word compare path
   and unwrapped the kind-'v' int-0 box to bits 0, which compared equal to
   None's word 0. Fix: mark the target as a tagged word when the element comes
   from the tagged read (`emit_loops.py`), so the identity test consults the
   box kind (`mojo_word_is_none`). Named quick test:
   `tools/ratchet_cases/mixed_list_int_zero_is_not_none.py` (passes, matches
   CPython).
6. FIXED (2026-12-28). `except SystemExit` and `finally` now run on `sys.exit()`.
   Root cause: `_lower_sys_exit` (`mojo/backend_gimple/emit_methods.py`) called
   the C process `exit()` directly, bypassing Python exception handling, so no
   `except SystemExit` or `finally` could run. Fix: `sys.exit()` now raises a
   `SystemExit` exception (carrying the int/None code in the exc value slot and
   the message text, or a string code as message-only) so normal try/except/finally
   unwinding applies. `mojo_raise()` (`runtime/fire_runtime.c`) treats an uncaught
   `SystemExit` as a process exit (int/None/no-arg code => exit with that code;
   string/other code => print message to stderr and exit 1), matching CPython.
   The raise lowering also stores the SystemExit int/None code in the exc value
   so uncaught `raise SystemExit(N)` exits N. Named quick test:
   `test_codegen_sys_exit_catchable.py`.
7. FIXED (2026-12-28). `slots = cseen[g]` where `cseen`'s recorded value type is a plain word:
   `slots[p]` is then compiled as list indexing and segfaults when `slots` is a
   dict. Root cause: `_ls_scalar_word` only took its runtime-dispatch (mojo_word_subscript) path for dyn words or tagged words, so a word that was not marked dyn (because its dict's value type was recorded as a plain word) fell through to the list path and reinterpreted the dict as a MojoList. Fix: take the runtime-dispatch path for any word that is not a proven plain int. Named quick test: test_codegen_compiled_gaps_identity.py (dict_slot_read_unknown_kind_key).

Next step: item 2 remains (printing a comprehension over `[1.5, 'one', 'two']` passed into a function segfaults). Reproduce with a `tools/ratchet_cases/` program, then fix.

## Done when

`test_codegen_sys_exit_catchable.py` passes and item 2 has a named quick test that passes (matching CPython).
