# CODEGEN: 3-argument `type(name, bases, namespace)` with a metaclass VALUE is not lowered

Part 3 of `bugs/hard/CODEGEN_python_stdlib_closure_compilation.md` (split 2026-12-08).

## Goal

Runtime class creation via `type(name, bases, namespace)` is implemented for
the literal form and for the `type`-metaclass arm, but not when the metaclass
is a VALUE bound to a name. The stdlib forms are `collections.namedtuple`'s
`NamedTupleMeta` and `typing`'s `_TypedDictMeta`: the class is built by calling
a metaclass object held in a variable, and the compiler refuses with
`3-argument type(name, bases, namespace) creates a class at run time`. Lower
the value-metaclass call through the same runtime path the literal form uses,
so the class is created with the metaclass value's `__new__` / `__init__`
behaviour, not silently replaced by a plain `type` call.

## Acceptance

- A Mojo source that does `Meta = type` (or a function value returning a
  metaclass) then `C = Meta("C", (), {"x": 1})` compiles with no
  `creates a class at run time` refusal, and `C().x` prints `1`.
- The literal `type(name, bases, ns)` form and the existing `type`-metaclass
  arm still behave as before.

## Done when

Test: `test_codegen_metaclass_value_class_creation.py` (created by this part;
compiles and runs the source above through the interpreter and the compiled
path, comparing stdout).

    python3 test_codegen_metaclass_value_class_creation.py

Must exit 0.
