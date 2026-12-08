# CODEGEN: an ImportError-guarded import of a module absent from the host fails the whole compile

Part 2 of `bugs/hard/CODEGEN_python_stdlib_closure_compilation.md` (split 2026-12-08).

## Goal

Stdlib modules import optional or platform-only modules inside a guard
(`try: import java except ImportError: java = None`, `setuptools` in a
`try`). On the host those modules are absent, and the compiler currently
aborts with `error: unable to locate module 'java'` (see
`test_import_missing_module_diagnostic.py`, which pins that the missing module
fails compilation). That is correct for an UNGUARDED import, but it stops the
closure on code the host Python itself handles. Policy to implement: an import
whose failure is handled by an enclosing `except ImportError` (or
`except Exception`) arm is not a compile error; the name is left unresolved
and any use of it at run time raises the existing loud
`NotImplementedError: ... not compiled into this binary` marker, never a silent
value. An unguarded import of a missing module still fails compilation.

## Acceptance

- `try: import nosuchmod_xyz` / `except ImportError: nosuchmod_xyz = None`
  compiles, with no `unable to locate module` error.
- The same import unguarded still fails with `unable to locate module`.
- Calling a name bound only by the absent guarded import raises the loud
  marker, not a silent `None` or 0.

## Done when

Test: `test_import_guarded_absent_module.py` (created by this part; covers the
three acceptance cases with fixtures in a temp dir).

    python3 test_import_guarded_absent_module.py

Must exit 0. The existing `python3 test_import_missing_module_diagnostic.py`
must also still exit 0.
