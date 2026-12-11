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
# range(2**100) IS here now: a range value is lazy (a MojoRange carrying
# start/stop/step), so r[0]/r[1] answer exactly like CPython's lazy range and
# a CPython diff is valid. The one refusal that stays is the operation that
# must materialize the range -- list(range(2**100)) -- which raises CPython's
# own OverflowError (the error CPython prints for the same source), so the row
# pins the lazy answer and the materialization refusal together.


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
    r = range(2 ** 100)
    print(r[0], r[1])
    print(range(2 ** 100, 2 ** 100 + 5)[0])
    try:
        print(len(r))
    except OverflowError:
        print("huge range OverflowError")
    try:
        list(range(2 ** 100))
    except OverflowError:
        print("materialize OverflowError")
    print(list(range(2 ** 100, 2 ** 100 + 3)))


main()
