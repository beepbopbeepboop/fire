# FORMAL: what a refused Python program's second build does not do

`formal/python_objects.py` compiles a refused `.py` program again with values
that carry their kind, over the runtime in `formal/object_runtime.py`. What it
does not lower leaves the first refusal standing (`_Declined`), or stops the
running program by name.

No program of `tools/pydiff_corpus` needs any of these, which are not lowered
(2026-12-23):

- modules other than `sys` (`stdout`, `stderr`, `maxsize`, `exit`,
  `setrecursionlimit`), `typing`, `dataclasses`, `enum` (`Enum`,
  `IntEnum`, `auto`, `unique`), and those of `formal/python_modules.py` and
  `formal/python_files.py`: `abc`, `time`, `re`, `json`, `heapq`, `bisect`; of
  `os` the directories, all of `environ` at once and processes; files that are
  read and written, and `tell` and `seek`; `collections.ChainMap` and
  `UserDict`, `math.gamma`, `lgamma` and `sumprod`; a `namedtuple` whose fields
  are not written in the call; `random` without a seed or from one that is no
  integer;
- `async`, a class inside a function or of two bases, a metaclass, a
  subclass of a builtin type, statements in a class body, `__getattr__`,
  `__setattr__`, `__new__`, `__slots__`, `__dict__`, `super` with arguments;
- a generator expression with two `for`s, a deleted slice, an assignment to a
  slice with a step, `.format` of a string that is no literal, `input`,
  `id`, `vars`, `bytearray`, complex numbers, `%` and `splitlines` of bytes;
- names outside ASCII, and encodings other than UTF-8, ASCII and Latin-1.

## Wrong answers that remain

`formal/mixed_kinds.py` finds programs that keep values of several kinds in one
place, which the first build misreads, and they are compiled with object words
first. If this file's gaps refuse such a program, the first build still compiles
it and can print a wrong answer, because the same shape is sometimes right there
and may not be refused. The same holds for a build with proofs and for a `.mojo`
file. A program with imports of its own is made one file first
(`formal/one_source.py`). Closing a gap above closes this for the programs that
need it.

Whether two equal numbers or strings are one object is up to CPython's caches.
`formal/python_identity.py` reads from the source what it can: a copied
variable, equal constants, what an operator makes, the small integers of the
Python that builds. Two equal numbers of other origin (two parameters, two
elements) are not known: a program compiled with object words first takes them
for one object, and one that was refused stops at such an `is`.

What `formal/python_modules.py` has is written in Python, so a wrong argument is
reported in the words of a Python function, later than CPython does where the
original is a class, and the text of the object itself is another one.

## Integers past 64 bits

`formal/object_integers.py` has them, and everything an integer does with them;
the hash and the parts of a range past 64 bits, `sys.set_int_max_str_digits`,
and what `P_num` is still asked of stop by name. The first build has one word
for an integer. It stops by name at an overflow, when the program runs, and it
is the faster of the two, so which one a program gets is decided before
(`formal/wide_integers.py`):

- a constant expression past 64 bits anywhere, or a product or shift under a
  mask of 64 bits, goes to the object words first;
- so does a program that makes such a value within 60,000 steps when it is
  followed from its first statement, over numbers, strings, containers and
  functions of the module. `fact(30)` is found and `fact(10)` is not;
- the rest keep the first build and its stop. That is a value that depends on
  input, on an instance of a class, on an import that is not a file of the
  program, or that comes later than those steps.

Of 3,117 programs (the corpus and what the batches before were tested with)
this moves 20 that do leave the range, and no other.

A build with proofs has only the first way, and a literal past 64 bits still
wraps there: `FORMAL_a_literal_past_64_bits_wraps.md`.

**The rest, if it is wanted.** The image could hold both programs: the first
one, with its stop replaced by a jump to the second from the start. That is
right only while nothing has left the program, so output would be held back
until the end or until a limit, and a program that has written past it, read
input, or called the system keeps the stop. It costs the size and the build
time of two programs for each one that has unbounded arithmetic. Not begun.

## Where each would go

- **Another module.** Its Python goes into `SOURCES` of
  `formal/python_modules.py`, as `formal/python_collections.py` and
  `formal/python_numbers.py` do it, and what has to be a function of the runtime
  into `NATIVE`. A class that has to pass for a builtin holds one (`HELD`,
  `BASE`).
- **What an exception still lacks.** The texts that are not known to be
  CPython's (`P_inexact`) stop a program that asks for one; so do keyword
  arguments, `add_note` and `__cause__` (a cause is
  evaluated and checked, and not kept). A recursion too
  deep crashes as before, so a handler of `RecursionError` is refused, and the
  typed operations' own stop on an overflow cannot be caught.
- **A generator left inside a `try` or `with`.** CPython closes it when the last
  reference goes; nothing here counts references, so such a program stops at
  its end and says so (`P_finish`). A `yield` after an operand it may change is
  refused (`_Lift`), and so is a generator expression with two `for`s.
Each goes with a case in `test_formal_python_objects.py`, both architectures,
and the programs it unlocks in `tools/pydiff_formal_ok.txt`.
