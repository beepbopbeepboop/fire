"""Bitwise `& | ^ ~` on unbounded ints: Python's infinite two's complement.

The compiled path used to run native C on the 'I' box WORD — an 'I' box's
`bits` is the limb vector POINTER — so `(2 ** 100) & 255` printed the
address's low byte (192, exit 0) and `~` negated the pointer. Fixed by the
kind-dispatched `mojo_and_word` / `mojo_or_word` / `mojo_xor_word` /
`mojo_bnot_word` helpers (bugs/CODEGEN_bitwise_bignum.md). The interpreter
answered these all along; this is the compiled-path row.

Covered here: the measured table, negative operands (infinite sign
extension), the `~x == -x - 1` identity at several widths, big-and-small
and small-and-big, and the small-operand regression that must keep going
through the native fast path (`12 & 10` is pinned by flow/21 too).
"""


def main():
    # The measured table.
    print((2 ** 100) & 255)
    print((2 ** 100) | 1)
    print((2 ** 100) ^ 255)
    print(~(2 ** 64))
    print(~(2 ** 100))
    # Negative operands: infinite two's complement, not a fixed width.
    print(-2 & 255)
    print(-1 | 0)
    print(-1 ^ -1)
    print(~( -2 ** 64 ))
    print(-3 & -4)
    print(-3 | -4)
    print(-3 ^ -4)
    print(~(-3))
    print(-256 & (2 ** 100))
    print((2 ** 100) & -256)
    print((2 ** 100) ^ -1)
    # Big-and-small / small-and-big, both operand orders.
    print((2 ** 100) & (2 ** 100 - 1))
    print((2 ** 200) & 12345)
    print(12345 & (2 ** 200))
    print((2 ** 300) | 1)
    print(1 | (2 ** 300))
    print((2 ** 300) ^ 0xFFFF)
    # The identity, at widths where the result stays an int64 and where it
    # does not.
    print(~(2 ** 100) == -(2 ** 100) - 1)
    print(~(2 ** 64) == -(2 ** 64) - 1)
    print(~(-2 ** 100) == 2 ** 100 - 1)
    # Chained / mixed precedence: `&` binds tighter than `^` and `|`.
    print((2 ** 100) & 0xFF & 0xFF)
    print((2 ** 100) | (2 ** 64) ^ (2 ** 32))
    print(((2 ** 100) ^ (2 ** 200)) & 0xFFFF)
    # Small operands: the native fast path (flow/21 pins these shapes).
    print(12 & 10)
    print(12 | 10)
    print(12 ^ 10)
    print(~12)
    print(~0)
    print(~-1)
    # A boxed operand that comes back small still prints as a number.
    print((2 ** 100) & 0)
    print(0 & (2 ** 100))
    print((2 ** 100) | (2 ** 100))
    print((2 ** 100) ^ (2 ** 100))
    print(~(2 ** 100) & 0xFFFF)


main()