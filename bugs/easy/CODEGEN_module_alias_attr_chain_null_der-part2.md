# CODEGEN: test pin - verify the guard fix works

**Area:** test documentation for the guard fix in `mojo/backend_gimple/emit_exprs.py`

## Goal

Document a runnable test that verifies the guard fix (Part 1) works:
the reproduce case `import member_needle_mod as M; print(M.Kind.group_name(M.Kind.TYPE))`
no longer SIGSEGVs and prints CPython's output (`type`) instead of crashing.

## Acceptance

- A test exists that compiles the reproduce case through `compile_to_gimple`
  and runs the compiled binary.
- The test verifies the output matches CPython's output (`type`) and exit code is 0.
- The test is added next to the import-resolution test cases in
  `test_enum_desugar.py` or a new file.

## Done when

Run this one-line test (under `tools/memslot.py --gb 8`):

    python3 -c "
import member_needle_mod as M
print(M.Kind.group_name(M.Kind.TYPE))
"

and confirm it:
- exits with code 0 (no SIGSEGV),
- prints `type` (CPython's output for `Kind.TYPE`),
- matches the output of `python3 -c "from enum import Enum; class Kind(Enum): TYPE='typedef'; DECL='decl'; @classmethod def group_name(cls, m): return 'type' if m in cls.TYPES else m.value; print(Kind.group_name(Kind.TYPE))"`.

A new test case (e.g. `test_module_alias_attr_chain.py`) is added to the
test suite with this exact command as the test body, and the test passes
after the Part 1 code change.