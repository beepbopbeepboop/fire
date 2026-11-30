# CODEGEN: register the prelude `sort` so the bare call runs the real `std.builtin.sort`

Part 7 of `CODEGEN_prelude_sort_is_not_resolved` (see its SPLIT line). Depends on parts 1-6: register
`sort` only once the one-argument instance compiles, or the honest stub becomes a silent miscompile.

## Goal

Add `'sort': 'std.builtin.sort'` to `GimpleGen._PRELUDE_GENERICS` (`gimple_codegen.py:4702`), the table
`mojo/backend_gimple/emit_funcs.py` (around line 5412) registers for elaboration, so the bare prelude name
elaborates the real one-argument `sort` (`std/builtin/sort.mojo:530`, `sort[T: Copyable & Comparable, ...](span: Span[T, origin])`)
instead of the weak stub. Select the overload by arity through `elaborate.extract_fn_source(..., arg_count=1)`,
which already exists; do not special-case the name `sort`.

First check the one remaining blocker from the 2026-11-20 second-round list: an explicit
`from std.builtin.sort import sort` plus `sort(span)` must elaborate the real generic at its call site.
If it does not, fix that (the import must register the generic for elaboration, as `_register_imported_generics`
does for the prelude table) in this part, since it is the same registration path.

## Acceptance

- The program in the doc's Done-when, run through `fire.py build` and executed, prints `1` and does NOT print
  `unavailable in compiled mode`:

      def main() raises:
          var p = List(length=3, fill=0)
          p[0] = 3
          p[1] = 1
          p[2] = 2
          sort(p)
          print(p[0])

- The `test_prelude_sort_without_import_is_an_honest_stub` contract becomes "the real sort runs"; that test is
  updated accordingly, not deleted.
- Landing this clears the `closure: ... carries an unavailable in compiled mode stub` finding that
  `--dump-full` reports on every artifact, so `test_dump_full_reports_closure_stubs.py::test_clean_artifact_is_quiet`
  should pass. Verify that, do not assume it.

## Not in scope (record, do not fold in)

- `Some[def(T, T) -> Bool]` comparator arguments (`std/collections/counter.mojo:948`, the two-argument `sort`).
- The variadic `List[Int](3, 1, 2)` constructor, which builds and then fails at run time with
  `IndexError: list index out of range`.

Both stay in `bugs/hard/CODEGEN_prelude_sort_is_not_resolved.md`'s Status until they get their own docs.

## Done when

Add `test_prelude_sort_runs_the_real_sort` to `test_gimple.py`: build and run the program above and assert
stdout is exactly `1` and that `unavailable in compiled mode` is absent. Then run:

    python3 -m pytest test_gimple.py -k "test_prelude_sort_runs_the_real_sort or test_prelude_sort_without_import_is_an_honest_stub" -q

Both must pass.

## Status 2026-11-30 — still blocked, and its own "first check" measured RED

Parts 1, 2, 3, 4 and 6 have landed on master (their docs are deleted). Part 5 did not: it is still
blocked on `Span` materialization (see its Status — a planning round, with the measured blockers), and
part 7 depends on it, because registering `sort` before the `Span` runtime methods exist would turn the
honest stub into a silent miscompile.

This doc's own "first check" item was measured and FAILS, so it is a second, independent blocker:

    from std.builtin.sort import sort
    def main():
        var p = List(length=3, fill=0)
        p[0] = 3; p[1] = 1; p[2] = 2
        sort(p)
        print(p[0])

built through `gimple_codegen.compile_linked` emits

    __attribute__((weak)) int64_t sort (...) {
        mojo_print ((char *)"sort: unavailable in compiled mode"); return 0;
    }  /* stub from std.builtin.sort */
      sort (p);

with **0** instantiation objects on the link line, and the program prints
`sort: unavailable in compiled mode3`. So an explicit `from std.builtin.sort import sort` does NOT
elaborate the generic at its call site — exactly the case this doc says must be fixed here if it does
not work.

**Root cause measured 2026-11-30 (and it is NOT the registration).** Instrumenting the compile shows:

* `_register_imported_generics` DOES register it — probed at the call site itself: `'sort' in
  gen._imported_generics` is `True` and `sorted(gen._imported_generics)` is `['sort']` on the
  statement that calls it. (An earlier reading of "`_imported_generics` is empty" was an artifact:
  `_run_pipeline` clears every per-instance `_`-prefixed dict on the returned gen after emission, by
  design, so the dict read off a finished compile says nothing.)
