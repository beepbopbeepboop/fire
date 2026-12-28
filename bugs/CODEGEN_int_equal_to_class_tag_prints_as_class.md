# CODEGEN: an int equal to a struct type tag prints as that class

The runtime reads any integer word equal to a registered struct type tag as the
class itself, so `str()`/`print`/f-strings of that number answer
`<class 'Name'>`. 1936898126 is `AssertStmt`'s tag in the compiler's own build.

## Status 2026-12-27 (partial)

`5b702196b`: a parameter annotated `int`/`Int`, and `_lower_IntLiteral`, format
as numbers (`mojo_str_declared_int`). Pinned by
`tools/ratchet_cases/int_param_equal_to_class_tag.py`.

Still wrong when the number comes from a local, a struct field, a container
element or an `-> int` result, in any compiled program.

Next step: decide how a class value is represented so it cannot collide with an
integer (a boxed class object, as `None` is boxed), instead of tracking int types
ever more widely.

Done when: each of the four sources above prints the number in a ratchet case.
