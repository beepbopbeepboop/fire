# CODEGEN: `try/except` import arms are flattened into one binding table (false `import of 'warn' is ambiguous`)

Part 1 of `bugs/hard/CODEGEN_python_stdlib_closure_compilation.md` (split 2026-12-08).

## Goal

An import written as alternation inside a `try` / `except` (or `if`/`else`)
arm binds ONE name, once per branch. The compiler currently flattens all arms
into a single per-scope binding table, so two different sibling modules that
each define a free function `warn` (one in each arm) are reported as
`import of 'warn' is ambiguous`. Arms that are mutually exclusive at run time
must not conflict at compile time. A genuine conflict (two unconditional
imports of different modules with the same name in one scope) must still be
diagnosed.

Measured shape (from the hard doc's 158-refusal log of
`fire.py build ... c_analyzer/__main__.py`):

    try:
        from _warnings import warn
    except ImportError:
        from warnings import warn

## Acceptance

- Compiling a Mojo source with the alternation above emits no
  `is ambiguous` error and binds `warn` to whichever arm the resolution picks.
- Compiling two UNCONDITIONAL `from A import f` / `from B import f` in one
  function scope still reports `import of 'f' is ambiguous`.
- The existing ambiguous-import regression keeps passing.

## Done when

Test: `test_import_try_except_arm_alternation.py` (created by this part; it
holds both the alternation case and the unconditional-conflict case, with
sibling `.mojo` fixtures written to a temp dir).

    python3 test_import_try_except_arm_alternation.py
    python3 test_ambiguous_import_diagnostic.py

Both must exit 0. The first is the one that proves this part.
