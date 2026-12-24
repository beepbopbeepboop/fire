# `isinstance(x, cls)` is False when `cls` is a variable

Found 2026-12-23 (`78dba48be`; the same before `3abfcddb7`). Regular compiler. Exit 0, no message.

```python
class A:
    pass
class B(A):
    pass
def is_a(x, cls):
    return isinstance(x, cls)
print(is_a(A(), A), is_a(B(), A), is_a(3, int))    # CPython True True True, compiled False False False
K = A
print(isinstance(B(), K))                          # CPython True, compiled False
for c in [B, A]:
    print(isinstance(B(), c))                      # CPython True True, compiled False False
```

`_lower_builtin_isinstance` (`mojo/backend_gimple/emit_calls.py`) takes the second argument
by its spelling (`_isinstance_type_name`). The name of a variable is no known class, so
`_isinstance_one_type` emits `mojo_isinstance_p (w, 0)`. An argument that is no name at all is
a constant 0 with a `TODO` comment.

`issubclass` already does this right, and is the model: `_issubclass_class_name` answers ''
for a name that is a variable, `_issubclass_word` lowers it to the class word, and the
runtime's class table answers (`mojo_issubclass_rtclass`).

Next step: in `_lower_builtin_isinstance`, and in each alternative of a tuple, when
`_issubclass_class_name` is '' call one new runtime function `mojo_isinstance_word(obj, cls)`:

- `cls` a class handle or the tag of a class of the program: walk `_class_derives` from the
  class of `obj` (`mojo_type_of`, `mojo_struct_isinst`, `mojo_isinstance_rtclass`);
- `cls` a builtin type (`mojo_is_builtin_type`): compare with the kind of `obj`; `bool` is an `int`;
- `cls` a tuple: any of its elements, nested tuples too;
- anything else: CPython's `TypeError: isinstance() arg 2 must be a type, a tuple of types,
  or a union`.

The object must be passed as a tagged word (its box where the static type is a scalar), since
a bare word does not say whether it is an `int`, a `bool` or a pointer. Tests: the program
above, a tuple in a variable, a class from another module, `bool` against `int`, `None`.
The self-hosted compiler uses `isinstance(x, <variable>)` too: check with `test_selfhost.py`.
