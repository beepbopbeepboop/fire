# FORMAL: a Python integer literal past 64 bits wraps silently

On the formal path a `.py` program keeps an integer in one 64-bit word, and
arithmetic that leaves that range stops the program by name. A literal that
starts outside it does not: the parser wraps the value (`IntLiteral.raw` still
has the digits) and the program prints the wrapped word and exits 0, on both
architectures.

    x = 99999999999999999999
    print(x)                        # 7766279631452241919

A plain refusal of such a literal would take programs that are right today: a
mask such as `n & 0xFFFFFFFFFFFFFFFF` is right although the literal is -1 here,
for every `n` that is not negative.

`formal/python_objects.py` declines these programs, so one that reaches it
keeps its first refusal; the hole is in what the typed path takes.

## What a fix needs

- Refuse the literal where its value can be seen: printed, compared, divided,
  shifted right, converted, stored where the reader is not known. Let it
  through as an operand of `&` whose other side is known not to be negative.
  `formal/true_division.py` already walks each use of a value with its kind.
- Or integers of any size in `formal/object_runtime.py` (see
  `FORMAL_what_the_object_words_do_not_do.md`), and then a refusal here loses
  nothing.
- Tests: the program above, `-9223372036854775808` (in range), the mask, both
  architectures.
