# Generator `os.fwalk` case fails: `sys.audit(...)` unsupported in a compiled generator body

**Job:** `test_gimple_generator_runner.py`, case `generator_os_fwalk_fd_relative_walk`.
**Symptom (measured 2026-12-11 on master, and unchanged on the merge with `work/bug-mid-gate-globcompiled`):**
the case reports FAIL with

    cannot compile module: function(s) fwalk (generator function(s), contain a `yield`/`yield from`) ...
    Unsupported shape(s): fwalk: sys.audit(...) is not supported in a compiled generator/coroutine body
    (only sys.exception() is lowered).

The rest of the file is 553 PASS on master; this is the only failure.

**Expected:** the case passes. `os.fwalk` is compiled whole; its `sys.audit(...)` call is the same no-op the
ordinary-code path already lowers.

**Where:** `sys.audit` is lowered for ordinary (GIMPLE) code in `mojo/backend_gimple/emit_calls.py` (the
`sys.audit(event, *args)` block, ~line 5812: arguments evaluated, result `0`). The generator/coroutine C++ body
path in `mojo/backend_gimple/cpp_core.py` has no equivalent, so `_UnsupportedGeneratorShape` is raised for it
(the message comes from the generator lowering, not the ordinary path).

**Next step:** add the same `sys.audit` lowering to the generator-body call path in `cpp_core.py`: evaluate
the arguments through the generator's expression lowering, return a `0` value of the call's type, and reuse
the ordinary path's rule rather than a second copy (move the shared check into one helper called from both).
Quick test: `python3 tools/memslot.py --gb 8 --label x -- python3 test_gimple_generator_runner.py` with the
case above passing (run the whole file once; it takes ~7 min). Do not run the stdlib gate for this.
