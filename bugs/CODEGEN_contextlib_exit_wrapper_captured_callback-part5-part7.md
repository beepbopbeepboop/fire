# CODEGEN: finish gate — Lib/contextlib.py compiles as one module (contextlib exit-wrapper part5-part7)

## Goal

The whole of CPython's `Lib/contextlib.py` compiles through the cpp coroutine
backend with no `cannot compile module` refusal, so the module is not dropped
to the interpreter fallback. This is the original part5 acceptance, and it is
the last part: the shape parts it depends on are part5's `cls`-local read (part1, landed:
a body-local `cls` is a class word, not the classmethod receiver), `-part2` ..
`-part6`, plus the sibling parts `-part2` (builtin `type(x)`) and `-part3` (attribute
assignment target), with part4 (`async def __aenter__` returning a self field)
already landed.

## Measured (2026-12-10)

`compile_to_gimple_with_cpp(src, do_imports=False)` on
`/Users/mrs/net/Python-3.14.6/Lib/contextlib.py` takes about 0.3 s and refuses
with the shape list `__aexit__`, `__aexit__`, `aclose`,
`enter_async_context`. With the sibling parts' walls neutralised in a scratch
copy, the refusal chain is, in order (each one measured):

1. `enter_async_context`: `cls.__aenter__` class-level-attribute redirect
   (part1);
2. `enter_async_context`: `await _enter(cm)` callable-valued local (part2);
3. both `__aexit__`: `every return must carry a value of one consistent
   supported type` for a return naming the handler binding (part4);
4. `AsyncExitStack.__aexit__`: tuple-of-attributes `exc_details = ...`
   (part3);
5. `AsyncExitStack.__aexit__`: `cb(*exc_details)` / `await cb(*exc_details)`
   callable-valued local splat (part2);
6. `_AsyncGeneratorContextManager.__aexit__`: `await self.gen.athrow(value)`
   field-receiver await (part5);
7. `AsyncExitStack.__aexit__`: `_fix_exception_context(...)` nested helper
   (part6);
8. `aclose`: `await self.__aexit__(None, None, None)` — measured to compile
   once the two `__aexit__` bodies do, so it clears as a consequence.

The parent's original concern is not in the list: `_exit_wrapper` and `inner`
are not refused by this module compile.

## Acceptance

Module-level compile of `Lib/contextlib.py` returns cpp output containing
`co_await` with no `cannot compile module` refusal.

## Approach

No new codegen by design: run the module compile and fix whatever it names
that the shape parts did not cover. A named shape that is not a small edit is
filed as its own `-part5-partN` doc (with a reduced-shape test) rather than
being absorbed here, so this part stays an easy finish. The full
`fire.py build` of the module (about 3 minutes, and it pulls in the stdlib
closure) is an integrator run, not this part's done-when.

## Done when

Test: `test_regress_codegen_contextlib_part5_module_compiles.py`

    python3 test_regress_codegen_contextlib_part5_module_compiles.py

exits 0 and prints `PASS  Lib/contextlib.py compiles as one module`. The test
reads the source from `$CONTEXTLIB_SRC`, defaulting to
`/Users/mrs/net/Python-3.14.6/Lib/contextlib.py`; a missing file fails the
test rather than skipping it.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Depends on: `-part5-part1` .. `-part5-part6`, and the sibling `-part2`
(`type(x)` builtin) and `-part3` (attribute assignment target).
