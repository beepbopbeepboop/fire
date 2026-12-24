# FORMAL: a Python integer literal past 64 bits wraps in a build with proofs

The build that reads kinds from the source keeps an integer in one 64-bit word,
and the parser wraps a literal that starts outside it (`IntLiteral.raw` still
has the digits). `fire.py build --formal` of

    x = 99999999999999999999
    print(x)                        # CPython prints it; this 7766279631452241919

exits 0 with the wrapped word.

With `--no-prove` this is closed (2026-12-23): the program is built with
integers of any size (`formal/object_integers.py`), and one that
`formal/python_objects.py` cannot take is refused by name
(`wide_integers.wraps_a_literal` in `retrying_with_objects`). A build with
proofs has only the first way and does neither, and neither does a `.mojo`
file, where the literal is out of range of `Int`.

## What a fix needs

Refuse the literal by name in a build of a `.py` file with proofs, under the
same test. A mask such as `n & 0xFFFFFFFFFFFFFFFF` is right in one word and has
to stay (`_is_mask`). The refusal changes the verdict of a program that has
such a literal from a proof of the wrapped word to none, so the proof suites
(`proofs`, `x86`) have to be compared before and after.
