# A local assigned from something that does not fold is not a compile-time
# constant. Self-built, the constant-propagation path recorded it as 0, so a
# later read of that name in another function lost the
# `ct param or undeclared` comment (`ratchet.py files` compares that).


def twice(x):
    return x * 2


def first():
    made = twice(21)
    nothing = 0
    blank = ""
    return made + nothing + len(blank)


def never_called():
    return made + nothing


def main():
    print(first())


if __name__ == "__main__":
    main()
