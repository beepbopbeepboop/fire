# FORMAL: a struct given to an imported function that uses a module variable

An imported Python function with an undeclared parameter is compiled in its
library without knowing the struct a caller gives it. `formal/paths.py` compiles
a copy of it in the caller for that struct, and imports beside it what its body
names (`Carried.bring_names`). A variable of the function's module does not
cross: the library publishes functions, and a variable has one slot, in it.

    # lib.py
    SEEN = 0
    def ask(x):
        global SEEN
        SEEN += 1
        if x:
            return SEEN
        return 0

    # p.py
    from lib import ask
    class R:
        def __init__(self, n):
            self.n = n
        def __bool__(self):
            return self.n > 3
    print(ask(R(9)))

is refused: "`ask` is compiled without knowing the type of its parameter `x`".
Before the operators were methods it printed 1, which is right for `R(9)` and
would have been wrong for `R(1)`. A constant, and a list the module only reads,
are written into the caller and work. So does the same function in the caller's
own file.

What a fix needs: the library publishing a pair of functions that read and write
the variable, for the variables such a function uses, and the copy calling them.
The library has to be asked for them before it is built, as it is for a
template's instantiations (`consumer_existential_demands` in
`formal/imports.py`), because its exports are part of what names it in the cache.

## Values nothing follows

These keep the word's own operation, as they did before, so `if x:` asks whether
the word is 0 and not the method. Nothing refuses them, because programs whose
values are all true are right:

* a module name rebound through `global`, and a name bound by unpacking
  (`x, y = Q(0), R(9)`);
* a name that holds a one-field struct in one place and a number in another;
* a list changed with `+=`, or through a second name for it.
