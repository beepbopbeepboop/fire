# PART 6 — contextlib async / coroutine codegen in `cpp_async.py` (Issue 4)

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`
(**Issue 4**).
**Scope:** one commit per concrete sub-item (Part 6 may split). **Depends
on:** nothing for link; Part 3 helps `filter_forward`/`set` only.

## Status 2026-12-05 — SCOPED, and it is NOT on the c-analyzer's path

The two things this Part was three bullets for turned out to be one measured
non-blocker and one unrelated codegen defect. The c-analyzer cannot be made
to run by working on this Part, and nothing here is a regression.

### 1. The four named constructs do not occur in the c-analyzer

Measured over the whole `Tools/c-analyzer` tree of CPython 3.14.6
(`/Users/mrs/net/Python-3.14.6/Tools/c-analyzer`):

    grep -rn "asynccontextmanager|contextvars|f_locals|f_settrace|async def|await " \
        --include='*.py' .
    → 0 matches

The only `contextlib` use in the tree is `contextlib.contextmanager`, five
times (`c_parser/source.py` ×2, `c_parser/preprocessor/__init__.py`,
`c_parser/preprocessor/common.py`, `c_common/scriptutil.py`). **No
`async def`, no `await`, no `asynccontextmanager`, no `contextvars`, no
`f_locals`/`f_settrace` anywhere.** So `f_locals`/`f_settrace` refusals,
async-generator machinery and `contextvars` are reachable only through
stdlib modules that a full CPython-stdlib closure drags in — which is the
separate feature gap, not this bug.

### 2. Sync `@contextlib.contextmanager` already works end to end

Built with the default linked pipeline and run (`fire.py build`):

    import contextlib

    @contextlib.contextmanager
    def ctx(n):
        print("enter", n)
        yield n * 2
        print("exit", n)

    def main():
        with ctx(3) as v:
            print("body", v)

    main()

    →  enter 3
       body 6
       exit 3

So the only contextlib shape the c-analyzer uses is supported today
(`mojo/middle/coro.py:3244` recognises `@contextlib.contextmanager` by name
and `emit_stmts.py` lowers the `with` protocol against the generator).
Issue 4's "contextlib async" premise does not apply to this corpus.

### 3. The async cluster is a REAL, separate defect — reproduced, not fixed

The simplest coroutine program still fails at gcc with the long-standing
`MojoGenerator` family:

    import asyncio

    async def doubled(n):
        return n * 2

    async def main():
        v = await doubled(21)
        print("v", v)

    asyncio.run(main())

    →  Compilation failed: main.py:513:3: error: unknown type name
       'MojoGenerator'; did you mean 'Generator'?
       ... assignment to 'int *' from incompatible pointer type
       'MojoGenerator *'

That is the pre-existing `expect=`-marked cluster in `tools/suite.py`
(`coroutine`/`x86`), and it is not caused by anything in the c-analyzer
work. It is a genuine codegen defect (an `async def` with no `yield`
producing a generator-typed slot) and would be worth its own bug doc;
fixing it does not move the c-analyzer closer to running.

## Conclusion

Part 6 is **closed as not-applicable to this bug**, with the measurement
above. Do not spend c-analyzer rounds here. The remaining end-to-end
blocker is that the compiled path has no Python stdlib — the c-analyzer's
first call, `argparse.ArgumentParser`, is a named `NotImplementedError`
(see the parent bug doc).
