# CODEGEN: a local bound to a container/pointer value and also to a tagged generator word cannot be lowered

Part 4 of `bugs/hard/CODEGEN_python_stdlib_closure_compilation.md` (split 2026-12-08).

## Goal

The generator/async lowering tags some words with a mixed kind (an int or
pointer that may also hold a generator state word). When the same Python name
is bound to a container or pointer (`MojoBytes *`) elsewhere in the function
and to a tagged generator word in one branch, the compiler assigns it one C
type and refuses with `a name bound to a container or pointer value (MojoBytes *)
elsewhere in this function and also to a tagged generator word here cannot
also hold a value of another C type`. Give such a name a single C slot (a
tagged word, with the container held behind a pointer in that slot) so both
bindings lower, instead of refusing.

## Acceptance

- A function that binds `buf = b"abc"` in one branch and `buf = gen_word()`
  (a generator-tagged value) in another compiles with no refusal and the
  branch that runs yields the same stdout as CPython.
- Functions where the name has only one kind keep their current C output
  (no unrelated codegen change).

## Done when

Test: `test_codegen_mixed_kind_local.py` (created by this part; compiles the
two-branch source and compares against CPython's stdout).

    python3 test_codegen_mixed_kind_local.py

Must exit 0.
