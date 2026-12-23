# SUITE: `test_gimple_arms_extracted.py` fails — `mojo/backend_gimple/emit_calls.py::_lower_named_call` still has movable lines

Found 2026-12-22 while checking the module_gen pass extraction
(the `gen_module_impl` pass extraction pinned in `test_gimple_module_passes.py`). Not caused by that change: the
failing file is `mojo/backend_gimple/emit_calls.py`, which the change does not touch.

## What I ran / saw

    python3 tools/memslot.py --gb 8 --label x -- python3 test_gimple_arms_extracted.py

    FAIL: mojo/backend_gimple/emit_calls.py: _lower_named_call still has 26 movable line(s)
    7/8 passed

## Expected

All 8 pass. The test's rule is that an arm the extraction tool can move is
moved, so `_lower_named_call` should have no movable arm left (or the test
should name the refusal it accepts).

## Exact next step

    python3 tools/extract_arm.py --list mojo/backend_gimple/emit_calls.py _lower_named_call

Move the arm it names with `tools/extract_arm.py`, pin it as the test expects,
and re-run `test_gimple_arms_extracted.py`. Do not raise the test's allowance.
