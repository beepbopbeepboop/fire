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

### Exact next step (in order)

1. Narrow that gate to what its docstring says: a name is excluded only when it is a LOCAL/PARAMETER
   of the function being emitted (`gen.var_types`) or a top-level def of this module
   (`_local_top_level_func_names`) — not when this module's own from-import bound it. A one-line
   predicate; `_own_imported_func_home` must stop counting as "shadowed".
2. Measure the blast radius BEFORE landing: the same gate exists in `_lower_call`'s `_gen` arm, whose
   success path REFUSES an in-process (single-unit) compile
   (`_refuse_in_process_bracket_call`), so every stdlib module that calls an imported generic bare in
   statement position would move from "weak stub, compiles" to "refusal" under `compile_stdlib.py`.
   The check is `compile_stdlib.py`'s PASSED/FAILED plus the `skip <module>:` count of
   `build_stdlib_dylib.py`, both before and after, plus `test_gimple.py` and
   `test_gimple_runner.py`.
3. Only then register `'sort': 'std.builtin.sort'` in `_PRELUDE_GENERICS`, which is the point where
   part 5's Span work is also required: without it the instance's `Span_as_ref`/`unsafe_ptr` calls
   are the honest weak stubs, and `sort(p)` would sort nothing while printing no message.
