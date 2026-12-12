# CODEGEN: a name bound only to `None`, copied into a container-declared name, is refused

Found while fixing the mixed-name refusal that stopped `mojo/backend_gimple/emit_calls.py` compiling
whole (the `arg_pairs` refusal in `_lower_named_call`; fixed by the destructure-binding change in
`mixed_value_locals`). This is a separate, still-refused shape that Python accepts.

## What I ran

    python3 .tmp/final_min.py   # reduced: see the program below

The program, compiled with `gimple_codegen.compile_to_gimple(src, do_imports=False)`:

    def f(x: list, y: list) -> list:
        arg = x
        p = None
        arg = p
        arg = [1] + y
        return arg

## What I saw

    RuntimeError: 'arg': a name bound to a container or pointer value (container value of C type
    'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a
    value of another C type; no representation holds both; refused

## What I expected

Compiles. `p` is `None` on every path, `arg` is rebound to a list before any read, and the output is the
same as CPython's.

## Why it is refused (measured)

- `p = None` is boxed as `mojo_box_none()` (an `int64_t` tagged word). `p`'s bindings are `{None}` only,
  so `mixed_value_locals` makes `p` box-holding.
- `arg = p` then stores that tagged word into `arg`, which is declared `MojoList *` (its first binding is
  `x`, a container). `_gen_stmt_AssignStmt`'s `_tagged_bind and _unboxable_ptr and not _box_holding`
  refusal fires.
- Variants that compile (`compile_to_gimple`, same harness):
  - `p` also bound to a container (`if flag: p = y` before `arg = p`): `p`'s bindings are
    `{None, container}`, not box-holding, and the program compiles.
  - the same copy with `arg` NOT first bound to a container (`p = None; arg = p; arg = [1] + y`):
    compiles, because `arg`'s first store is the tagged copy and the name is box-holding.
- An `if p is not None:` guard around the copy does NOT help (`p = None; if p is not None: arg = p`
  is still refused). The refusal is about `p`'s representation, not about reachability.

## Exact next step

This is a representation decision, not a one-line rule. Two readings:

1. **Box the copy's destination.** Treat `arg` as box-holding when it receives a tagged None-only word.
   The rule already exists for `{container, scalar}` names (`mixed_value_locals`); extending it to
   `{container, none-only-copy}` changes the representation of every such name, so the stdlib compile
   (`compile_stdlib.py`) is the check for it, not the quick tests.
2. **Store the None as NULL.** The direct `x = None` into a pointer-declared name already becomes `0`
   (`emit_stmts.py`, the `_is_none_literal` arm). Extend it to a copy from a name whose bindings are
   `{None}` only, which is provably None. This is narrower, but it only covers names proven None-only.

Pick (2) first: it is local to `emit_stmts.py`'s existing None arm. Quick test: add a case
(for example `none_only_copy_into_container_name`) to `CASES` in `test_codegen_mixed_kind_local.py`, a
program that prints `len(arg)` after the rebind, and compare its stdout with CPython's, as the other
cases there do.
