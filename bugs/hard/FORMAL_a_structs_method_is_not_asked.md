SPLIT: FORMAL_a_structs_method_is_not_asked-part1, FORMAL_a_structs_method_is_not_asked-part2, FORMAL_a_structs_method_is_not_asked-part3, FORMAL_a_structs_method_is_not_asked-part4, FORMAL_a_structs_method_is_not_asked-part5, FORMAL_a_structs_method_is_not_asked-part6, FORMAL_a_structs_method_is_not_asked-part7, FORMAL_a_structs_method_is_not_asked-part8, FORMAL_a_structs_method_is_not_asked-part9, FORMAL_a_structs_method_is_not_asked-part10, FORMAL_a_structs_method_is_not_asked-part11, FORMAL_a_structs_method_is_not_asked-part12, FORMAL_a_structs_method_is_not_asked-part13, FORMAL_a_structs_method_is_not_asked-part14, FORMAL_a_structs_method_is_not_asked-part15, FORMAL_a_structs_method_is_not_asked-part16, FORMAL_a_structs_method_is_not_asked-part17, FORMAL_a_structs_method_is_not_asked-part18, FORMAL_a_structs_method_is_not_asked-part19, FORMAL_a_structs_method_is_not_asked-part20
# FORMAL: a struct's method that nothing asks

In a Python source `if x:` and `x < 3` ask a method when `x` is a struct whose
class has one. `formal/operators.py` and `formal/paths.py` find that out from
what is bound to `x`. Where nothing follows the value, the word's own operation
is kept, as it was before: `if x:` asks whether the word is 0. Nothing refuses
these, because a program whose values are all true is right.

A `.py` program built without proofs is not concerned where object words can
take it: `formal/unasked.py` ends the typed build when such an operation is
left, and the program is compiled as one file (`formal/one_source.py`) in
object words (`formal/python_objects.py`). What is left is a build with proofs,
a library built by itself, and a program that build declines (a class with a
decorator, a module used as a value). There these are still answered from the word:

* A library that gives its own struct to a function it imports, whose class has
  `__bool__`. `_formal_module_functions` (`formal/build.py`) calls
  `PATHS.settle` without the imported functions that `compile_formal` passes.
* A name bound by unpacking anything but a display of the same length written
  beside it: `x, y = pair()`, `(a, b), c = ...`, `x, *rest = ...`.
* An object a library keeps: `keep(Q(1))` where `keep` stores its undeclared
  parameter in a module variable `LAST`, and `kept()` asks `if LAST`.
* A name, or a field, that holds a one-field struct in one place and a number in
  another.
* A list changed with `+=`, or through a second name for it.

## What is refused

A function of a library that uses its module's variables is told the answers to
its tests (`formal/told_tests.py`), or given the field its tests are about
(`truth_only.field_asked`), or copied with calls that read and set the variables
(`formal/module_variables.py`). The copy cannot hold a dict with a key that is
neither an integer literal nor a string literal (or literals added): with
`D = {"a": 1, (1, 2): 3}`

    def ask(x):
        return D["a"] if x else 0

is refused by name when `x`'s method is not one that `truth_only._only_reads`
can find early: it loops, divides by something other than a literal, indexes, or
prints. Before the operators were methods such a program built, and was right
when the word's own truth happened to be the method's.

It cannot add a key to a dict that a copied function may also have replaced
either (`global D; D = {...}` and then `D["new"] = 1`): the block may be the
copy's own, which has no room for it. That is refused by name too.

A dict of a module variable has room for each new key the source spells and for
256 pairs for each `D[k] = v` with a computed one; the store after that stops
the program with a message.

## Keys whose text is not compared

`formal/key_text.py` compares a key by its text where the inference knows it is
a string. It keeps the word comparison, which is right only between literals of
one image, where it does not:

* A dict handed to a library's function that declares neither parameter
  (`def has(d, k): return k in d`), or an object's dict field looked in by a
  method with an undeclared key.
* A key of a kind nothing states, and a container that holds one.
* `.pop`, `.setdefault`, `.update` and `.remove`, `.discard`, `<=` and a merge
  with `|` of two dicts are refused by name in a library, whatever the keys are.
  A program with imports is then compiled as one file.
