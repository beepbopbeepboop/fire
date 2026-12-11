SPLIT: (part1 landed: `cls`-local read), (part2 landed: call through a callable-valued local), CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part3, CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part4, CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part5, CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part6, CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7
# CODEGEN: CPython's Lib/contextlib.py compiles as one module on the cpp coroutine backend (contextlib exit-wrapper part5)

## Goal

The whole of `Lib/contextlib.py` compiles through the cpp coroutine backend with no `cannot compile module` refusal, so the module is not dropped to the interpreter fallback.

## Measured (2026-12-10)

`compile_to_gimple_with_cpp(src, do_imports=False)` on `/Users/mrs/net/Python-3.14.6/Lib/contextlib.py` takes about 0.3 s and refuses with these functions:

    __aexit__, __aexit__, aclose, enter_async_context

`__aenter__` is no longer refused (part4 landed). The reduced shapes behind the remaining refusals are filed as this doc's parts (part1..part7); each names its own minimal, red, compile-only test. `aclose` is measured to clear once the two `__aexit__` bodies compile (its minimal shape compiles today), so it is a consequence, not a separate shape.

part2 (a call through a callable-valued local) has landed and its doc is
deleted. Its gate records the local's PROVENANCE — bound from a container slot
or a dynamic attribute read (`f = cbs.pop()`, `f = d.get(k)`, `f = arr[i]`,
`f = cls.__aenter__`) — rather than admitting any declared word local, because
`mojo_dyn_call` takes its plain-function-pointer route for a word it does not
recognise and calls its bits: `n = 1; n(x)` must stay an honest refusal
(`test_await_callable_param.py`'s `non_gate_callee_still_refused` pins it). Its
test is `test_regress_codegen_contextlib_part5_p2_callable_local_call.py`.

## Acceptance

Module-level compile of `Lib/contextlib.py` returns cpp output containing `co_await` with no `cannot compile module` refusal.

## Approach

The work is the parts: the shape parts (part1..part6) each remove one measured refusal, and part7 is the module gate. The test is a compile of one module (about 0.3 s), so it stays in the fast tier. The full `fire.py build` of the module (about 3 minutes, and it pulls in the stdlib closure) is an integrator run, not this part's done-when.

## Done when

Test: `test_regress_codegen_contextlib_part5_module_compiles.py`

    python3 test_regress_codegen_contextlib_part5_module_compiles.py

exits 0 and prints `PASS  Lib/contextlib.py compiles as one module`. The test reads the source from `$CONTEXTLIB_SRC`, defaulting to `/Users/mrs/net/Python-3.14.6/Lib/contextlib.py`; a missing file fails the test rather than skipping it.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`. Depends on parts 2, 3 and 4, and on this doc's own parts part1..part7.
