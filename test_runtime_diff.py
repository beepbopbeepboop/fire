            print((2 ** 100) | (2 ** 64) ^ (2 ** 32))
            print((2 ** 100) & -256)
            print((2 ** 100) ^ -1)
            print((2 ** 300) & 12345)
            print(12345 & (2 ** 300))
            print(~(2 ** 100) & 0xFFFF)
            print((2 ** 100) & 0xFF & 0xFF)
            print((2 ** 100) | (2 ** 100))
            print((2 ** 100) ^ (2 ** 100))
            print(~(2 ** 100) == -(2 ** 100) - 1)
    """),

    # A local whose TYPE CHANGES: `p = 2` then `p = "x"` leaves one word slot
    # holding either an int box or a string box. The word arithmetic helpers
    # used to let the string box through as a char POINTER (mojo_box_int on a
    # str reads its data pointer), so `n - p` printed the address / a bogus
    # word instead of raising — bugs/CODEGEN_len_subtraction_char_star_operand.md.
    # Now the helpers dispatch on the operand's kind and raise TypeError for a
    # mismatched operand, and the interpreter and CPython agree. All three
    # engines print `TypeError` for the three caught ops and then the correct
    # values for the legitimate neighbours (repetition, //, %, /, bignum -/+).
    "str_rebound_arith": textwrap.dedent("""\
        def sub(n: Int) -> Int:
            p = 2
            p = "x"
            return n - p

        def add(n: Int) -> Int:
            p = 2
            p = "x"
            return n + p

        def floordiv(n: Int) -> Int:
            p = 2
            p = "x"
            return n // p

        def main():
            for name, fn in [("sub", sub), ("add", add), ("floordiv", floordiv)]:
                try:
                    print(name, fn(10))
                except Exception:
                    print(name, "TypeError")
            # The legitimate neighbours still work:
            print(10 * 3)
            print(10 // 3)
            print(10 % 3)
            print(10 / 4)
            print("ab" + "cd")
            print("ab" * 3)
            print(3 * "ab")
            big = 2 ** 100
            print(big - 1)
            print(big + 1)
            print(big // 3)
            print(big % 7)
    """),

    "set_ior_is_in_place": textwrap.dedent("""\
        def collect(words):
            acc = set()
            for w in words:
                part = set()
                part |= {w, w + "x"}
                acc |= part
            return acc

        def main():
            s = {1, 2}
            alias = s
            s |= {3}
            print(sorted(s), sorted(alias))
            print(s is alias)
            t = {10}
            t |= t
            print(sorted(t))
            print(sorted(collect(["p", "q", "p"])))
            u = set()
            for i in range(6):
                u |= {i % 3}
            print(sorted(u))
    """),
}


# Corpus programs that CPython can run verbatim, so the compiled path has to
# agree with CPython and not only with the interpreter. Every entry here is
# plain Python 3 — no `var`, no `struct`, no Mojo-only annotation — because
# `python3 X.mojo` has to parse it.
# (`var x: Int = 10` — the corpus's `arithmetic`, `if_else`, `while_loop`,
# `list_ops`, `string_ops` and `fstring` — is Mojo-only syntax and is
# therefore NOT in this list: `python3 X.mojo` cannot parse it, so there is
# no third opinion to ask for. `function_def` is here because PEP 649 makes
# `def add(a: Int, b: Int) -> Int:` a legal Python annotation, so it runs.)
CPYTHON_COMPARABLE = {