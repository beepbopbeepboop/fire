def same():
    return "-", True


def mixed(flag):
    if not flag:
        return None, False
    return "-", True


def main():
    t = ("-", True)
    print(t, t[1])
    a, b = t
    print(b)
    s, o = same()
    print(s, o)
    print(same())
    s, o = mixed(False)
    print(s, o)
    print(mixed(True))


main()
