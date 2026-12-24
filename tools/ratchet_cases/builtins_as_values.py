def apply(f, x):
    return f(x)


def main():
    print(apply(ord, "A"))
    print(apply(chr, 66))
    fs = [ord, chr]
    print(fs[0]("a"), fs[1](97))
    g = len
    print(g("abc"), apply(str, 5), apply(int, "7") + 1, apply(abs, -3))
    print(list(map(ord, "ab")), list(map(chr, [97, 98])))

    for fn, x in ((len, "abc"), (float, "2.5"), (bool, 0), (list, "ab"), (repr, "a")):
        print(apply(fn, x))


main()
