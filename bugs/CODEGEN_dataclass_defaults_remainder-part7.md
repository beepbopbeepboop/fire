# CODEGEN: a module-level list is folded as a compile-time constant

**Area:** comptime constant seeding of module globals. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (row 12).

## Goal

    N = [0]

    def mk():
        N[0] += 1
        return 40 + N[0]

    Y = mk()
    print(Y)
    print(N[0])

CPython prints `41` then `1`. The compiled build prints `40` for `Y` (and `1` for `N[0]`) in both
one-file and per-file builds.

The generated C for `mk` is already diagnostic: `return 40 + N[0]` emits `_t7 = 40LL; return _t7;`
and `N[0] += 1` emits `N[0] = 1` without reading the current element. The cause is
`mojo/backend_gimple/module_gen.py::_gmp_seed_constant_bindings_from_stmts`: it seeds every
module-level plain assignment that `_eval_const` folds into `_comptime_vals`. `N = [0]` folds to
the Python list `[0]`, and `comptime._eval_subscript` then answers every read of `N[0]` in every
function as the initial `0`, ignoring later subscript stores and mutating method calls.

A mutable container (list, dict, set) is never a comptime constant binding: its elements change
through subscript stores and methods that the seeding does not track. Do not seed a name whose
folded value is a list/dict/set (put it in `_seed_bad` instead). Scalar constant globals must keep
folding as before.

## Acceptance

- The program above prints `41` then `1` in the one-file whole-program build and in the per-file
  build, matching CPython.
- Immutable scalar module constants still fold (no regression in existing constant-folding or
  dataclass default tests).

## Done when

Run the one quick case (currently `FAIL ... want '41\n1\n', got '40\n1\n'`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part7 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case global_list_augassign_read

The test file is `test_codegen_dataclass_defaults_remainder.py`.
