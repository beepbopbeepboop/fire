# CODEGEN: a nested helper/factory with a default the lift pass cannot take emits "too few arguments"

## Status (2026-12-09)

Verified on master (`b92f324c5`): the mutable-default reproducer below still
fails. `gimple_codegen.compile_to_gimple_with_cpp(SRC, do_imports=False)` emits
`static int64_t _mojogen_gen_h_f (int64_t a, MojoList * b);` and the call
`_mojogen_gen_h_f(1)`, and `g++ -std=c++20 -fsyntax-only -Iruntime` rejects the
unit with `error: no matching function for call to '_mojogen_gen_h_f'`.

The immutable-constant case (`b: int = 2`) was reported as fixed by a change to
`coro._lift_capture_free_nested_scopes` that lets the lift pass take a nested
`def` with immutable defaults. That change is NOT on master (master has no
`_defaults_survive_lifting`), so this doc does not claim it. Re-measure that
case before relying on it.

A nested `def` whose default is NOT an immutable constant — a mutable literal
(`b=[]`) or an expression reading an enclosing name (`b=x`) — is not lifted. If
the coroutine path's nested-helper emitter (`cpp_async._cpp_compile_nested_sync_helpers`
/ `_try_compile_closure_factory`) compiles it, that emitter writes the C++
signature with NO default arguments, and the coroutine-body call site writes the
call with whatever the source supplied, so an omitted default becomes a hard g++
error on the generated module.

## Reproducer (generator calling a capture-free factory, mutable default)

```python
def outer():
    def f(a: int, b: list = []):
        def calc(x: int) -> int:
            return x + a
        return calc

    def gen():
        yield f(1)(2)

    for v in gen():
        print(v)

outer()
```

The parameters must be annotated: an UNannotated parameter whose call site omits
the argument is already refused by `_infer_helper_param_ctypes` (`seen.add(None)`),
which is why the wrong C++ needs a resolvable type here.

## Same class, plain nested helper

```python
def outer():
    def h(a: int, b: list = []) -> int:
        return a + len(b)

    def gen():
        yield h(1)

    for v in gen():
        print(v)

outer()
```

⇒ `static int64_t _mojogen_gen_h_h (int64_t a, MojoList * b);` called as
`_mojogen_gen_h_h(1)`.

## Why not fixed by widening the lift

A mutable default is a fresh object per execution of the ENCLOSING `def`
statement. Lifting it would evaluate it once at module scope and share it, which
is a behaviour change. `b=x` cannot be lifted at all because it reads an
enclosing local.

## Exact next step

Pad at the nested-helper CALL SITE, where the enclosing scope is still
available, instead of widening the lift:

1. `cpp_async._cpp_compile_nested_sync_helpers` (and `_try_compile_closure_factory`
   for the factory case): register each compiled helper's parameter names and
   `param_defaults` on `gen`, e.g. `gen._cpp_nested_helper_defaults[name] = (pnames, defaults)`.
2. `cpp_core._cpp_expr`'s `_nhs` call-site branch (the `gen._cpp_nested_helper_syms`
   lookup, `cpp_core.py` near line 6884): when fewer positional args are supplied
   than the helper has parameters, append the declared defaults for the missing
   trailing slots, lowered with `gen._cpp_expr(default_node)`. Accept only
   defaults that are scope-independent immutable constants; those are exact to
   lower in the CALLER's coroutine body. A missing slot whose default is not of
   that class must raise the honest `_UnsupportedGeneratorShape` refusal (today it
   silently emits the too-few-arguments call).
3. A helper parameter with NO default and no argument must also refuse rather than
   emit a short call.

Quick test: the reproducer above belongs in
`test_regress_codegen_generator_closure_factory.py`. It must fail (g++ "no matching
function" / "too few arguments") before the fix and print `3` after. A second case
with a non-constant default must refuse with the named message.
