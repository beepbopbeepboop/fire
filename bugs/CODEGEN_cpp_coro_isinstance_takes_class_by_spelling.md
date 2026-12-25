# CODEGEN: MOJO_CORO=cpp isinstance answers False for a class in a variable

`mojo/backend_gimple/cpp_core.py` has its own `isinstance` lowering, and it
takes the class operand by its spelling. Inside a coroutine compiled with
`MOJO_CORO=cpp`, `isinstance(x, cls)` where `cls` is a variable is therefore
False, silently, where the default GIMPLE lowering answers correctly. CPython
answers True for an instance of `cls`.

Next step: route the `cpp_core.py` `isinstance` lowering through the same
runtime word question the default lowering uses (`mojo_isinstance_word`,
with the class operand lowered as a word), or delegate the decision to the
shared `_lower_builtin_isinstance` helper so the two backends cannot disagree.
