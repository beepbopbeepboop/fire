# CODEGEN: compiled-path gaps seen while making self-built `--dump` match

Both compilers share these, so they never show as a dump difference.

## Status 2026-12-28: item 5 fixed (partial)

1. A comprehension with two `for` clauses: `value.name` on the second loop
   variable compiles to 0 and raises `AttributeError` (the shape is in
   `formal/named_results.py`).
2. Printing a comprehension over `[1.5, 'one', 'two']` passed into a function
   segfaults.
3. `hasattr(d, 'get')` on an untyped dict is False.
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
6. `except SystemExit` and `finally` do not run on `sys.exit`.

Next step: one `tools/ratchet_cases/` program per item 1-4,6, then fix them one at a time.

Done when: every case matches CPython.
