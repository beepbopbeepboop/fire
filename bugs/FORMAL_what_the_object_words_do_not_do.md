# FORMAL: what a refused Python program's second build does not do

`formal/python_objects.py` compiles a refused `.py` program again with values
that carry their kind, over the runtime in `formal/object_runtime.py`. What it
does not lower leaves the first refusal standing (`_Declined`), or stops the
running program by name. Largest first, with the programs of
`tools/pydiff_corpus` that need it (2026-12-22):

| missing | programs |
|---|---|
| dicts, sets and their comprehensions, `**` parameters | about 50 |
| integers past 64 bits (stop when they are made) | 9 |
| `try`, `raise` of a class of the program, `with` | 11 |
| methods that are operators, `__len__`, `__getitem__`, `__bool__` | 7 |
| generators (`yield`) | 6 |
| text outside ASCII | 4 |
| a power of a float that is not exact (stops) | 2 |

## Where each would go

- **Dicts.** One more kind beside `list`: insertion-ordered keys and values and
  a hash of the word, with `P_equal` for the comparison. The displays are in
  `_Program._display`, the methods in `_METHODS`, printing in `P_show`. A `**`
  parameter and argument are then a dict (`P_check_call`, `P_argument`).
- **Large integers.** A kind for a sign and a block of digits. Every arithmetic
  function of the runtime already asks for the kinds of its operands, and the
  typed `+ - *` it uses for two small ones stop on overflow; they have to ask
  before (`P_add`, `P_sub`, `P_mul`, `P_int_pow`, `P_lshift`, `P_neg`).
- **`try`.** `P_raise` and the typed path's own stops end the process. The
  choice to make first: `_setjmp` from generated code, which needs every
  variable of a function with a handler kept in a cell because the registers
  come back old, or a pending exception tested after each call.
- **Operators of a class.** `_OWN_SLOTS` gives `__repr__`, `__str__` and
  `__init__` fixed places in a class; the others need the same, and the
  runtime's `P_no_operator`, `P_equal`, `P_less`, `P_len`, `P_at`, `P_truth` and
  `P_iter` then ask an instance's class.
- **Generators.** A function that keeps its place: its variables in a block,
  its body a switch on where it stopped. `P_generator` is the iterator that
  would call it. The same block holds the state of a `try`.
- **Text outside ASCII.** A string is a C string of bytes. `len`, an index, a
  slice, `ord`, padding and `upper` have to count characters.
- **Float powers.** The C library's `pow` answers in a vector register, and
  `external_call` has no such return (`external_call_return_kind`). An ELF
  image needs `libm.so.6` as well.

Each goes with a case in `test_formal_python_objects.py`, both architectures,
and the programs it unlocks in `tools/pydiff_formal_ok.txt`.