* `_lower_call` is never reached: with `emit_calls._lower_call` wrapped, the only call it saw in this
  program was the `List(...)` constructor. The statement's emission is the ExprStmt fast path
  (`emit_stmts._gen_stmt_ExprStmt`), whose gate is
  `name in gen._imported_generics and not gen._locally_binds_name(name)`, and the SECOND half is
  False: `_locally_binds_name` answers True for a name in `gen._own_imported_func_home`, which is
  exactly what `from std.builtin.sort import sort` puts in it. The guard's own docstring says it is
  for "a parameter or local shadowing the template" — an imported generic is not a shadow, so the
  fast path can never elaborate an IMPORTED generic called in statement position, for any module.
* Binding is not the wall: `elaborate.extract_fn_source(sort_src, 'sort', arg_count=1)` +
  `infer_type_args(['MojoList *'], ['List[Int]'])` returns `['Int', 'MutOrigin', 'False']`, and
  `infer_type_args(['Span *'], ['Span[Int, MutOrigin]'])` the same. So once the call reaches the
  elaborator the one-argument instance is decided.

### Narrowed gate: implemented, measured, and REVERTED — it cannot land before part 5

Step 1 was implemented (a real-shadow predicate: `gen.var_types`, `_local_top_level_func_names`,
`_global_var_types`, instead of `_locally_binds_name`) and measured on 2026-11-30. Result:

- **It does what it says.** With `from std.builtin.sort import sort`, the `sort(p)` statement now
  enters `_lower_call`, the call elaborates, the caller's C declares and calls
  `sort_4_ArgC_1_1_1_T_3_Int_6_origin_9_MutOrigin_6_stable_5_False (Span *)` with the `List → Span`
  coercion, and **9** instantiation objects land on the link line (was 0). The `Span` binder work
  (parts 1-3) is confirmed end to end.
- **…and the link then fails on exactly one symbol**, which is part 5's: `U _Span_unsafe_ptr`,
  referenced from `_quicksort[...]`'s instance object and defined nowhere. The doc's acceptance is
  therefore reachable only after part 5.
- **In the single-unit path it is a regression, so it was reverted**: `compile_stdlib.py` went
  **610 → 604 passed, 6 unexpected** (`test/builtin/test_sort`, `test/builtin/test_bfloat16`,
  `test/io/test_write`, `test/math/test_exp`, `test/os/test_trap_gpu`,
  `test/benchmark/test_benchmark`), by gcc/codegen errors in the elaborated call's single-unit text
  (`error: non-register as LHS of unary operation` on the `Span` `_data` store) and one
  `cannot compile module: self recursive call to 'abort'`. That is the in-process carry gap the
  bracketed path already answers with `_refuse_in_process_bracket_call`; a statement-position call
  has no such carry, so landing the gate alone takes working modules red.

The tree is back to HEAD for `emit_stmts.py` (compile_stdlib 610/0 again, verified in the same
session). **The gate change must land together with the single-unit carry for the elaborated call**
(call `_lower_call`'s existing refusal instead of falling through, or carry the instance), *and*
with part 5, in one round — not before.

### Exact next step (in order)

1. Part 5's step 1-2 (the `Self.<comptime TYPE alias>` fold, then per-method registration for the
   erased bases) — measured in part 5's Status; `U _Span_unsafe_ptr` above is the symbol that fix
   has to define, and it is the only thing standing between this program and a link.
2. Then re-apply the narrowed gate **with** the single-unit carry: in `_gen_stmt_ExprStmt`, when the
   name is a real non-shadow imported generic and `_lower_call` cannot carry the instance
   (`not gen._is_elaborated_instantiation and not <link mode>`), take the same refusal
   `_refuse_in_process_bracket_call` takes rather than falling through to a mis-compiled call.
   Re-measure `compile_stdlib.py` PASSED/FAILED (expect 610/0 with clean refusals, not gcc errors)
   and `build_stdlib_dylib.py`'s `skip <module>:` count.
3. Only then register `'sort': 'std.builtin.sort'` in `_PRELUDE_GENERICS` and run this doc's
   Done-when.
