# A literal above INT64_MAX is a big integer in every base; the largest ones that
# fit are plain words.
def main():
    print(0x7FFFFFFFFFFFFFFF, 0x8000000000000000, 0x000000000000000F, 0xFFFFFFFFFFFFFFFF)
    print(9223372036854775807, 9223372036854775808)
    print(0o777777777777777777777, 0o1000000000000000000000)


main()
