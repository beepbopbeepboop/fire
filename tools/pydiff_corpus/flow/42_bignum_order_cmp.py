# Ordering comparisons on unbounded ints: `2 ** 100 > 2 ** 99` used to
# compare the two 'I' box POINTERS as integers (heap-address order, exit 0,
# False where CPython says True). The comparison tail now routes may-be-box
# orderings through `mojo_cmp_ord` — exact limb ordering, NaN False for all
# four operators, and an exact bigint-vs-double comparison (CPython never
# rounds the int to a double first). min/max's INT fold had the same
# pointer-comparison gap and is routed through the same helper.
#
# Deliberately OUT of this row (status as of 2026-12-07): the float fold
# (`max(2**100, 2.5)`) is FIXED and measured right; the list-form min/max
# and sorted() joined 2026-12-07 (2637c866f — the runtime list-ordering
# machinery used to compare 'I' box words, so `max([2**100, 2**99])`
# flipped its answer between two builds of the same program —
# heap-address order, exit 0), pinned by min/big_int_sorts.py; and the
# int-vs-float exactness above 2**53 is fixed, but the exactness work's
# arm-level operand swap is a filed residual (CODEGEN_int_float_cmp_
# operand_swap — `1e-9 > 0` answers inverted). INT64_MIN-class literals
# would be spelled computed where
# the parse-time wrap would taint the row (bugs/CODEGEN_huge_int_
# literals_wrap_at_parse.md) — not an issue here; the (-2) ** 101
# spelling below is the negative-bignum producer.
def g():
    yield 5
    yield 2 ** 100


def main():
    print(2 ** 100 > 2 ** 99)
    print(2 ** 100 < 2 ** 99)
    print(2 ** 100 >= 2 ** 99)
    x = (-2) ** 101
    print(x < 0)
    print(5 < x)
    print(2 ** 100 > 5)
    print(2 ** 100 <= 2 ** 100)
    print(2 ** 100 > 9007199254740992.0)
    print(2 ** 100 > 1267650600228229401496703205376.0)
    print(2 ** 100 >= 1267650600228229401496703205376.0)
    print(x < -1.5)
    print(2 ** 100 > float('nan'))
    print(float('nan') < 2 ** 100)
    print(float('nan') < 1.0)
    print(float('nan') >= 1.0)
    for v in g():
        print(v > 3)
    print(5 < 3, 3 <= 3, 2 > 1, 1 >= 2)
    print(1 < 1.5, 2 > 1.9999)
    print("a" < "b", "b" > "a")
    print(min(2 ** 100, 2 ** 99), max(-2 ** 100, -5))
    print(1 < 2 < 3)
    print(2 ** 99 < 2 ** 100 < 2 ** 101)
    print([1, 2] < [1, 3], [2] > [10])
    print(max(2 ** 100, 5), min(1, 2.5))


main()