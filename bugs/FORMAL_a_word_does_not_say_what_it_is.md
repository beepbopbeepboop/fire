# FORMAL: a printed word that does not say what it is

A value here is one 64-bit word. `formal/printed_kinds.py` says what `print`,
`str` and an f-string field write for it from the whole unit's inference, and
`formal/text_items.py` what a character of a string is. These still build and
print something else than CPython (Python source, both architectures):

* A library's function that answers a string for one call and a number for
  another: `def pick(a, b): return a if b else 4` prints an address for
  `pick("x", 1)`. (One whose answers are all of one kind for the arguments of a
  call is told by `_Unit._handed_back`, where it returns only its parameters and
  literals.)
* A library's function that indexes an undeclared parameter:
  `def first(s): return s[0]` reads `s` as a list's block. What is missing is a
  copy per kind of argument, as `formal/monomorph.py` makes for `.mojo`.
* A function that answers `True` or an int prints `1` for `True`; one of a
  library that answers `None` or an int prints `0` for `None`. One word holds
  both. In one file the second stops with a message. A stop in the first would
  lose the programs that print a right number.
* `v = d[k] if k in d else None` and then `if v is None`: None is the word 0, so
  a stored 0 is None too.
* `-> str` on a function that returns `s[i]`: the declaration says an address
  and the word is a byte.
* A unit that names `bytes` anywhere keeps a character as an integer, because
  the inference does not tell a `bytes` from a string: `print(s[0])` prints
  `104` there.

## What stops instead

Integers past 64 bits stop the program with an OverflowError text, where CPython
goes on. That is the size of the word, and not a wrong answer.
