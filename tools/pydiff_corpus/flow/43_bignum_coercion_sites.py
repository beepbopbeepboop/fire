# The coercion-site sweep of the arbitrary-precision plan, item 4 (see
# the 2026-12-07 coercion-site sweep, fixed 2026-12-08). Two silent-wrong-value classes in
# the compiled path, both with the interpreter/CPython answer correct:
#
#   * chr() had NO bound check: a bignum argument's 'I' box POINTER (or a
#     negative int) was truncated to a byte and printed with exit 0, so a
#     surrounding `except ValueError` never caught. The checks below are the
#     bignum, the negative, the first value past 0x110000, and the float
#     TypeError; chr(65)/chr(0) are the controls. chr(0) is read back through
#     ord() because a one-character NUL cannot be printed through the C string
#     path.
#   * int(float) past +/-2^63 was a raw C (int64_t) cast, which SATURATES:
#     int(1e300) answered INT64_MAX and int(-1e300) INT64_MIN, and inf/NaN had
#     no raises at all. int(2.7)/int(-2.7) are the truncation controls.
#
# The caught message is NOT printed: the compiled path spells a caught
# exception's text as "<Class>: <detail>" where CPython prints just the detail
# (a pre-existing divergence outside this fix), so the rows print a fixed
# marker and the error CLASS is what is being compared.
#
# range(2**100) is deliberately NOT here: the fix lands the documented REFUSAL
# semantics (a catchable OverflowError at the materialization site), which is
# CPython's error for `list(range(2**100))` but not for the lazy `range(...)`
# itself, so a CPython-diff row on the same source would report WRONG by
# construction. test_gimple_runner pins that shape as a fixed answer.


def main():
    print(chr(65))
    print(ord(chr(0)))
    print(ord(chr(97)))
    try:
        print(chr(2 ** 100))
    except ValueError:
        print("huge ValueError")
    try:
        print(chr(-5))
    except ValueError:
        print("negative ValueError")
    try:
        print(chr(0x110000))
    except ValueError:
        print("bound ValueError")
    try:
        print(chr(2.5))
    except TypeError:
        print("float TypeError")
    print(int(2.7), int(-2.7))
    print(int(1e30))
    print(int(-1e30))
    print(int(1e300))
    print(int(-1e300))
    try:
        print(int(float("inf")))
    except OverflowError:
        print("inf OverflowError")
    try:
        print(int(float("nan")))
    except ValueError:
        print("nan ValueError")


main()
