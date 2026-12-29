# Integer constant expressions whose value or whose operand leaves int64: the
# compiler must decline the fold, not wrap it.
def main():
    for value in 2**63, -2**63-1, 2**64, 2**63 - 1, -2**63, 1 << 70:
        print(value)
    print(9223372036854775807 + 1, -9223372036854775807 - 2)
    print(4611686018427387904 * 2, -(1 << 63) // -1)


main()
