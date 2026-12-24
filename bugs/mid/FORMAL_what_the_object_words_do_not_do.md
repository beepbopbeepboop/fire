# FORMAL: what a refused Python program's second build does not do

`formal/python_objects.py` compiles a refused `.py` program again with values
that carry their kind, over the runtime in `formal/object_runtime.py`. What it
does not lower leaves the first refusal standing (`_Declined`), or stops the
running program by name. Largest first, with the programs of
`tools/pydiff_corpus` that need it (2026-12-23):

| missing | programs |
|---|---|
| integers past 64 bits (stop when they are made) | 9 |

No program of the corpus needs any of these, which are not lowered either:

- modules other than `sys` (`stdout`, `stderr`, `maxsize`, `exit`,
  `setrecursionlimit`), `typing`, `dataclasses`, `Enum` and `auto`, and those of
  `formal/python_modules.py`: `IntEnum`, `os`, `abc`, `time`, `re`,
  `json`, `heapq`, `bisect`; `collections.ChainMap` and `UserDict`,
  `math.gamma`, `lgamma` and `sumprod`; a `namedtuple` whose fields are not
  written in the call; `random` without a seed or from one that is no integer;
- `match`, `async`, a class inside a function or of two bases, a metaclass, a
  subclass of a builtin type, statements in a class body, `__getattr__`,
  `__setattr__`, `__new__`, `__slots__`, `__dict__`, `super` with arguments;
- a generator expression with two `for`s, a deleted slice, an assignment to a
  slice with a step, `.format` of a string that is no literal, `open`, `input`,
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
need it. Seen to be wrong for this reason: `IntEnum`, `os.path`, an integer literal past 64
bits, and a function that has `open` in it, each in a program that also passes
values of several kinds to one parameter.

Whether two equal numbers or strings are one object is up to CPython's caches.
A program compiled with object words first has the first build's answer (equal
numbers are one, equal strings if they are one literal); one that was refused
stops at such an `is`.

What `formal/python_modules.py` has is written in Python, so a wrong argument is
reported in the words of a Python function, later than CPython does where the
original is a class, and the text of the object itself is another one.

## Where each would go

- **Large integers.** A kind for a sign and a block of digits. Every arithmetic
  function of the runtime already asks for the kinds of its operands, and the
  typed `+ - *` it uses for two small ones stop on overflow; they have to ask
  before (`P_add`, `P_sub`, `P_mul`, `P_int_pow`, `P_lshift`, `P_neg`).
- **Another module.** Its Python goes into `SOURCES` of
  `formal/python_modules.py`, as `formal/python_collections.py` and
  `formal/python_numbers.py` do it, and what has to be a function of the runtime
  into `NATIVE`. A class that has to pass for a builtin holds one (`HELD`,
  `BASE`).
- **What an exception still lacks.** The texts that are not known to be
  CPython's (`P_inexact`) stop a program that asks for one; so do keyword
  arguments, `errno` and the like, `add_note` and `__cause__` (a cause is
  evaluated and checked, and not kept). A recursion too
  deep crashes as before, so a handler of `RecursionError` is refused, and the
  typed operations' own stop on an overflow cannot be caught.
- **A generator left inside a `try` or `with`.** CPython closes it when the last
  reference goes; nothing here counts references, so such a program stops at
  its end and says so (`P_finish`). A `yield` after an operand it may change is
  refused (`_Lift`), and so is a generator expression with two `for`s.
Each goes with a case in `test_formal_python_objects.py`, both architectures,
and the programs it unlocks in `tools/pydiff_formal_ok.txt`.
