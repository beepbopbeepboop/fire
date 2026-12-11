# CODEGEN: a local named `cls` is not the classmethod receiver (contextlib exit-wrapper part5-part1)

## Goal

`cls.<attr>` read where `cls` is an ordinary local holding a runtime class
value — not the untyped `cls` receiver of a `@classmethod` — lowers instead of
being routed through the classmethod class-attribute redirect. This is the
first wall behind `type(x)` (part2) in CPython's `Lib/contextlib.py`:
`AsyncExitStack.enter_async_context` does `cls = type(cm)` then
`_enter = cls.__aenter__` / `_exit = cls.__aexit__`.

## Measured (2026-12-10)

Reduced shape (inside a class method; the enclosing class itself defines the
`__aenter__`/`__aexit__` the local reads — that is what makes the redirect
reach its refusal arm):

    class Stack:
        async def __aenter__(self): ...
        async def __aexit__(self, *exc_info): ...
        async def enter_one(self, cm):
            cls = cm
            _enter = cls.__aenter__
            _exit = cls.__aexit__
            return 0

Refusal:

    enter_one: cls.__aenter__: only a class-level attribute assigned in the
    enclosing class's own body is supported for `cls.<attr>` reads in a
    compiled generator/coroutine body (no class-level attribute/method access
    exists for any other shape)

The same source with the local renamed `k` compiles — the whole trigger is
the NAME `cls` being taken for the classmethod receiver, even though it is
assigned in the body. Site: `mojo/backend_gimple/cpp_core.py`, the
`cls.<attr>` branch of `_cpx_member_expr` (the
`if struct_name and ... e.obj.name == 'cls'` arm).

## Acceptance

The reduced source compiles on the cpp backend: no `cannot compile module`
refusal, a `co_await` is emitted, and the refusal text `class-level attribute`
is absent. At run time the read must come from the value's own class, not from
the enclosing struct's tag: `type(cm)` yields a class word, so the read is a
dynamic class-table lookup (`mojo_class_getattr(mojo_classobj_tag(<value>),
"<attr>")`), and the compiled class table must carry the special methods the
async protocol reads (`__aenter__`/`__aexit__` are currently dropped by the
dunder filter in `mojo/backend_gimple/module_gen.py`'s class-table emission).

## Approach

Two halves, both small:

1. Gate the classmethod redirect on the function really being a compiled
   classmethod (the same `_classmethod_names`/`_cpp_gen_self_struct` signal the
   neighbouring `cls.method(...)` call arm uses), not merely on a formal named
   `cls`. A `cls` that the body assigns is an ordinary local word.
2. Lower the read on that word through the runtime class table by the word's
   own tag (`mojo_classobj_tag`), and let the class-table emitter publish the
   async-protocol dunders. Do not emit raw `cls.__aenter__` C++ text on an
   `int64_t` — that is invalid C++ and would fail `g++` even though the
   compile-only stage accepts it.

## Done when

Test: `test_regress_codegen_contextlib_part5_p1_cls_local_attr.py`

    python3 test_regress_codegen_contextlib_part5_p1_cls_local_attr.py

exits 0 and prints PASS for the check `local named \`cls\` attribute read
compiles`.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Blocks: `CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7` (the
module gate).
