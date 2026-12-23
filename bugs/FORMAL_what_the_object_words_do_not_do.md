# FORMAL: what a refused Python program's second build does not do

`formal/python_objects.py` compiles a refused `.py` program again with values
that carry their kind, over the runtime in `formal/object_runtime.py`. What it
does not lower leaves the first refusal standing (`_Declined`), or stops the
running program by name. Largest first, with the programs of
`tools/pydiff_corpus` that need it (2026-12-23):

| missing | programs |
|---|---|
| integers past 64 bits (stop when they are made) | 8 |
| text outside ASCII | 6 |
| bytes, `**` to a builtin, keywords after a `**` argument, `import sys` | 4 |

## Wrong answers that remain

`formal/mixed_kinds.py` finds programs that keep values of several kinds in one
place, which the first build misreads, and they are compiled with object words
first. If this file's gaps refuse such a program, or it uses `chr` or an `is`
between two values, the first build still compiles it and can print a wrong
answer, because the same shape is sometimes right there and may not be refused.
The same holds for a build with proofs and a `.mojo` file. A program with imports
of its own is made one file first (`formal/one_source.py`); one that imports a
module of the standard library is declined here, so it has only the typed build. Closing a gap above closes this for the programs that need it.

## Where each would go

- **Large integers.** A kind for a sign and a block of digits. Every arithmetic
  function of the runtime already asks for the kinds of its operands, and the
  typed `+ - *` it uses for two small ones stop on overflow; they have to ask
  before (`P_add`, `P_sub`, `P_mul`, `P_int_pow`, `P_lshift`, `P_neg`).
- **What an exception still lacks.** The texts that are not known to be
  CPython's (`P_inexact`) stop a program that asks for one; so do keyword
  arguments, `errno` and the like, `add_note` and `__cause__`. A recursion too
  deep crashes as before, so a handler of `RecursionError` is refused, and the
  typed operations' own stop on an overflow cannot be caught.
- **A generator left inside a `try` or `with`.** CPython closes it when the last
  reference goes; nothing here counts references, so such a program stops at
  its end and says so (`P_finish`). A `yield` after an operand it may change is
  refused (`_Lift`), and so is a generator expression with two `for`s.
- **`import math` and the like.** The typed build links the module's functions,
  which take plain words; a call here has to unwrap its arguments and wrap the
  answer.
- **Text outside ASCII.** A string is a C string of bytes. `len`, an index, a
  slice, `ord`, padding and `upper` have to count characters.

Each goes with a case in `test_formal_python_objects.py`, both architectures,
and the programs it unlocks in `tools/pydiff_formal_ok.txt`.
