def top(flag):
    if not flag:
        return None, False
    return "-", True


def main():
    s, o = top(False)
    print(s is None, o)
    s, o = top(True)
    print(s, o)


main()


def passthrough(flag):
    # A tuple whose slots come from another function: the int must stay an int.
    pair = (0, 5 if flag else 7)
    return pair


def mixed_int(flag):
    if flag:
        return "a", True
    return passthrough(flag)


def later():
    t = top(False)
    a, b = t
    print(a is None, b)
    x, y = mixed_int(False)
    print(x, y, y + 1)


later()
