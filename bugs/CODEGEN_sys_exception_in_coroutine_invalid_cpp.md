# CODEGEN: `sys.exception()` in a compiled coroutine body emits invalid C++ and leaves its target untyped

## Goal

`sys.exception()` in a compiled `async def` body lowers to a real value of
`int64_t` ctype, so the ordinary statement around it compiles and links, and a
nested sync helper that reads the local it was assigned to can be captured.

This is the wall behind `AsyncExitStack.__aexit__` in CPython's
`Lib/contextlib.py`, and so the last named shape between that module and
`CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7`'s acceptance
(the whole module compiles as one module).

## Measured (2026-12-10)

Measured in a scratch tree of master `90778e011` with the part7 branch's patch
applied (two `type()`/attr-assign fixes plus the field-receiver list-method
fix; the branch's own base predates the landed sibling parts, so the module
test cannot be run there).

1. A coroutine assigning the call's result compiles, but the emitted C++ is
   not C++:

        async def f(x):
            await tick()
            frame_exc = sys.exception()
            return 0

   emits

        int64_t frame_exc;
        frame_exc = (int64_t)0.exception();

   `0.exception()` is not a valid member access; g++ rejects it
   ("request for member 'exception' in '0'"). `sys` is the module-member stub
   `0` in this body model, and the CALL arm's generic member-call fallback
   then appends `.exception()` to it. The module-level test is
   compile-only (`compile_to_gimple_with_cpp`), so this shape still "passes"
   the part7 test's `co_await` check while the built module would not compile.

2. Because the target's initializer is an unresolved call, `frame_exc` has no
   inferred ctype. A nested sync helper that captures it is then refused by
   `_cpp_compile_nested_sync_helpers`, and its call site refuses as an
   unresolved callee:

        async def f(x):
            await tick()
            frame_exc = sys.exception()
            def helper(a, b):
                if a is frame_exc:
                    return
                a.__context__ = b
            try:
                x = 1
            except BaseException as e:
                helper(e, x)
            return 0

   → `Unsupported shape(s): f: a call to unresolved callee 'helper(...)' ...`

   Replacing the initializer with an already-typed value
   (`frame_exc = x`, `x` a parameter) makes the IDENTICAL helper compile, which
   is the proof that the capture's ctype is what refuses it — not the helper
   body. Measured: the helper body alone (`while 1:`, `break`, `return`,
   `a.__context__ = b`, `c = a.__context__`) all lower when its inputs are
   typed.

3. In `Lib/contextlib.py` this is exactly `AsyncExitStack.__aexit__`:
   `frame_exc = sys.exception()`, then the nested
   `_fix_exception_context(new_exc, old_exc)` reads `frame_exc`. With 1 and 2
   both present the method refuses as `a call to unresolved callee
   '_fix_exception_context(...)'`, which is the part7 module gate's last
   `__aexit__`; `aclose` (`await self.__aexit__(None, None, None)`) then clears
   as a consequence.

## Root cause

Two separate holes meet at this shape:

- No lowering of `sys.exception()` anywhere in the compiled paths
  (`grep -rn "'exception'"` over `mojo/`, `runtime/` and `myinterpreter.py`
  finds nothing), and the coroutine body's generic member-call fallback is
  what turns the unhandled module member into the invalid
  `(int64_t)0.exception()` text instead of refusing it or lowering it.
- The value of an unresolved call gets no ctype, and a nested helper capture
  requires one (`_enclosing_scope_with_locals`); there is no "untyped word
  defaults to `int64_t`" answer for a capture, unlike a function parameter.

## Next step

1. Lower `sys.exception()` in the coroutine body (and, for parity, the ordinary
   GIMPLE path) to the currently-handled exception as an `int64_t` word:
   `None`/0 when no handler is active, the handler's own exception word inside
   an `except ... as e:` block. The cpp path already carries the caught
   exception as a word (`_cpp_try_stmt`/`_cpp_raise_stmt`'s `_MojoCppExc` and
   the handler binding), so the natural implementation is to record the current
   handler's bound word in the emitter and read it here; the GIMPLE path's
   `mojo_exc_obj`/`mojo_exc_type` globals are the analogue there. Do not mint a
   second exception representation.
2. Type its result `int64_t` (the statement's own assignment target then
   resolves), and add the `Unsupported shape(s)` refusal for any *other*
   unhandled `sys.<member>` that would otherwise emit `0.<member>(...)`.

## Done when

New test `test_regress_codegen_contextlib_sys_exception_capture.py`:

    python3 test_regress_codegen_contextlib_sys_exception_capture.py

exits 0 and prints `PASS  sys.exception() and a helper capturing it compile`,
with two cases: (a) `frame_exc = sys.exception()` alone, asserting the emitted
`.cpp` contains neither `0.exception()` nor a refusal; (b) the captured-helper
source above, asserting it compiles and prints `co_await` (a build-and-RUN
comparison against CPython is optional — the compiled path's exception-window
model is what decides the value, not just the text).

Parent: `bugs/CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7.md`.
Blocks that part's `test_regress_codegen_contextlib_part5_module_compiles.py`.

## Status (2026-12-10): filed while landing part2/part3; not fixed

Filed from the part7 round that landed the two sibling walls (`type(x)` and
the attribute-assignment target) plus the field-receiver list-method fix. The
measurements above are from that round; nothing here has been changed yet.

## Status (2026-12-11): step 1 and step 2 LANDED; doc kept until integrated

Landed on this branch (uncommitted at time of writing, see commit):

- `sys.exception()` lowers in the coroutine body to the innermost handler's word,
  `(int64_t)(intptr_t)(<caught>.msg)` (`_cpp_sys_exception_word` in `cpp_core.py`),
  the same pointer the handler binding `e` holds; outside any handler it is
  `(int64_t)0`. This is the `_cpp_reraise_stack` top, the existing handler-stack.
- Its ctype is answered in the SHARED estimator `resolve_shared._quick_type_raw`
  (`sys.exception()` -> `int64_t`), so the enclosing-scope capture typing
  (`_enclosing_scope_with_locals`) and the body declaration agree.
- Any other `sys.<member>(...)` call in a compiled async/generator body now
  refuses the generator (`_UnsupportedGeneratorShape`) instead of emitting
  `0.<member>(...)`. Integrator: this can move `skip` / `U` counts in
  `compile_stdlib.py` where a coroutine body calls `sys.<fn>()`; measure, do not
  assume.
- Test: `test_regress_codegen_contextlib_sys_exception_capture.py` (cases a, b).

Verified:
- In the integration tree (master + branch commits 94e3be295 + this patch):
  4/4 PASS, and `test_regress_codegen_contextlib_part5_module_compiles.py` now
  refuses only `aclose` (new doc `CODEGEN_contextlib_aclose_self_method_await.md`).
  `test_gimple_async_runner.py` 41/41, `test_regress_codegen_contextlib_part3_attr_assign.py` 2/2.
- In THIS branch alone case (b) is red: the branch base (13829e507) lacks master's
  nested-helper capture support (part6). Nothing else differs. Not verifiable here
  without merging master, which this lane may not do.

Not done: the build-and-RUN check of the `is`-identity against CPython was
dropped from the test (it ran through the interpreter, not the compiled path).
Delete this doc once the test is green on the integrated master.

