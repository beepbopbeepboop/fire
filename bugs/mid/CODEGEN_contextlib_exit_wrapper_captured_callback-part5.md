# CODEGEN: CPython's Lib/contextlib.py compiles as one module on the cpp coroutine backend (contextlib exit-wrapper part5)

## Goal

The whole of `Lib/contextlib.py` compiles through the cpp coroutine backend with no `cannot compile module` refusal, so the module is not dropped to the interpreter fallback. This is the parent bug's remaining residue once parts 2-4 land.

## Measured (2026-12-10)

`compile_to_gimple_with_cpp(src, do_imports=False)` on `/Users/mrs/net/Python-3.14.6/Lib/contextlib.py` takes about 0.3 s and refuses with:

    function(s) __aenter__, __aenter__, __aexit__, __aexit__, aclose, enter_async_context

Per the refusal's `Unsupported shape(s):` tail:

- `__aenter__` x2: `every return must carry a value of one consistent supported type` (part4).
- `__aexit__` x2: `only a plain identifier assignment target is supported` (part3).
- `aclose`: `await <call to another compiled async function>` refused. A minimal shape with a base class compiles, so this is downstream of `AsyncExitStack.__aexit__` not compiling (part3).
- `enter_async_context`: `call to unresolved callee 'type(...)'` (part2).

The parent's original concern is no longer in the list: `_exit_wrapper` and `inner` are not refused by this module compile (measured 2026-12-10).

## Acceptance

Module-level compile of `Lib/contextlib.py` returns cpp output containing `co_await` with no `cannot compile module` refusal.

## Approach

Nothing new in codegen. Once parts 2-4 land, re-run this test and fix whatever it then names. It is the gate for the parent. The test is a compile of one module (about 0.3 s), so it stays in the fast tier. The full `fire.py build` of the module (about 3 minutes, and it pulls in the stdlib closure) is an integrator run, not this part's done-when.

## Done when

Test: `test_regress_codegen_contextlib_part5_module_compiles.py`

    python3 test_regress_codegen_contextlib_part5_module_compiles.py

exits 0 and prints `PASS  Lib/contextlib.py compiles as one module`. The test reads the source from `$CONTEXTLIB_SRC`, defaulting to `/Users/mrs/net/Python-3.14.6/Lib/contextlib.py`; a missing file fails the test rather than skipping it.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`. Depends on parts 2, 3 and 4.
