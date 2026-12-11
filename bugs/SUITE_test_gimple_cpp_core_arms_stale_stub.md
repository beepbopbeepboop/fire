# SUITE: test_gimple_cpp_core_arms.py is red at HEAD (its stub gen lacks the struct-tagged table)

## Measured (2026-12-10)

    python3 tools/memslot.py --gb 8 --label arms -- python3 test_gimple_cpp_core_arms.py

fails before it compares anything:

    File ".../mojo/backend_gimple/cpp_core.py", line 3822, in _cpx_ident_expr
        if e.name in gen._cpp_struct_tagged_names:
    AttributeError: '_IGen' object has no attribute '_cpp_struct_tagged_names'

The test's own `_IGen` stub (test_gimple_cpp_core_arms.py, `class _IGen(_StubGen)`)
was written before `cf8d57312` made the bare-name arm read
`gen._cpp_struct_tagged_names` (a per-unit dict the three unit emitters seed:
`cpp_async._gen_cpp_async_unit`, `_gen_cpp_generator_unit`,
`_gen_cpp_async_generator_unit`, and `gimple_codegen.GimpleGen.__init__`). The
stub sets `_cpp_gen_self_struct`, `_cpp_mut_capture_names`, `_async_api`, ...
but not this one, so the arm raises instead of answering `('None', '0')`.

Nothing runs it: the file is not registered in `tools/suite.py`, so this red has
been invisible since the struct-tagged commit, and the arXiv-shaped pin it
carries (extract_arm's arms-are-extracted rule, the parent lengths, the
"reached through `gen._cpp_stmt(...)`" rule) has silently stopped being checked.

## Expected

The test's pairwise text cases pass (it is a pure-shape pin: no compiler run, no
gcc).

## Next step

In `_IGen.__init__`, seed every table `_cpx_ident_expr` (and its siblings) read
through `gen.` but do not `getattr`-guard: at minimum
`self._cpp_struct_tagged_names = {}` and `self._cpp_struct_narrow = {}`.
Prefer taking them from `GimpleGen.__init__`'s own defaults rather than a
hand-copied list, so the next table a `_cpx_*` arm adds cannot re-break the stub
— the same failure mode as this one. Then register the test in `tools/suite.py`
(a `check`-bucket member with `extra=[...]` for the files it pins) so it cannot
go red unobserved again.
