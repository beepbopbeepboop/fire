# Unbounded-int coverage past `+ - * **`: the shift and -1-divisor shapes.
# `1 << 63` used to reach raw native C `<<` (signed shift overflow is C UB),
# `1 << 64` was hardware-masked to 1 on x86, and `INT64_MIN // -1` /
# `% -1` were C UB divisions — all silent wrong answers with exit 0.
# INT64_MIN is spelled `(-9223372036854775807 - 1)`: a bare
# 9223372036854775808 literal wraps at parse time in both engines
# (bugs/CODEGEN_huge_int_literals_wrap_at_parse.md), which would taint the
# row. The last shape raises ValueError in BOTH engines — caught here so
# CPython exits 0 (pydiff classifies a CPython failure as PYFAIL) and the
# compared stdout carries the caught-kind name from each engine's own raise.
def main():
    print(1 << 63)
    print(1 << 64)
    print((-9223372036854775807 - 1) // -1)
    print((-9223372036854775807 - 1) % -1)
    print((-9223372036854775807 - 1) >> 64)
    print(9223372036854775807 >> 64)
    n = 63
    print(1 << n)
    m = 64
    print(1 << m)
    print(2 ** 200 >> 100)
    print(2 ** 100 >> 50)
    x = 2 ** 200
    print(x >> 100)
    print(2 ** 64)
    try:
        print(1 << -1)
    except ValueError:
        print("ValueError")


main()