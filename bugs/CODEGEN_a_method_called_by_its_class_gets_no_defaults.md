# CODEGEN: `Base.method(self, x)` passes 0 for a parameter with a default

The gimple backend calls a method that is named by its class through
`mojo_getattr` and a bound call with the arguments that are written. A parameter
that is left out is not padded with its default (measured 2026-12-24):

    class B:
        def k(self, n, z=3):
            return n + z
    class C(B):
        def k(self, n, z=3):
            return B.k(self, n) + 1
    print(C().k(1))      # 2, CPython 5

It is silent for a number, and a container default is a null pointer the callee
follows. `super().k(n)` and `self.k(n)` are right: they know the function and
pad it with `_default_expr_to_pair` (`mojo/middle/calls_shared.py`).

Next step: where a call's function is `Class.method` with the class one of the
program (the `/* class B as value */` stub in `mojo/backend_gimple/emit_exprs.py`
is what it goes through now), lower it as the direct call `super()` makes, with
the first argument as `self`. A class that is a value (`cls.k(self, n)`) needs
the defaults in the table of the class, or a named refusal. The case belongs in
`test_method_none_default_boxed.py`.
