# CODEGEN: a tuple literal of attribute reads in a coroutine body (contextlib exit-wrapper part5-part3)

## Goal

A tuple literal whose elements are attribute reads (`exc, exc,
exc.__traceback__`) builds inside a compiled coroutine body.
`Lib/contextlib.py`'s `AsyncExitStack.__aexit__` builds
`exc_details = type(exc), exc, exc.__traceback__` and passes it on to every
exit callback.

## Measured (2026-12-10)

Reduced shape, refused:

    async def gather(exc):
        details = exc, exc, exc.__traceback__
        return 0

Refusal:

    an element of a list-literal argument of a compiled-generator call has a
    value kind that cannot be resolved in a coroutine body

A bare attribute read (`y = x.a`) compiles, and a LIST literal of the same
reads (`[x.a, x.b]`) compiles — only the tuple, which is lowered through the
flat list-literal builder, refuses. Site: `_cpp_typed_list_elem` in
`mojo/backend_gimple/cpp_core.py`; its `_infer_simple_expr_ctype` call has no
answer for a MemberExpr whose receiver is an untyped parameter.

## Acceptance

The reduced source compiles on the cpp backend: no `cannot compile module`
refusal, a `co_await` is emitted, and `value kind that cannot be resolved` is
absent. A tuple whose elements are a mix of an attribute read, an identifier
and a `None` (`type(exc), exc, exc.__traceback__` with the `type()` part
supplied by the sibling part2) must compile too.

## Approach

Give the tuple/list element typer the same answers the rest of the coroutine
body already has, in this order: `_cpp_receiver_ctype` then
`_cpp_expr_static_ctype` (the pair `_cpp_dyn_call_expr` uses for exactly this
"no scalar kind known" case), and only then fall back to the boxed `int64_t`
word that the statement-level container-literal initializer already uses for
an unresolvable element. Do not guess a string/double kind: a word-kind
element stays boxed and a later consumer reads it with the accessor its own
declared type needs.

## Done when

Test: `test_regress_codegen_contextlib_part5_p3_tuple_attr_element.py`

    python3 test_regress_codegen_contextlib_part5_p3_tuple_attr_element.py

exits 0 and prints `PASS  tuple literal of attribute reads compiles`.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Blocks: `CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7` (the
module gate).
