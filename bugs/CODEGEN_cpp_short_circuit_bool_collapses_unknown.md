# CODEGEN: `_cpp_short_circuit_bool` reads an UNKNOWN condition as False through `_eval_const_bool`

Found 2026-12-11 while fixing the two-variant `_flatten_resolved_conditionals` in `module_gen.py`
(GIR; that doc is deleted in the same commit). Same hazard, different site. Not verified on a run.

## What is there

`mojo/backend_gimple/cpp_core.py`, `_cpp_short_circuit_bool(gen, node) -> bool | None` (~line 196).
Its last line is `return gen._eval_const_bool(node)`, the `bool | None` spelling.
`gen._eval_const_bool` is the delegate in `gimple_codegen.py` (~6821) to
`emit_infra._eval_const_bool`, which returns `comptime_eval.eval_const_bool`'s `bool | None`.

Its only caller is `_cpp_stmt`'s `IfStmt` dead-branch elimination on the generator/coroutine `.cpp`
body path.

## Why it matters

`emit_infra._eval_const_bool_state`'s docstring says the `bool | None` spelling "collapses None into
False once compiled (see comptime.CONST_UNKNOWN)". The module-level `_flatten_resolved_conditionals`
already moved to the int tri-state for this reason. In `_cpp_short_circuit_bool` an undecidable
condition that the self-hosted compiler reads as `None`-collapsed-to-False would take the else arm
of a branch nobody could fold, the same silent wrong branch.

The python-run path cannot show it: both engines agree when the value is decided, and the C++ corpus
(`tools/cpp_corpus`) may not contain an undecidable coroutine `if` at all.

## Expected

`_cpp_short_circuit_bool`'s leaf answers from the int tri-state, mapped to the same `True/False/None`
its callers test with `is`:

    s = gen._eval_const_bool_state(node)
    return None if s < 0 else s == 1

## Next step

1. Confirm the leaf is the only `bool | None` read on the `.cpp` IfStmt path: grep `_eval_const_bool(`
   in `mojo/backend_gimple/cpp_*.py`. (Known: `cpp_core.py:233` only.)
2. Check whether `eval_const_bool` and `eval_const_bool_state` can disagree on a non-foldable shape.
   `eval_const_bool` tries the `eval_const_int` fallback with no `_const_foldable` gate;
   `eval_const_bool_state` returns UNKNOWN first. A call the hook cannot run is the case to test.
3. Make the change above; add a `test_cpp_*` case that an `if` on an undecidable coroutine-scope
   condition keeps both arms (compile it with `MOJO_CORO=cpp`, count the emitted branches).
4. Quick check: `python3 tools/c_oracle.py check` (byte-identity on the cpp corpus) and the
   coroutine test file that covers `_cpp_stmt` IfStmt. Integrator gate covers the self-host.
