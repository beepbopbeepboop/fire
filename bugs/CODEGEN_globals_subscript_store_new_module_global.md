# CODEGEN: `globals()[name] = value` for a name the module never binds aborts the compiled analyzer

**Status (2026-12-09): partly fixed. The `globals()` store this doc was filed for no
longer raises; the analyzer's raise was a different bug, now fixed. The acceptance
test still fails, for a separate reason that has its own doc.**

What landed on this branch (`work/bug-codegen-globals-subscript-store-new`):

- Hypothesis 1 (dict iteration yields a non-key) is **resolved** by the earlier
  mixed-key dict work (`84958e04d`, and `4278b1105`). Measured: the real
  `Tools/cases_generator/lexer.py` built with `fire.py build` runs its
  `operators = {...}; for op in operators: globals()[op] = op` loop and prints
  `operators` and `opmap` byte-identical to CPython. The store does not raise.
- Hypothesis 2 (`globals()` enumerates a name the module never binds) is not the
  live cause either: the lexer's names all have struct fields.
- The analyzer's real raise, once the lexer ran, was `check_escaping_calls`:
  `error: lexer.Token | None = None` set through a `nonlocal error` in a nested
  `visit` closure. The captured local is a machine-word cell, and the `None` in it
  was a bare `0`, which `mojo_word_is_none` reads as "not None". So
  `if error is not None:` was True and the analyzer raised "Escaping call" on
  every instruction. **Fixed** by `boxed_capture_none_store`
  (`mojo/backend_gimple/emit_infra.py`, used from `emit_stmts.py`): a literal
  `None` stored into a heap-boxed word cell is `mojo_box_none()`. Pinned by
  `test_nonlocal_optional_none.py` (fails at HEAD, passes with the fix; also
  `int | None` and `str | None` with a nonlocal writer, which failed the same way).
  `test_nonlocal.py` 18/0 and `test_regression_closure_env_boxed_local.py` pass.
- With that fix the compiled analyzer builds, runs to the end on `bytecodes.c`,
  and its output differs from CPython's on 56 lines, all in one field. That is
  `bugs/CODEGEN_cache_entry_name_garbled_in_analyzer.md`.

## Done when

`python3 test_analyzer_build.py` exits 0 (the byte-identical comparison and the
RSS check both pass). That needs the garbled cache name fixed (its own doc). The
regression for the nonlocal Optional bug is `python3 test_nonlocal_optional_none.py`.

## What was run (original report, master `5d7bf71c1`, 2026-12-08)

    python3 test_analyzer_build.py

The build passed. The compiled binary exited 1 with
`NotImplementedError: globals()[name] = value: creating a new module global at run
time is not supported by the compiled path`, from `_lexer_toplevel`.

## Notes

- The guard that raised is `mojo/backend_gimple/emit_infra.py`'s
  `lower_module_globals_setitem` `else` arm. It is still there and is still correct:
  it fires only for a key no bound name matches, and no such key reaches it in the
  lexer any more.
- `test_module_globals_compiled.py` covers the `globals()` idiom and passes.
- A separate, real gap found in the same investigation (membership of a frozen
  dataclass in a set compares identity): `bugs/CODEGEN_frozen_struct_set_membership_by_identity.md`.
