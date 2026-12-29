# A module constant's C type is read off its literal; values past 32 bits.
def _ml_radix_digit_value(c: str) -> int:
    """The numeric value of one ASCII digit `_ml_radix_digit` accepted."""
    if '0' <= c <= '9':
        return ord(c) - 48
    if 'a' <= c <= 'f':
        return ord(c) - 87
    return ord(c) - 55


def _ml_int_literal_ctype(text: str, i: int, end: int, radix: int) -> str:
    """`int` / `int64_t` for the literal digits `text[i:end]` in `radix`,
    decided by VALUE the way the defining module decides it: the digits are
    taken as a signed 64-bit word (two's complement, so `0xffffffffffffffff`
    and its decimal spelling are -1) and the type is `int` only when that word
    fits a C int. Measured at the boundaries through `compile_module_to_c`
    (2026-11-23): `0xffffffff` -> int64_t, `0xffffffffffffffff` -> int,
    `0x8000000000000000` -> int64_t, `0xffffffff80000000` -> int,
    `0xffffffff7fffffff` -> int64_t.

    Decided from the bits above bit 30 alone, with no 64-bit constant: this
    file is compiled by the self-hosted compiler, where a module constant past
    int64 does not hold its value (`0xFFFFFFFFFFFFFFFF` as a mask answered 0,
    so every large literal read as `int`)."""
    v = 0
    for k in range(i, end):
        c = text[k]
        if c == '_':
            continue
        v = v * radix + _ml_radix_digit_value(c)
    hi = v >> 31
    # Non-negative and small; or all ones, read unsigned or (self-built) signed.
    return 'int' if hi == 0 or hi == 0x1FFFFFFFF or hi == -1 else 'int64_t'


def run(text, radix):
    print(_ml_int_literal_ctype(text, 0, len(text), radix))


run('100000000', 16)
run('400000000', 16)
run('140000000', 16)
run('1000', 16)
run('4294967296', 10)
run('ffffffffffffffff', 16)
run('ffffffff80000000', 16)
