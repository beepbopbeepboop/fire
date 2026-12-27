# A `for` over a bignum-bound `range` prints the limb-vector POINTER, not the digits

`test_gimple_runner.py`'s case `gimple_range_bignum_for_loop_lazy` (inside
`test_gimple_range_bignum_for_loop_is_lazy`, the program at
`test_gimple_runner.py:22450`) fails on the current tree: the compiled
program prints heap-address-shaped decimals where CPython prints the bignum
digits. Found 2026-12-27 during a full `test_gimple_runner.py` verification
run of an unrelated fix (that fix's generated C for this program is
BYTE-IDENTICAL with and without it — `cmp` of both dumps — so the failure is
pre-existing, not its). The job is disabled (`disabled='bugs/gate-gimplerunner.md'`),
so this is a known-red job's case, filed here because that doc carries no
inventory.

Measured (compiled vs CPython, same source):

    CPython : 0 / 1267650600228229401496703205376 / ...377 / ...378 / 10 7 4 1 /
              0 / 0 1 2 4 5 / ...376 / ...378 / ...380 / ...378
    compiled: 0 / 4355124160 / 4355124304 / 4355124336 / 10 7 4 1 /
              0 / 0 1 2 4 5 / 507221426304 / 507221426432 / 507221426592 /
              507221426720

The int64 shapes (the `break` at 2**100's first element, `range(10, 0, -3)`,
the step-2 walk) are right; every bignum-bound iteration prints what looks
like a limb-vector heap address (`2**100` = 1267650600228229401496703205376
is the kind-'I' box's vector pointer read as a word), and the negative-step
bignum walk prints four wrong values where CPython prints two.

Repro (smallest):

    for i in range(2 ** 100, 2 ** 100 + 3):
        print(i)

## Next step

Find the lazy range-for walker's bignum arm (the loop lowering over a
`range` whose bound is outside int64 — the runtime's kind-'I' BigInt, the
heap limb vector behind it): the iteration is yielding the vector POINTER
where the decimal spelling is owed, and the negative-step bignum walk's
bound handling yields the wrong count. Reproduce with the two-line case
above, then fix the walker to answer the bignum's digits (the same spelling
`print(2 ** 100)` already gets) and re-run the named case.