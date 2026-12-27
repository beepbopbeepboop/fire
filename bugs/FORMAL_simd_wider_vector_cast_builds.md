# FORMAL: a wider SIMD vector's `.cast[.uint64]()` BUILDS where its refusal row says it must refuse

Found 2026-12-27 while landing TSTRING part9 (bare `.strings`/`.interpolations`/
`.values` field reads). NOT part of that task — a pre-existing failure of a
registered test row, filed per the worker rules (found, measured, not fixed).

## What was run

    python3 test_formal_value_model.py a_cast_of_a_wider_vector_is_not_one_conversion

on a CLEAN worktree of base `477f08023` (`git worktree add --detach .tmp/base-check
HEAD`) and again with the part9 changes in the tree: the SAME single failure both
times, so it is pre-existing and unrelated to the TSTRING work. The whole file
reports `PASS=171 FAIL=1` with this row the one failure.

The row (`SCALAR_CAST_REFUSALS`, `test_formal_value_model.py:2804`) is the program:

    def f(v: SIMD[DType.uint8, 4]) -> UInt64:
        return v.cast[.uint64]()
    def main():
        print(1)

and the expectation is a compile-time REFUSAL on both backends naming
`v.cast[…](…) is a METHOD called with compile-time arguments on a value` —
the `bracketed_method_refusal` text (`formal/model/cfg.py:2761`).

## What was seen

`--backend=arm64 BUILT` the program (the runner's generic built-a-refusal-case
message; the x86-64 build is not reached because arm64 fails the row first).
Measured directly with `formal.first_build arm64`: the build exits 0, and the
binary runs, prints `1`, exits 0 — `f` is never called, so the cast itself is
not even exercised; the refusal the row pins is a BUILD-TIME one and the build
no longer happens.

The two sibling rows in the same table PASS, with the same needle family:
`a_cast_of_an_expression_of_unknown_type_is_a_method_of_a_value` (receiver
`(v >> r)`, unknown type) and `a_cast_of_an_undeclared_name_is_refused`
(receiver `v`, undeclared). The difference is the receiver: a DECLARED
`SIMD[DType.uint8, 4]` parameter. Four lanes of uint8 are 32 bits total, and
`.cast[.uint64]()` to a 64-bit scalar is not one conversion — that is what the
row's name says it pins.

## What is expected

Either the build refuses with the row's needle on both backends (the row passes
as written), or — if the vector cast is now a real lowering with CPython/Mojo's
answer — the row becomes a build-and-run row pinning that answer, the way
`e792b1351` ("tests ask for the answers of four programs that build now")
re-pointed four stale refusal rows. Which of the two it is is the decision the
next round makes with the measurement in hand; what is NOT acceptable is the
current state, where a registered row is red on a clean tree.

## Exact next step

1. Reproduce: `python3 test_formal_value_model.py
   a_cast_of_a_wider_vector_is_not_one_conversion` (one case, both backends
   under the memslot wrapper if running the file whole).
2. Find the path that accepts `.cast[.uint64]()` on a `SIMD[DType.uint8, 4]`
   receiver. The sibling rows' advice text names the scalar lowering
   (`cast` over ONE scalar is `UInt64(x)`) and the pass that owns it is
   `_lower_scalar_casts` (see also `bugs/focus/FORMAL_fnv1a_vector_update.md`,
   the neighbouring gap where the same pass does not reach a SIMD method
   receiver at all). Check whether a vector-cast lowering landed after this
   row was written (`git log -S cast -- formal/` around the cast dispatch in
   both emitters) and whether it dropped a width check, or whether the row
   predates a deliberate widening.
3. Land ONE of the two outcomes above, with the row green on both
   architectures, and delete this doc in the same commit if the row is fixed;
   if the row is re-pointed instead, the commit says why the build is now the
   right answer.