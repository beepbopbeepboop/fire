# Gate: return-position brace-init lowers as the struct constructor

Split from `bugs/hard/gate-linked-list-reversed.md` (hard — no slot: opus).
Part 3 of 4: `return {Pointer(to=self)}` lowered as a set literal.

## Goal

`LinkedList.__reversed__`'s body is `return {Pointer(to=self)}` — Mojo's
elided-constructor brace literal for the declared struct return type. In
`mojo/backend_gimple/emit_stmts.py` (`_gen_stmt_ReturnStmt`), a
`SetExpr` in return position lowered through `gen.lower_expr` as a SET
(`mojo_set_new` + `mojo_set_add_struct`), returning a `MojoSet *` cast to
the declared type.

When the declared return type (`gen.func_ret_type`) names a materialized
struct (`struct_field_types`), and the brace has elements, lower the
brace's elements as the arguments of a `CallExpr` to that struct's
constructor (`IdentExpr(name=<struct>)`). A genuine set/dict return
(`MojoSet *`/`MojoDict *` is not in `struct_field_types`) and an unresolved
return type must keep their existing lowering.

## Acceptance

- `return {2, 3}` in a function declared to return struct `Pair` constructs
  a `Pair` with `a == 2`, `b == 3` (not a set).
- A function declared to return `MojoSet *`/a set type still lowers its
  brace literal as a set, untouched.
- No `mojo_set_new`/`mojo_set_add_struct` appears in the compiled
  `LinkedList.__reversed__` body.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label llrev-part3 -- python3 test_linked_list_reversed_brace_return.py

It passes with `PASS  brace-init in return position constructs the struct`
(exit 0); pre-fix the program built a set instead of a `Pair` and printed
the wrong result / failed to build.
