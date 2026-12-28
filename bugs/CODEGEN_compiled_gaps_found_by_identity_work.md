# CODEGEN: compiled-path gaps seen while making self-built `--dump` match

Both compilers share these, so they never show as a dump difference.

## Status 2026-12-28: not fixed

1. A comprehension with two `for` clauses: `value.name` on the second loop
   variable compiles to 0 and raises `AttributeError` (the shape is in
   `formal/named_results.py`).
2. Printing a comprehension over `[1.5, 'one', 'two']` passed into a function
   segfaults.
3. `hasattr(d, 'get')` on an untyped dict is False.
4. `isinstance(word, int)` on a word of unknown kind is answered True with no
   runtime check.
5. An integer 0 in a word of unknown kind answers `is None` as True.
6. `except SystemExit` and `finally` do not run on `sys.exit`.
7. `slots = cseen[g]` where `cseen`'s recorded value type is a plain word:
   `slots[p]` is then compiled as list indexing and segfaults when `slots` is a
   dict. Shape: an unannotated `classify(cseen)` called with a dict of dicts
   built by `setdefault`. (The unknown-key half of this is fixed.)

Next step: one `tools/ratchet_cases/` program per item, then fix them one at a time.

Done when: every case matches CPython.
