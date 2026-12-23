def pair():
    return 4, "four"


def main():
    n, s = 7, "seven"
    head, *rest = [10, 11, 12]
    i, w = pair()

    def show():
        print(n, s, head, rest, i + 1, len(w))

    def shadow():
        s, n = "inner", 1
        print(s, n)

    show()
    shadow()
    print(n, s)


main()
