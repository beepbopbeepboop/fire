# FORMAL: None and a one-field struct holding 0 are the same word

A struct with one field is its field's word on the formal path, and `None` is
the word 0. In Python code a name that can hold either cannot tell them apart:

    class S:
        def __init__(self, a: int):
            self.a = a

    def f(x: S) -> int:
        if x:
            return 1
        return 0

    print(f(None), f(S(0)))

prints `0 0`; CPython prints `0 1`, because an object without `__bool__` and
`__len__` is true. Programs whose field is never 0 are right.

A truth test is refused by name when the struct's own `__bool__` says that the
value 0 is true (`Rewriter._truth_of` in `formal/operators.py`,
`truth_at_zero` in `formal/model/operators.py`). When the struct has neither
method the word test is kept, because refusing it would refuse programs that
work.

A fix gives such a struct the representation `Optional[T]` has
(`optional_none_word`, a word that is no value of the field) wherever None can
reach it.
