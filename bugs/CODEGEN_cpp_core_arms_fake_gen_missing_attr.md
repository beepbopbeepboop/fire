# test_gimple_cpp_core_arms.py: fake generator lacks `_cpp_struct_tagged_names`

**Found:** 2026-12-10, while running the quick tests for the `cls` arm of `cpp_core._cpx_member_expr`.

**Run:** `python3 tools/memslot.py --gb 8 --label x -- python3 test_gimple_cpp_core_arms.py`

**Saw:** exit 1 with

    File ".../mojo/backend_gimple/cpp_core.py", line 3689, in _cpx_ident_expr
        if e.name in gen._cpp_struct_tagged_names:
    AttributeError: '_IGen' object has no attribute '_cpp_struct_tagged_names'

The same failure happens with the `cls` arm fix reverted, so it is not caused by that change.

**Expected:** every fake generator in the arms test carries the attributes the real `_cpx_ident_expr` reads, so the test checks the shape of the arms rather than crashing on a missing attribute.

**Cause (probable):** `_cpx_ident_expr` gained a read of `gen._cpp_struct_tagged_names` after the arms test's `_IGen` stub was written. The test is not registered in `tools/suite.py`, so no gate caught it.

**Next step:** add `_cpp_struct_tagged_names` (an empty set/dict in the stub, or whatever the real generator sets) to the `_IGen` fake in `test_gimple_cpp_core_arms.py`, re-run it, and register the test in a bucket if it is meant to be gated.
