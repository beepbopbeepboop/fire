# GIR_selfhost_compiled_output_diverges-part4: a value-discarding statement call frees a fresh result

## Goal

`mojo/backend_gimple/emit_stmts.py::_gen_stmt_ExprStmt` (line 6549) lowers a
bare, value-discarding call and throws the result away. On this tree the
result is leaked. Measured with `python3 tools/pdump.py` on

    def make():
        return [1, 2]

    def main():
        make()
        "ab".upper()
        print(1)

the generated C is `make ();` (no result temp at all) and
`_t2 = string_upper (_t1);` with no `free` — both results dropped. This is
the parent doc's "a call result consumed once" class — its
2026-12-08c entry measured that the live set is exactly the containers and
strings the passes build and drop (85M lists, 135M small strings).

`gimple_codegen.GimpleGen._lower_call` already records a proven-fresh result
in `gen._fresh_vals` (a module function in `_fresh_returning`, i.e.
`analyze_returns_fresh`, or a runtime function in `_FRESH_STRING_RETURNS` /
`_FRESH_CONTAINER_RETURNS`). The statement path never consults it, and for a
user function it does not even create the result temp: the tail of
`_gen_stmt_ExprStmt` calls
`gen._emit_call(ret_type, '', fname, arg_pairs, _stmt_arg_nodes)` with an
empty result var (line ~7207), so `make ();` is a void call.

## Acceptance

- A statement-position call whose result is provably fresh frees it:
  - the bare-call fast path: when `node.value.func` is an `IdentExpr` whose
    name is in `gen._fresh_returning` and is not locally bound, route through
    `gen._lower_call(node.value)` and free the returned value with
    `emit_infra.free_fresh_container(gen, val, ctype)`
    (emit_infra.py:2645), guarded by
    `emit_infra.is_fresh_container_operand(gen, node.value, val)`
    (emit_infra.py:2587). `owned_free_fn_for` does not check `_fresh_vals`
    itself, so the guard is mandatory.
  - the existing `_lower_call` routes that already produce a value temp
    (`next` at 6731, `list`/`tuple` at 6749, builtins at 6759): capture the
    returned pair and free it under the same guard.
  - the method-call fall-through (`gen.lower_expr(node.value)` at 7210): do
    the same with the pair `lower_expr` returns.
- The repro's C frees both results, and the program's output is unchanged and
  matches CPython.
- No over-freeing: a result bound to a name (`x = make()`) is not freed at
  the call; a call that lowers to a `void` temp is untouched; a `_fresh_vals`
  member that a route already claimed is freed once.
- `python3 test_pydiff_ratchet.py`, `test_runtime_diff.py` and
  `test_gimple.py` are green.
- Integrator measurement: the 10-minute footprint of
  `stage2/mojo --dump-full ../fire.py` falls.

## Done when

`python3 test_statement_call_result_free.py`

New file, built on `gimple_codegen.compile_to_gimple(src)` (no compiler
build, no link). It asserts:
- the temp holding the result of a `make()` statement and the temp holding a
  statement `"ab".upper()` each appear in a `mojo_list_free` / `free`
  statement after their call;
- `x = make()` does NOT free `x` at the call site (only the function-exit
  free), so the test cannot pass by freeing a bound value;
- `print(1)` and a bare call to a function with no fresh return (`def g():
  print(2)` called as `g()`) emit no new `free`.

The first assertion is red on the unfixed tree (verified above: no free is
emitted, and no result temp is even named).

## Notes

- The fresh-return analysis is per module (`_build_fresh_returning`); a
  cross-module callee is simply absent and stays leaking — that is the
  conservative default, not a bug. Do not widen the analysis here.
- A fresh closure result (`_fresh_closure_returning`) is freed with
  `mojo_closure_free`, not the container table; leave the closure class to
  its existing scoped-free machinery unless the guard answers for it
  (`owned_free_fn_for` also answers `''` for a closure, so the guard is the
  safe gate).
- The self-host probe is not needed here: this is the reference's own
  generated C, and the self-hosted compiler runs the same emitter.
