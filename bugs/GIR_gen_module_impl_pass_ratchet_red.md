# GIR: `test_gimple_module_passes.py` is red on master (pass ratchet exceeded)

Found 2026-12-10 while checking the S3 return-pass deletion in `bugs/mid/GIR_type_solver.md`.

## What was run

    python3 test_gimple_module_passes.py

## What was seen (at HEAD `87fff2682`, before any change)

    FAIL: _gmp_class_attr_reader_arms: called 2 times from gen_module_impl; a pass is called once
    FAIL: gen_module_impl is 9465 lines, over the 8679-line ratchet: extract the new pass ...
    FAIL: 5 movable pass(es) left in gen_module_impl ('193 lines can be moved'): extract the largest ...

## What was expected

The test passes: every `_gmp_*` callee of `gen_module_impl` is called exactly once, `gen_module_impl` is at or under
`PARENT_LINES` (8679), and `extract_arm.py --list-phases` has no movable statement left.

## Why it is red

The parent grew after the last ratchet bump (commit `8eba91535` set 8679 and the test's own comment says the ratchet
"may only shrink"). Two call sites of `_gmp_class_attr_reader_arms` (module_gen.py, the `parts.extend(...)` lines near
27381 and 27417) break the one-call rule; the parent carries 193 movable lines that the phase tool would extract.

## Next step

1. Decide which is intended: extract the second `_gmp_class_attr_reader_arms` call's surrounding block into a pass that is
   called once, or (if the two sites must stay) record the second site as an explicit, reasoned exception in the test.
   The test comment says a helper called twice is not a pass; the simplest correct reading is to make one function that
   both sites call, not two calls.
2. Run `python3 tools/extract_arm.py --list-phases mojo/backend_gimple/module_gen.py gen_module_impl 25` and extract the
   largest movable block with `--phase`, as the test's failure message says.
3. Re-bump `PARENT_LINES` only to the measured post-extraction span, never up to hide growth.
4. Quick test: `python3 test_gimple_module_passes.py` passes. A `tools/c_oracle.py check` run is the byte-identity proof for
   any extraction (behaviour-preserving move).
