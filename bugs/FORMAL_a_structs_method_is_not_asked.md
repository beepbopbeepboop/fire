# FORMAL: a struct's method that nothing asks

In a Python source `if x:` and `x < 3` ask a method when `x` is a struct whose
class has one. `formal/operators.py` and `formal/paths.py` find that out from
what is bound to `x`. Where nothing follows the value, the word's own operation
is kept, as it was before: `if x:` asks whether the word is 0. Nothing refuses
these, because a program whose values are all true is right.

* A library that gives its own struct to a function it imports:

      # lib.py                      # two.py
      def ask(x):                   from lib import ask
          return 1 if x else 0      class T:
                                        def __init__(self, n): self.n = n
                                        def __bool__(self): return self.n > 3
                                    def tell(): return ask(T(1))

  `two.tell()` answers 1 in a program that imports `two`; CPython answers 0.
  The same source built as the program is right. `_formal_module_functions`
  (`formal/build.py`) calls `PATHS.settle` without the imported functions that
  `compile_formal` passes. Passing them is not enough: what a copy imports has
  to be on the library's link line, which is resolved before; what cannot be
  copied would be refused, in libraries that are right by luck today; and a
  library's place in the cache has to depend on the text it copied from.
* A module name rebound through `global`, and a name bound by unpacking
  (`x, y = Q(0), R(9)`).
* A name that holds a one-field struct in one place and a number in another.
* A list changed with `+=`, or through a second name for it.

## What is refused

A function of a library that uses its module's variables is told the answers to
its tests (`formal/told_tests.py`), or given the field its tests are about
(`truth_only.field_asked`), or copied with calls that read and set the variables
(`formal/module_variables.py`). The copy cannot hold a dict whose keys are not
integers: a string key is found by its address, and each image has its own
strings. So `D["a"] if x else 0` is refused by name when finding `x`'s truth
early would not be the same program (`__bool__` prints, or calls a function).
