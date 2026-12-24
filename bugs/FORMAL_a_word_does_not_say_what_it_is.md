# FORMAL: a printed word that does not say what it is

A value here is one 64-bit word. `formal/printed_kinds.py` says what `print`,
`str` and an f-string field write for it from the whole unit's inference, and
`formal/text_items.py` what a character of a string is.

A Python program built without proofs goes to the build with object words where
one of these is seen (`formal/mixed_kinds.py`, `formal/one_source.py`), whose
values say what they are. In a build with proofs, a library built by itself, and
a program that build declines, these still print something else than CPython
(both architectures):

* A library's function that answers a string for one call and a number for
  another: `def pick(a, b): return a if b else 4` prints an address for
  `pick("x", 1)`. (One whose answers are all of one kind for the arguments of a
  call is told by `_Unit._handed_back`, where it returns only its parameters and
  literals.)
* A library's function that is handed a string for a parameter it does not
  declare is copied into the caller (`true_division.bring_texts_in`), and is
  right there. One that cannot be copied (`true_division._needs`: it reads a
  variable of its module that is no number, has an inner function, a `try`, a
  decorator, or is a method) still reads the word as a number:
  `WORDS = ["a"]; def use(s): return s + WORDS[0]` adds two addresses.
* `from m import *` brings no declarations in (`imports.imported_function_defs`
  reads the names an import spells), so nothing above is found for its functions.
* `a == b` of two parameters that are lists in one call and numbers in another:
  the lists are compared by address (`f([1], [1])` prints `False`). Called with
  lists alone it is right.
* A function that answers `True` or an int prints `1` for `True`; one of a
  library that answers `None` or an int prints `0` for `None`. One word holds
  both. In one file the second stops with a message. A stop in the first would
  lose the programs that print a right number.
* `v = d[k] if k in d else None` and then `if v is None`: None is the word 0, so
  a stored 0 is None too.
* A unit that names `bytes` anywhere keeps a character as an integer, because
  the inference does not tell a `bytes` from a string: `print(s[0])` prints
  `104` there.

Also wrong in the typed build, though not for that reason: 46 powers of two print
17 digits where CPython has 16 (`2.0**-44` is `5.684341886080802e-14`). The
helper both backends emit tries the nearest text of each length, and the
shortest one that reads back is its neighbour. `P_float_text` of
`formal/object_runtime.py` has the missing step.

## Refused by name

An f-string that is a value and has a conversion or a format spec
(`s = f"{x!r}"`, `f"{x:>4}"`), or a field that is a float: `print` writes those
itself, and there is no buffer to write them to. `formal/text_values.py` is
where a function that composes them would be called.

## What stops instead

Integers past 64 bits stop the program with an OverflowError text, where CPython
goes on. That is the size of the word, and not a wrong answer.
