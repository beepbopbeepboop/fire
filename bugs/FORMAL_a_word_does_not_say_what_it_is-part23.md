# FORMAL: an exception held in a name with non-literal arguments writes no last line (part 23)

Split from the held-exception fix (commit 7ceae6543), which made
`e = E("boom"); raise e` write its last line for LITERAL arguments by reading
the one construction that binds `e` (`LastWords._held_construction`,
`formal/last_words.py`).

## Remaining case

    class E(Exception):
        pass

    def f():
        x = 1
        e = E(str(x))
        x = 2
        raise e

    f()

CPython: stderr last line `E: 1`, exit 1. Both backends: stdout empty, exit 1,
stderr empty. The line is silently missing.

## Why it is not fixed

`_held_construction` refuses a construction whose arguments are not literals,
because `_words` would emit the arguments at the `raise`, after `x` has changed
(a wrong line that looks right). The right fix evaluates the arguments once, at
the construction, into words that the `raise` then reads. That needs the
construction site to push its words, which the value-kinds scan does not record.

## Next step

Record, at the construction site, the `Words` of the argument that is a
non-literal (the `_print_fragments` operands), keep them alive to the `raise`,
and let `_line_of` use them for a held construction. Quick test: add
`probe`-style case `raise_exception_held_non_literal` to
`test_formal_word_said.py` with the program above, expecting `E: 1`.
