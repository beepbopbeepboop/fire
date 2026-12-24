def mixed(flag):
    if flag:
        return None, False, 0
    return "-", True, 5


def main():
    for f in (True, False):
        s, o, n = mixed(f)
        print(s, o, n)
        print(o == 0, o == 1, o < 1, not o, 1 if o else 2)
        t = mixed(f)
        a, b, c = t
        print(a, b, c + 1)


main()
