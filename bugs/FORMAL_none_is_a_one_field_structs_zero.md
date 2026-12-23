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

prints what CPython does, `0 1`: `formal/paths.py` keeps a number beside a name
that can be None, and copies an imported function that is given one. Without
the number the word is asked, which says that `S(0)` is None:

* a function of a library that another library calls, or that uses a variable of
  its module, prints `0 0` here;
* so does a method's parameter, a field and a global name.

Programs whose field is never 0 are right. When the struct's own `__bool__` says
that the value 0 is true and nothing can keep a number, the truth test is
refused by name (`Rewriter._truth_of` in `formal/operators.py`, `truth_at_zero`
in `formal/model/operators.py`).

A fix gives such a struct the representation `Optional[T]` has
(`optional_none_word`, a word that is no value of the field) wherever None can
reach it.
